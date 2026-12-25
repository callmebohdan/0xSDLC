---
schema_version: "0.4"
task_id: "{{task_id}}"
phase: "test"
status: "needs-review"
test_outcome: "needs-review"
check_ids: []
evidence_source: "absent"
evidence_reason: ""
environment_blockers: []
agent: "tester"
inputs: ["spec.md", "implementation.md", "audit.md"]
assumptions: []
---

# Test report

## Test scope

- Implementation/task slice:
- Acceptance criteria under test:
- Excluded checks and why:
- Environment/platform:

## Baseline

- Baseline command:
- Baseline result:
- Pre-existing failures:

## Commands run

| Command | Working directory | Exit code | Result | Duration/limit | Evidence reference |
| --- | --- | ---: | --- | --- | --- |

Set `check_ids` to unique native check IDs relied on (without paths), and `evidence_source` to `checks`, or declare `external`, `manual`, or `absent` with a specific `evidence_reason`. External/manual may also cite checks. A pass cannot cite failed, unfinished or stale checks; unknown fingerprint freshness requires independent external/manual evidence. Absent evidence cannot support a pass. Mention superseded failures in the report body, not as relied-on citations.

## Acceptance criteria results

| Criterion | Scenario/input | Expected | Actual | Evidence | Result |
| --- | --- | --- | --- | --- | --- |

Use `pass`, `fail`, `blocked`, `needs-review`, or `not-required`. If a required check cannot run because a command, permission, service, or tool is unavailable, do not mark the affected criterion as passing.

## Edge and negative cases

| Case | Expected | Actual | Evidence | Result |
| --- | --- | --- | --- | --- |

## Failures and classification

| Failure | Classification | Exact command / working directory / exit code | Exact error excerpt or stderr artifact path | Impact | Owner/next action |
| --- | --- | --- | --- | --- | --- |

Use stable `environment_blockers` IDs for unavailable required evidence, with the missing capability and condition/evidence needed for a retry. Do not create a new ID for the same unresolved blocker. Preserve the original command and concise error output (or a path to the complete stderr artifact) before trying a workaround. Classify platform, dependency, network, service, and permission failures as `environment`; record the workaround and rerun as separate evidence. Redact secrets and personal data, not diagnostic details needed to reproduce the failure.

## Coverage gaps and limitations

- Untested behavior:
- Unavailable service/tool:
- Flaky or skipped test:
- Environment limitation:

## Recommendation

- Status: `ready` / `needs-review` / `blocked`
- Test outcome: `pass` / `fail` / `needs-review`
- Stable `blocking_findings` IDs when outcome is `fail` (required for bounded automatic repair)
- Reason:
- Next action:
