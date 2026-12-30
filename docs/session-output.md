# Sessions and output

Session storage uses `--sessions-root`, then `0XSDLC_SESSIONS_ROOT`, then `<project-root>/.agents/0xSDLC/sessions`. The project root is the Git root containing the workspace; outside a Git repository, it is the workspace directory. Relative overrides resolve from the current directory. Contracts, templates, and provider profiles still resolve from the user-level runtime library (`~/.agents/0xsdlc` by default), which is separate from project sessions.

When a task ID is used without an explicit session-root override, lookup checks the current project's session directory first, the previous lowercase project path `.agents/0xsdlc/sessions`, existing project-specific directories directly under `logs/`, and the legacy user-level session directory last (`<0XSDLC_AGENTS_HOME>/sessions` if configured, otherwise `~/.agents/0xsdlc/sessions`). This keeps older tasks discoverable. `status` lists these locations. Pass `--sessions-root` or the full task directory when resuming a task from another project. New tasks always use the project-local default unless an override is set.

Pass the same override to `autopilot`, `resume`, `status`, `bootstrap`, or `native` when using a task ID. `resume`, `native`, and `bootstrap --adopt` also accept the full task directory. The runner checks that it can create and atomically replace files before executing. In a restricted workspace, select a writable directory and verify that Git ignores it before storing private evidence.

## Layout

```text
<sessions-root>/<task-id>/
  brief.md
  route.json
  prompt-<first-phase>.md
  <phase reports>.md
  calls/<call-id>.json
  checks/<check-id>.json
  attempts/<attempt-id>/<call-id>/<adapter prompt, logs, sidecar>
  attempts/<attempt-id>/<native phase prompt>
  metrics.jsonl
```

Keep one task's evidence together. Never overwrite a failed report to make the task appear green. Redact secrets and private data from artifacts before sharing them. The eight-character suffix prevents collisions while keeping paths readable.

Task IDs use `YYYY-MM-DD_<task-slug>_<8-hex-id>` and do not encode the branch. Use optional `--title "short title"` on `autopilot` or a new `bootstrap`/`init` session; it only changes the directory/ID, not the stored request. Without a usable title, infer a slug from the request after removing recognizable links, paths and command flags (heuristic, not shell parsing). Names preserve native Unicode scripts, case-fold and normalize to NFC, keep letters/numbers and attached combining marks, and join words with hyphens. The slug is at most 42 Unicode codepoints, cut at a word boundary when possible; controls, path punctuation and other symbols are excluded. Use `task` only if no usable text remains. Existing names and lookups are unchanged. Older external schema validators may reject new non-ASCII IDs; Windows redirected CLI output is UTF-8 unless explicitly overridden by `PYTHONIOENCODING`. `route.json` stores the originating branch in the optional `git_branch` field; it is `null` when no named Git branch is available.

The runner uses an OS lock on the persistent `.0xsdlc.guard` file. It releases when the owning process exits. On upgrade, finish any run started by the previous runtime before reopening its session. `resume --stale-lock-seconds` sets the minimum age for recovery of a legacy `.0xsdlc.lock` whose local owner has exited.

## Native chat

Use the local Python runner from the repo or installed runtime. The default session directory is already covered by the repository's `.agents/` ignore rule.

```text
python scripts/0xSDLC.py autopilot "<request>" --title "<short title>" --native
python scripts/0xSDLC.py native open "<task-directory>" <phase>
python scripts/0xSDLC.py native close "<task-directory>" <attempt-id> --outcome succeeded
```

Open each phase before working on it. Read the returned prompt and write the phase report to the returned artifact path before closing it. `close` validates the artifact and supports `succeeded`, `failed`, `blocked`, and `needs-review`. A verification phase succeeds only with `status: verified`. Use `autopilot --native --phase <phase>` for a standalone, authorized phase. `resume --approve` and `resume --resolve-review` record explicit human decisions. Native test or review findings that need repair stop at `needs-review` for human resolution.

For review, start a fresh chat or model context with the review phase packet, `brief.md`, `spec.md`, the current diff, test evidence, and project instructions. Do not pass the implementer's conversation. Record the context source and any isolation limit in `review.md`; the recorder cannot prove which host context was used. If a review closes with under one second of recorded time, `route.json` gets a `review-duration-warning` event and the CLI prints a warning. The review decision remains unchanged. This detects a suspicious recording boundary, not work done before the phase opened.

Close on the same host and clock epoch. If the phase was abandoned or its clock is unavailable, run `native interrupt "<task-directory>" <attempt-id>` before retrying. The interruption records recovery time separately and leaves the actual finish and elapsed time unknown. Native attempts store unavailable adapter and provider metrics as `null`.

## Captured native command evidence

Run ordinary local build/test/verification commands through the active native attempt:

```text
python scripts/0xSDLC.py native check "<task-directory>" <attempt-id> -- python -m unittest discover -s tests
python scripts/0xSDLC.py native check --cwd subdir --timeout 120 "<task-directory>" <attempt-id> -- python -m unittest
```

Place recorder options (including `--sessions-root` and repeatable `--redact-arg INDEX`) before the task and attempt. The command receives its arguments directly; the recorder adds no shell. Use the existing shell explicitly if a project command requires shell features. The working directory defaults to the routed workspace and may be set to a directory within it.

Each invocation creates a distinct, atomic `checks/<check-id>.json` record with task, phase, attempt ID, argv, cwd, observed result, monotonic wall duration, UTC timestamps, and fingerprints before and after the check. It returns the command's exit status for normal completion (signal exits use the shell convention). Recorder timeout, launch failure, and interruption return 124, 127, and 130 respectively, but do not manufacture a child exit code. A failed launch has no command duration. An interrupted record with unknown actual finish remains unknown after recovery; recovered orphan outcomes carry retrospective provenance. A check does not close the phase or decide an acceptance criterion.

The fingerprint records Git HEAD and a bounded SHA-256 digest of observed tracked and nonignored untracked working-tree contents, excluding the active task directory. It detects dirty-content changes even at the same commit. The scan reads up to 20,000 paths and 256 MiB of file content; missing Git, unreadable/unsupported entries (including submodules), or an exceeded limit result in a null digest with a reason. The digest is not a complete build-input hash: ignored dependencies, environment, external state, and changes that occur and revert during an invocation are not attested. Compare pre/post digests and relevant evidence before reusing a check; a missing or changed digest is not proof of freshness.

Cite the journal path in the phase report and include any relevant redacted terminal error excerpt. stdout/stderr remain live terminal output, not journal fields; environment variables are not captured. Use only authorized, nonsensitive checks. Never put credentials in command arguments; for private arguments, use `--redact-arg` with a zero-based argv index (executable is index 0), repeating as needed for sensitive flags' values or URLs. Redaction affects the journal only, not the executed argv or terminal output. The recorder cannot reliably detect arbitrary credentials. Keep generated evidence local and Git-ignored.

Only commands executed by this native recorder are captured. Adapter-internal, interactive, or otherwise unwrapped commands remain separately sourced evidence; report their available results and limitations rather than inventing capture. This command is not a permission or isolation boundary: the current phase's authority and existing project rules still apply.

## Close-time evidence coverage

Native test and verify close store an optional `check_summary` on the specific phase attempt: recorded, succeeded, failed, not_completed (including timeout and interrupted), stale, unknown, and the observed close-time fingerprint. Result counts partition recorded checks; freshness counts are independent. A matching comparable end fingerprint is fresh; a different digest is stale, and missing or incomparable fingerprints are unknown. `status` displays current attempt counts as of close, including no recorded checks; interrupted or unfinished attempts and legacy summaries are unknown, not reconstructed. Earlier attempts and journals remain unchanged.

Set `check_ids` to unique native check IDs relied on (without paths), and `evidence_source` to `checks`, or declare `external`, `manual`, or `absent` with a specific `evidence_reason`. External/manual may also cite checks. A pass cannot cite failed, unfinished or stale checks; unknown fingerprint freshness requires independent external/manual evidence. Absent evidence cannot support a pass. Mention superseded failures in the report body, not as relied-on citations. Test reports may cite same-task test journals and verification may additionally cite verify journals, including prior attempts if still suitable. Citation and reuse counts are separate from this attempt's recorded checks. Adapter reports use declared external/manual evidence, not native IDs. This records evidence availability, not independent correctness or verified human identity.

## Verification and acceptance

New test and verification artifacts use schema `0.4`. Native test and verify reports in sessions created with route schema `0.6` must use `0.4`, including retries and follow-ups. Closing an older report in such a session is refused without closing the attempt; update the report at the returned artifact path and close again. Sessions actually migrated from earlier route schemas retain compatibility with older artifact formats, identified by their recorded migration history. Historical completed reports are not rewritten. `criteria_outcome` records whether all required criteria passed. `acceptance_status` records `not-required`, `pending`, `accepted` or `rejected` independently. Accepted and rejected decisions cite an explicit human response in `acceptance_evidence`. A verified outcome requires passing criteria and any required acceptance. Ordinary objective tasks can use `not-required` with a stated `acceptance_reason`; visual/reference work starts pending until explicit user response.

