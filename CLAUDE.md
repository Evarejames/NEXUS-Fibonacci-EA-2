# Claude Code workflows

This repository includes project-scoped skills in `.claude/skills/`. Select
skills by task; do not load or chain the whole catalog. Use the most specific
playbook and add another only when it covers a distinct step.

## Defaults

- Read the relevant source, tests, and `README.md` guidance before changing
  behavior. Keep changes scoped and preserve unrelated worktree changes.
- For code changes, prefer the `ponytail` minimal-change approach. For
  behavior changes, use `tdd-workflow` where practical and finish with
  `verification-loop`.
- State what was actually checked. A passing Python test is not evidence that
  the MQL5 EA compiled or that MT5 execution matches the research tools.

## Workflows

### Python tools and research data

- For data provenance, experiment design, or claims based on market data, use
  `research` or `research-ops` as appropriate. Read `data/README.md` and the
  relevant tool documentation first.
- For Python implementation, use `python-patterns`; for Python test design,
  use `python-testing` and `tdd-workflow` as needed.
- Keep raw market data immutable and local. Preserve bid/ask execution sides,
  distinguish observed quotes from broker fills, and do not present
  candidate-label or in-sample replay results as proof of profitability.
- Run the repository checks used by CI:

  ```bash
  python -m compileall -q tools tests
  python -m unittest discover -s tests -v
  ```

### MQL5 EA changes

- For EA behavior changes, use `tdd-workflow`; for failures or unexpected
  behavior, use `diagnosing-bugs`. Check related Python replay/labeling code
  when it models the same behavior.
- Keep live trading disabled unless the user explicitly requests otherwise.
  Validate MQL5 changes in MetaEditor and MT5 Strategy Tester; Python tests
  cannot substitute for either. Report any MT5 validation that was not run.
- Preserve the boundary between signal replay, hypothetical tick labels, and
  broker-executed results documented in `README.md`.

### Review, security, and visual work

- For an explicit code-review request, use `code-review`. Use `security-audit`
  only when the user requests a security audit; it is not a routine
  implementation step.
- For frontend or interface work, use `impeccable`; use `anatomy` for
  technical explanatory SVGs. Use `hallmark` only when the user names it or
  asks for that specific design workflow. These design skills do not apply to
  EA or data-pipeline changes.

## Choosing other installed skills

The named workflows above are starting points, not a whitelist. For a task
outside them, choose the skill whose description most closely matches the
requested work. Prefer one clear skill over overlapping alternatives, and
never claim a skill's validation step passed unless it was actually run.
