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

        self.assertIn("LoadPendingState();", init)
        self.assertIn("PersistPendingState(", on_closed_bar)


if __name__ == "__main__":
    unittest.main()