`route.json.verification` retains these decisions and the exact report path. `status` displays both outcomes. Legacy reports remain readable with unknown values where fields were absent. This is metadata enforcement, with visual comparison and decision evidence still supplied by the agent and human.

When acceptance is pending, use the existing `resume <task> --resolve-review "<explicit decision reference>"` flow. Open verification again, cite the decision in the new report, and re-evaluate the criteria before closing. Resume alone does not establish acceptance or change a criterion. Prior attempts remain available.

## Native repair continuation

A recorded product test failure (`test_outcome: fail`) or review fix decision (`decision: fix`) with stable `blocking_findings` IDs can be repaired in the same full native change route. The phase stops at `needs-review`; do not edit source outside an open repair phase. Record the explicit review decision and authorized repair scope:

```text
python scripts/0xSDLC.py resume "<task-directory>" --repair --resolve-review "Decision reference A1: repair F-001 within the originally approved scope"
python scripts/0xSDLC.py native open "<task-directory>" fix
python scripts/0xSDLC.py native close "<task-directory>" <fix-attempt-id> --outcome succeeded
python scripts/0xSDLC.py native open "<task-directory>" test
```

Write the report at each returned artifact path and close that phase before opening the next. A reservation runs `fix → test → review`, then returns to the original route for remaining quality-control/verification. A successful fix or review is not a verified task. Previous test/review completion is invalidated when repair begins; original attempts, findings, and reports are retained. A failed retest or review with actionable findings pauses for a new explicit repair decision. Use `--resolve-review` without `--repair` only to revisit the stopped phase's evidence or human decision without making source changes; it does not reserve a repair or reset the budget.

Native and adapter repair reservations share the existing limits: at most two cycles per stable finding and four per route, to bound low-confidence repeated fixes without penalizing unrelated findings. Interrupted or environment-blocked phases retain the in-progress reservation and its attempt history; reopening the same interrupted phase is not a new repair cycle. Never create another session or change a finding ID to bypass a budget. If a retest is environment-blocked, first record changed capability evidence with `--retry-environment` and resume that retest; do not start another fix for the unavailable check.

Only a full native change route with a completed implementation can reserve repairs. Read-only and standalone routes cannot add repair; any original approval gate must already be satisfied and the new scope must remain within it. A CLI-supplied resolution is a declared decision/reference, not authenticated proof of its author. Stop when the scope changes materially or more approval is required.

## Completed-session follow-ups

A completed full native change session can take another explicitly declared same-scope finding or evidence/acceptance check. Record the actual decision reference and stable finding IDs:

```text
python scripts/0xSDLC.py resume "<task-id>" --follow-up repair --finding F-001 --reason "Defect within approved scope" --decision-reference "Decision A1"
python scripts/0xSDLC.py resume "<task-id>" --follow-up verify --finding V-001 --reason "New acceptance evidence" --decision-reference "Decision A2"
```

Use `--finding` repeatedly for multiple IDs. Repair reserves a bounded fix, retest, review, optional quality-control (when routed), then verify sequence. The existing two-cycles-per-finding and four-per-route counters are not reset. If the budget was already exhausted, the opening is refused without altering the old completed record; if a later repair exhausts it while the follow-up is open, stop at needs-review. Evidence/acceptance-only follow-up opens only verify; do not edit product code or tests. For visual or reference-matching work, retain pending acceptance until an actual user response.

Open and close each phase through the recorder. Existing environment retry and human approval requirements still apply, and interrupted phases are recoverable. Neither a successful fix nor a successful review completes the task; new verification is required. Read-only, standalone, retrospective, not-yet-completed or approval-unsatisfied routes cannot reopen. Any new scope must be a new session: `--follow-up new-scope` refuses and points to `autopilot "<new request>" --parent-task <task-id>`. The parent link does not inherit approval or scope. The CLI cannot judge scope or authenticate a reference; ask the user to resolve uncertainty.

Route schema 0.6 stores optional `parent_task_id` and `follow_ups` entries. An entry snapshots the previous completion timestamp, verification result and attempt reference; legacy state projections are retained only when no matching attempt history exists. Unknown historical values stay null. While open, current completion/verification are cleared and status shows the active follow-up rather than a stale verified decision. New completion becomes the normal top-level result, with preceding snapshots and all earlier report/attempt/check records preserved; all follow-up reports have new filenames. `status` shows the parent link. No artifact schema change is involved.

## Environment-blocked test and verification retries

