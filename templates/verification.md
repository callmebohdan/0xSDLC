---
schema_version: "0.4"
task_id: "{{task_id}}"
phase: "verify"
status: "needs-review"
criteria_outcome: "needs-review"
environment_blockers: []
acceptance_status: "pending"
acceptance_reason: ""
check_ids: []
evidence_source: "absent"
evidence_reason: ""
acceptance_evidence: ""
agent: "verifier"
inputs: ["brief.md", "spec.md", "implementation.md", "test-report.md", "review.md"]
assumptions: []
---

# Verification

<!-- `verified` is a proof decision, not a confidence statement. Every required criterion needs evidence. -->

Set `check_ids` to unique native check IDs relied on (without paths), and `evidence_source` to `checks`, or declare `external`, `manual`, or `absent` with a specific `evidence_reason`. External/manual may also cite checks. A pass cannot cite failed, unfinished or stale checks; unknown fingerprint freshness requires independent external/manual evidence. Absent evidence cannot support a pass. Mention superseded failures in the report body, not as relied-on citations. Verify may reuse still-current test checks.

## Verification scope

- Current route and phase:
- Implementation version/diff:
- Spec version:
- Reviewer/test report versions:

## Acceptance-criteria evidence

| Criterion | Direct evidence | Evidence freshness | Result | Gap/action |
| --- | --- | --- | --- | --- |

Use `pass`, `fail`, `blocked`, `needs-review`, or `not-required`. An unavailable environment capability or failed required command keeps the affected criterion `blocked` or `needs-review`; do not mark it passing because unrelated checks passed. Overall status cannot be `verified` while any required criterion is blocked or needs review.

Set `criteria_outcome` to `pass` only when every required criterion passes. Use `fail` for a demonstrated mismatch, `blocked` for unavailable required proof, or `needs-review` for unresolved interpretation. Compare the original request with the specification and list any omitted requirement here before deciding.

## Reference comparison, when required

| Requirement / reference state | Implementation difference | Direct comparison evidence | Result / next action |
| --- | --- | --- | --- |

Identify the reference revision, states and viewport sizes. Element presence does not establish layout, typography, interaction or visual fidelity. Mark unperformed comparisons explicitly.

## User acceptance

- Required by task / project rule and reason, or why not required:
- Status matching `acceptance_status`, using `not-required`, `pending`, `accepted` or `rejected`:
- Decision owner and reference to their explicit response, matching `acceptance_evidence`:
- Outstanding manual checks / decisions:

Use `acceptance_reason` for `not-required` with a specific explanation. Visual or reference-matching work stays `pending` until an actual user response. Passing checks do not establish human acceptance. Use `pending` until a required decision is recorded. For `accepted` or `rejected`, cite an explicit human response covering this implementation and scope. Earlier permission to implement and silence are insufficient. User acceptance does not turn a failing required criterion into a pass. Record any approved requirement change explicitly before re-evaluation.

## Required gates

| Gate | Required? | Evidence/approval | Result |
| --- | --- | --- | --- |
| Tests | | | |
| Review | | | |
| Security/privacy | | | |
| Migration/public contract | | | |
| Human approval | | | |

## Unresolved failures, gaps, and risks

- Environment-blocker IDs, affected criteria, specific error/evidence, missing capability, and change required before retry (use `environment_blockers: []` if none):

## Decision

- Status: `verified` / `needs-review` / `blocked`
- Decision rationale:
- Acceptance status and decision reference, if applicable:

## Handoff

- Changed files:
- Commands/evidence to reproduce:
- Residual risks:
- Next action:
