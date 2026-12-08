import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def function_body(source: str, signature: str) -> str:
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1:index]
    raise AssertionError(f"Unclosed function body: {signature}")


def filewrite_calls(source: str) -> list[list[str]]:
    calls = []
    search_from = 0
    while True:
        start = source.find("FileWrite(", search_from)
        if start < 0:
            return calls
        index = start + len("FileWrite(")
        depth = 1
        in_string = False
        argument_start = index
        arguments = []
        while index < len(source) and depth:
            character = source[index]
            if character == '"':
                in_string = not in_string
            elif not in_string and character == "(":
                depth += 1
            elif not in_string and character == ")":
                depth -= 1
                if depth == 0:
                    arguments.append(source[argument_start:index].strip())
                    break
            elif not in_string and depth == 1 and character == ",":
                arguments.append(source[argument_start:index].strip())
                argument_start = index + 1
            index += 1
        calls.append(arguments)
        search_from = index + 1


class CandidateLoggerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ea_source = (ROOT / "NEXUS_Fibonacci_EA_v1.03.mq5").read_text(
            encoding="utf-8"
        )
        cls.logger_source = (ROOT / "NEXUS_CandidateLogger.mqh").read_text(
            encoding="utf-8"
        )

    def test_outcome_updates_run_before_trading_gates(self):
        on_timer = function_body(self.ea_source, "void OnTimer()")

        update_index = on_timer.index("UpdateCandidateOutcomes();")
        risk_gate_index = on_timer.index("if(DailyRiskBlocked())")
        position_gate_index = on_timer.index("if(HasOpenEAPosition())")

        self.assertLess(update_index, risk_gate_index)
        self.assertLess(update_index, position_gate_index)

    def test_pending_state_is_restored_and_persisted(self):
        init = function_body(self.logger_source, "void Init(")
        on_closed_bar = function_body(
            self.logger_source,
            "void OnClosedBar(",
        )

        self.assertIn("LoadPendingState()", init)
        self.assertIn("MarkUnrestorableCandidatesInterrupted();", init)
        self.assertIn("PersistPendingState(", on_closed_bar)

    def test_incomplete_recovery_window_cannot_produce_a_late_eight_bar_result(self):
        update = function_body(self.ea_source, "void UpdateCandidateOutcomes()")

        self.assertIn("CanReplayHistory(", update)
        validation_index = update.index("CanReplayHistory(")
        replay_index = update.index("for(int barIndex=")

        self.assertLess(validation_index, replay_index)
        self.assertIn("WriteInterruptedOutcome(id)", self.logger_source)

    def test_interrupted_outcomes_are_not_duplicated_when_state_cleanup_retries(self):
        write_interrupted = function_body(
            self.logger_source,
            "bool WriteInterruptedOutcome(",
        )

        self.assertIn("ContainsId(m_completed_ids,id)", write_interrupted)
        completed_check = write_interrupted.index(
            "ContainsId(m_completed_ids,id)"
        )
        append_open = write_interrupted.index("OpenEventAppend()")

        self.assertLess(completed_check, append_open)

    def test_candidate_and_outcome_rows_match_csv_header_width(self):
        rows = {
            call[1].strip('"'): len(call) - 1
            for call in filewrite_calls(self.logger_source)
            if len(call) > 1 and call[1].startswith('"')
        }

        self.assertEqual(rows["event_type"], 26)
        self.assertEqual(rows["CANDIDATE"], 26)
        self.assertEqual(rows["OUTCOME_8BAR"], 26)
        self.assertEqual(rows["OUTCOME_INTERRUPTED"], 26)


if __name__ == "__main__":
    unittest.main()