For required test/verification evidence that cannot be obtained because of an environment limitation, add stable IDs to the report's `environment_blockers: ["ENV-001"]` metadata and keep the report status `blocked` (or `needs-review` if a human decision is separately required). Describe the affected criterion, exact command/error or evidence path, the missing capability, and the condition that would make a retry useful. Use `environment_blockers: []` when no required evidence is environment-blocked. Do not change IDs for the same unresolved condition merely because a later attempt uses different wording.

The runner records the gate under `route.json.environment_retry`, including the source artifact/attempt and blocker IDs. `status` displays whether retry evidence is required, recorded, or running. Neither direct `native open` nor adapter `resume --execute --full` may start an environment-blocked phase again without changed-condition evidence.

First resolve or independently check the missing capability, then record the change and a fresh evidence reference (without secrets):

```text
python scripts/0xSDLC.py resume "<task-directory>" --retry-environment "ENV-001: dependency now available; capability probe result A1"
```

For native work, open the stopped phase again after recording this evidence. For adapter execution, add `--execute --full`. If the route is also in `needs-review`, supply the separately required `--resolve-review` human decision.

This records evidence for one retry, not proof that the criterion passes or that the environment really changed. The retry's report must explicitly declare its environment blockers, including `[]` to report that none remain. Repeated blocked, interrupted, or invalid retries need fresh evidence. Reusing identical normalized evidence for the same blocker ID is rejected. Preserve earlier artifacts and attempts; never create a new route just to bypass the gate. If nothing changed, stop and report the exact next action instead of invoking the same phase again.

The gate only acts on declared blocker IDs and recorded evidence; it does not inspect the environment or validate the truth of supplied references. Historical reports without this optional metadata remain readable and retain their existing resume behavior.

## Runtime and decision provenance

New routes and phase attempts record `runtime_identity`, an observed SHA-256 fingerprint of the local runner entry scripts and `scripts/sdlc_core/*.py`, plus Python implementation/version. Completed attempts also record `runtime_identity_end`; historical routes without identity remain unknown rather than being backfilled. A missing or unreadable runner source yields a null digest and an explicit reason.

For initial native/adapter preparation, `prepared_prompt_provenance` identifies the materialized prompt file bytes; native attempts store `prompt_provenance` and adapter call journals store it for each lane/synthesis call. Each record lists the relative resolved library inputs and normalized text SHA-256 actually read (installed or runner fallback); missing optional inputs have null hashes. Prompt file hashes represent the written file, including its project context, not proof that a model consumed it. No model/provider version, executable binary, dynamic code or environment is attested by this inventory. Source can change on disk after import, so it is an observation rather than a signed runtime measurement.

`resume --approve` and `resume --resolve-review` record a CLI-declared decision. Optional `--decision-actor human|agent|unknown` and `--decision-reference "<external decision reference>"` record a claim and reference, never authenticated identity; the runner sets `identity_verified` and `reference_verified` to false. The same metadata applies to bootstrap approval/adoption. New review-resolution events use `review-resolution-recorded` with `legacy_event: human-review-resolved` for readers of the earlier name. Existing events and approvals remain unchanged, with unknown provenance where absent. Verification acceptance evidence is also recorded as artifact-declared, not authenticated.

Agents must still obtain explicit required human approval through their host's authorized interaction surface. The CLI cannot authenticate who supplied its arguments or validate an external reference. Use a real decision reference where available, and do not place credentials or sensitive material in decision text or reference. Keep evidence local and Git-ignored.

## Reading telemetry

- `route.json` stores every phase attempt under `phase_states.<phase>.attempt_history`. An attempt has an ID, UTC start/end, monotonic wall duration, outcome, report paths, call IDs, and Git HEAD at the phase boundaries when available. Git HEAD identifies the commit. It does not attest to a clean working tree.
- `metrics.jsonl` lists adapter calls by ID. Each record links to its phase attempt and evidence paths and records adapter wall time, provider inference time when reported, outcome, and usage. Synthesis links to the same attempt as its parallel lanes. Parallel lane selection persists on resume. Phase wall time includes validation and synthesis. The sum of call durations can exceed phase wall time when calls overlap.
- The route summary reports known totals and `coverage`, the count of calls contributing to each field. `calls` counts started dispatches, including interrupted calls. A missing metric is `null`. A measured zero contributes to coverage. Cost and usage carry their reported source.
- The call journals are written atomically and can rebuild the summary on resume. Legacy JSONL entries without call IDs are preserved and legacy aggregates are kept under `legacy_telemetry`. Historical values with no coverage or reliable call IDs are excluded from new totals. Recovered interruptions carry `provenance: retrospective`; a standalone retrospective report should declare `execution: retrospective` or `resumable: false` and cannot be resumed as a route.
