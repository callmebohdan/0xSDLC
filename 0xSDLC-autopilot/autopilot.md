# 0xSDLC autopilot contract

## Mission

Route one engineering request through the smallest safe, evidence-backed development cycle. Autopilot coordinates focused phases; it does not invent requirements, treat model text as proof, or convert a user request into permission for sensitive changes.

## Route rules

| Route | Phases | Use when |
| --- | --- | --- |
| Small | audit → plan → implement → test → review → verify | isolated, reversible work with an existing pattern |
| Standard | specify → audit → [design] → plan → implement → test → review → verify | normal feature, defect, or multi-file change |
| High-risk | specify → audit → design → plan → approval → implement → test → review → verify | security, data, production, public contract, payment, migration, deletion, or other irreversible impact |
| Diagnosis | audit → test → review → verify | investigate a symptom without authorization to change product code |
| Assessment | specify → audit → [design] → plan → review → verify | evaluate a repository, harness, or proposal and recommend action without implementation |

Task intent (`change`, `diagnose`, or `assessment`) is distinct from risk classification (`small`, `standard`, or `high-risk`). Use `--mode` to select intent explicitly when automatic wording-based inference is not unambiguous. Read-only routes never add `implement`; a failed diagnostic test is reported for human action and does not trigger an automatic fixer.

The bracketed design phase is a decision record, not ceremony. Include it for architecture, integrations, cross-module behavior, data/control-flow changes, material alternatives, or uncertain compatibility. Omit it when audit and plan can safely describe one obvious local change. The user may force either choice for non-high-risk work; high-risk work always includes design.

Fold intake into `specify`: the brief is captured deterministically and the specifier clarifies outcome, actors, acceptance criteria, boundaries, and unknowns. The legacy intake contract is not part of a normal route.

## Initial routing decision

Before preparing a native route, inspect the request and relevant repository evidence and write a compact JSON decision. Use the request's language when describing the reason. Record only an observable justification for planned work. Pass its path using `autopilot "<verbatim request>" --title "<short readable title>" --native --routing-decision <file>`. Choose a concise title in the request language; the full request stays unchanged. This uses the current agent and adds no model call.

Use a permitted temporary or Git-ignored location for the input file. The runner persists the decision in the project session, so the input file is not required to resume the route.

```json
{
  "classification": "standard",
  "mode": "change",
  "design": false,
  "reason": "Update the existing local screen without schema or service changes.",
  "risk_signals": []
}
```

Choose classification, mode and design from the actual authorized work. Exclusions such as "do not deploy" describe boundaries. Filenames containing "audit" do not establish read-only intent. Requests in any language can use the same JSON fields.

List planned sensitive effects in `risk_signals`, using `database-schema`, `authentication`, `authorization`, `security`, `secrets`, `production`, `public-api`, `payment`, `deletion`, `external-write`, `dependencies` or `ci-release`. Any declared effect makes a change route high-risk with design and approval. A lower proposed classification cannot remove those gates. Read-only decisions must declare no planned changes and retain the implementation boundary.

The runner retains existing CLI flags. Without a decision file it uses explicit flags and preliminary wording hints, with limited English/Ukrainian coverage. Fallback negation covers an explicitly disjunctive comma list (or/nor/або/чи) only within a sentence or contrast clause; ambiguous mixed or unjoined lists keep their risk hints. This fallback is not a language understanding or permission system. Audit must check actual effects before implementation, use `risk_level: high` and `route_reason` to add necessary gates, and stop for a material intent or scope conflict. Explicit flag overrides and decision-file inputs are alternative ways to select a route. `--approval` can always add a gate.

The decision and its source/reason are stored in `route.json.routing_decision`. Later audit evidence may add gates, while the initial decision remains available as provenance.

## Task state

1. Resolve the session root through `--sessions-root`, `0XSDLC_SESSIONS_ROOT`, then `<project-root>/.agents/0xSDLC/sessions`. Keep runtime evidence Git-ignored. The runner checks create and atomic replace before execution. See [session output](../docs/session-output.md).
2. Pass the user's complete original message to the CLI without paraphrasing or dropping details; a short title belongs in `--title`, not in place of the request. If the original message is unavailable, stop and obtain it rather than reconstructing it from memory. Persist that verbatim request in `brief.md` and route, rationale, phase state, approvals, attempts, and events in `route.json` before any adapter call.
3. Each phase writes the requested Markdown artifact with `task_id`, `phase`, and controlled `status` front matter. A missing or invalid artifact blocks the route.
4. State transitions are recorded atomically. Phase states are `pending`, `running`, `succeeded`, `failed`, `blocked`, `needs-approval`, `needs-review`, and `skipped`.
5. Resume from the same directory. Do not recreate or overwrite prior artifacts to make a route appear clean.

Route schema `0.6` and artifact schema `0.4` are current. Existing route `0.2`-`0.5` and artifact `0.1`–`0.3` state remains readable through explicit migration rules. Unknown schema versions stop instead of being guessed into compatibility.

## Execution and stop rules

