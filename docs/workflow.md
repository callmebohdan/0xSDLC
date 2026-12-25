# Workflow for a task

## 1. Start with intent

Run:

```text
python scripts\0xSDLC.py autopilot "Add CSV export to the reports page"
```

The CLI creates `brief.md`, `route.json`, and the first prompt packet under the resolved [session root](session-output.md). Inspect them before execution. The brief preserves the request verbatim and the route records the routing decision.

## 2. Select the route

- Small: isolated, low-risk, obvious validation path.
- Standard: feature or multi-file change requiring a spec, plan (`plan.md` is the single canonical task breakdown), tests, and review.
- High-risk: security, data, production, public API, migration, deletion, payment, or external side effect.

For native agent use, record a compact JSON routing decision and pass it with `--routing-decision <file>`. It contains `classification`, `mode`, boolean `design`, an observable `reason`, and a `risk_signals` list of planned sensitive effects. See the [canonical routing contract](../0xSDLC-autopilot/autopilot.md#initial-routing-decision). The runner adds required design and approval for declared effects. It records the initial decision in `route.json` and runs no additional model call.

Existing `--kind`, `--mode`, design and approval flags remain available. Without a decision file, explicit flags and limited wording hints determine the route. The fallback handles local English/Ukrainian exclusions and ignores paths when inferring intent. It cannot interpret arbitrary languages or every negation. Audit must verify the authorized scope and actual effects, add gates when needed, and stop on a material intent conflict. Initial route selection does not authorize sensitive actions.

## 3. Run phases with focused context

For each phase:

1. Read the root instructions and shared conventions.
2. Read the active subagent contract and template.
3. Read only listed task artifacts and relevant source files.
4. Inspect before editing.
5. Perform the phase's one job.
6. Run the narrowest meaningful check.
7. Write the artifact with evidence, assumptions, risks, and next action.

Refresh context at phase boundaries. Do not carry an unbounded transcript forward.

## 4. Implement and test

Implementation should be one task slice, not the entire plan. Testing should establish the baseline, exercise acceptance criteria, classify failures, and preserve unavailable or flaky checks. Review should be independent from implementation whenever practical.

Project formatter, linter, compiler, static-analysis, sanitizer, and test configuration is authoritative. The runner selects only phase- and language-relevant engineering supplements. For architecture-heavy or reusable code, add `--maintainability-review`; it costs two model calls and is synthesized with the normal review before routing.

## 5. Handle failure

- Missing input or permission: `blocked`.
- Ambiguous product choice or high-impact approval: `needs-review`.
- Product defect: create a bounded fixer loop.
- Baseline/environment defect: preserve evidence and separate it from the task.
- Repeated failed fix: stop after two attempts for the same finding and request review.

Never skip a phase silently or turn a timeout into success.

## 6. Verify and hand off

Verification maps every acceptance criterion to current evidence. It ends in `verified`, `needs-review`, or `blocked`. The final handoff records changed files, commands, approvals, residual risks, and the exact next action.

## 7. Continue a completed native session

For a same-scope defect, use `resume <task-id> --follow-up repair --finding F-001 --reason "..." --decision-reference "..."` and run fix, test, review, optional quality control, and verify through the same session. For new evidence or acceptance without code changes, use `--follow-up verify` instead. New scope requires a new `autopilot` session linked with `--parent-task <task-id>`. The original completion remains recorded and the task is not complete while the follow-up is open. See [session output](session-output.md) for recovery and scope requirements.

## Use-case examples

| Request | Route | Important proof |
| --- | --- | --- |
| Fix a typo | small | diff and relevant docs check |
| Add CSV export | standard | headers, escaping, permissions, empty data, download behavior |
| Rotate production credentials | high-risk | approval, secure handling, rollback, post-change validation |
| Diagnose failing login without changing code | `--mode diagnose` | reproduction first, logs without secrets, independent review |
| Assess harness gaps without changing it | `--mode assessment` | repository evidence, prioritized recommendations, no implementation/test phase |
| Refactor a parser | standard | behavior-preserving fixtures and diff review |