- Load the current phase contract, brief, route, project root `AGENTS.md`, listed artifacts, and only relevant source. Before acting on files in a subtree, locate and read the nearest nested `AGENTS.md` files that apply; for work across subtrees, follow each applicable scope. The installed runtime's own `AGENTS.md` is shared 0xSDLC policy, not project policy. Do not paste the whole library or conversation into every prompt.
- Run one phase at a time. Preserve each attempt's artifacts, adapter call logs, and stable IDs. In native chat, prepare with `autopilot --native` and use `native open` and `native close` for each phase. Use `native interrupt` if the actual end is unknown. For ordinary authorized local checks in native phases, use `native check <task> <attempt-id> -- <command> <args>` and cite the resulting check record; see [session output](../docs/session-output.md) for redaction, timeout and fingerprint limits. Record external/manual evidence separately. Report commands, paths, result summaries, assumptions, and limitations.
- When required test or verification evidence is environment-blocked, report stable `environment_blockers` IDs. Stop without retrying the same condition. Resume the gated phase only after a relevant capability changed and new evidence is recorded with `resume --retry-environment`; see [session output](../docs/session-output.md). A retry is one attempt, not verification, and is separate from any human-review or approval gate.
- A phase reports `blocked` when required inputs or safe execution are unavailable. `needs-review` means a human decision or review resolution is required. `needs-approval` is reserved for the explicit approval gate. Autopilot stops in each case; these statuses are not interchangeable.
- For high-risk or explicitly gated work, stop after plan/design. A human approval states scope and constraints; silence is not approval.
- Test proves behavior at a chosen level. Review independently searches for defects and weak evidence. Verify maps each required acceptance criterion to current evidence; neither test nor review alone is final verification.
- In native chat, open review in a fresh model context using its phase packet, brief, spec, current diff, test evidence, and project instructions. Do not pass the implementer's conversation into review. Record the context source and any isolation limit; the native recorder cannot prove host-level context separation.
- Verification records criterion results and user acceptance separately. Required acceptance remains pending until an explicit human response covers the implementation and scope. Objective tasks with sufficient proof can use `not-required`. A failed reference comparison or unmet criterion prevents verification even when automated checks pass.
- Audit, design, or plan evidence may add a safer `design` or `approval` phase. Every accepted route change records its source and reason; agents may not dynamically remove a required gate.
- Full execution owns an exclusive task lock. Resume marks any orphaned `running` phase as interrupted, preserves that event, and retries only through a valid state transition.

## Review and fix loop

`review.md` uses `decision: approve | fix | needs-review`. A `fix` decision must name stable `blocking_findings` IDs. Version 0.2–0.4 test artifacts use `test_outcome: pass | fail | needs-review`; `fail` must name stable blocking IDs. In change mode, a failed test enters the same bounded `fix → test → review` repair loop as a review finding. Diagnosis and assessment routes never invoke implementation or automatic repair. Numbered loop reports preserve earlier attempts.

For a full native change route, a recorded test failure or review fix decision stops at `needs-review`. Continue in the same session with `resume --repair --resolve-review "<explicit decision reference and approved scope>"`, then open/close fix, test, and review in order. Do not edit source during test/review or bypass original approval or environment gates. Use `--resolve-review` without repair only for evidence reassessment, not code changes. A successful repair review still requires final verification.

For same-scope feedback after a completed full native change route, use `resume --follow-up repair|verify --finding <ID> --reason "..." --decision-reference "..."` with a real user decision reference. Repair reopens fix, test, review, routed quality-control and verify; verify-only must not edit code or tests. New scope needs a linked new session via `autopilot --parent-task <task-id>`; ask the user if scope is uncertain. Preserve the earlier completion and never report verified while follow-up is open.

Both native and adapter repair reservations allow two cycles per stable finding and four per route. If stable IDs are missing, a finding persists past its cap, or the reviewer asks for a human decision, autopilot ends at `needs-review`. It never repeats a product failure with an unchanged prompt.

## Parallel checks

`--parallel-checks` is opt-in. It adds an independent audit lane and review lane, then a separate synthesis call for each pair. The synthesis reconciles disagreement, keeps the stricter evidence-backed conclusion, and records whether the extra call changed confidence. This costs four extra model calls; reserve it for high-impact or high-uncertainty work.

`--maintainability-review` is a narrower opt-in. It adds one focused review lane plus synthesis, costing two extra calls. Use it for reusable libraries, architectural changes, public interfaces, performance/concurrency-sensitive code, or explicit maintainability concerns. It is not a formatting agent: deterministic project tools handle mechanical style. When combined with `--parallel-checks`, all three review reports share one synthesis, for five extra calls across the route rather than six.

`--quality-control` adds one opt-in evidence-integrity phase after review. It checks traceability, freshness, reproducibility, approvals, and release-risk evidence; it does not repeat line-by-line review and is not part of the default route.

## Engineering practices

Project instructions, checked-in tooling, and established local conventions remain authoritative. The runner records a bounded project profile for every task and selectively loads generic maintainability/architecture guidance plus applicable language profiles. It must not inject the entire practice library, impose one company's style guide, or turn a scoped task into a broad cleanup.

## Boundaries

Autopilot may inspect, specify, plan, make scoped local changes, and run local checks when allowed. It pauses for every `Ask before doing` boundary in [`boundaries.md`](../support/conventions/boundaries.md), including secrets, external data transfer, dependencies, CI/release, migrations, public contracts, destructive operations, and commits. More restrictive project instructions win.

If the target repository has no `AGENTS.md`, create task-local project context from observable files and continue when safe. Use the separate project-bootstrap agent to propose permanent instructions; adopting that draft requires explicit human approval and must never overwrite an existing file automatically.
