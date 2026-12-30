---
schema_version: "0.2"
task_id: "{{task_id}}"
phase: "specify"
status: "ready"
agent: "specifier"
inputs: ["brief.md"]
assumptions: []
---

# Specification

<!-- Write behavior and evidence, not a premature implementation plan. Give every important requirement an ID. -->

## Problem, users, and outcome

- Problem:
- Primary users/actors:
- Desired outcome:
- Why this matters:

## User journeys

### J1 — Primary journey

1. Given:
2. When:
3. Then:

### J2 — Failure, empty, or recovery journey

1. Given:
2. When:
3. Then:

## Functional requirements

| ID | Requirement | Priority | Observable evidence |
| --- | --- | --- | --- |
| FR-1 | | Must/Should | |

## Non-functional requirements

| ID | Area | Requirement / threshold | Evidence |
| --- | --- | --- | --- |
| NFR-1 | Security/performance/accessibility/reliability/compatibility/operations | | |

## Acceptance criteria

<!-- Each criterion must be independently testable. Avoid “works well” or “secure” without observable detail. -->

| ID | Given | When | Then | Evidence type |
| --- | --- | --- | --- | --- |
| AC-1 | | | | |

## Existing behavior to preserve when rewriting

<!-- One row per user-visible behavior of each existing function or screen being rewritten. Link every preserved behavior to an acceptance criterion above. Use "not applicable" only when no existing target is rewritten. -->

| Target | Current visible behavior and evidence | Requested change | Behavior to preserve | Acceptance criterion |
| --- | --- | --- | --- | --- |
| | | | | |

## Reference requirements and acceptance, when applicable

- Reference revision and relevant states / viewports:
- Differences to resolve and direct comparison method:
- Required user acceptance, reason and decision owner, or why not required:
- Outstanding product decisions:

Trace these requirements to acceptance criteria. Element presence alone does not prove reference fidelity.

## Edge cases and failure behavior

- Empty or missing input:
- Invalid or malformed input:
- Boundary values / large input:
- Duplicate request / retry / idempotency:
- Unauthorized or forbidden actor:
- Concurrent or partial failure:
- Network/service unavailable:
- Time, locale, timezone, encoding:
- Backward compatibility:

## Invariants

-

## Boundaries and non-goals

-

## Decisions and unresolved questions

| ID | Decision/question | Options | Decision owner | Status |
| --- | --- | --- | --- | --- |

## Definition of done

- [ ] Every Must requirement has acceptance evidence.
- [ ] Failure behavior is specified.
- [ ] Security, privacy, and compatibility impact is addressed.
- [ ] Tests or other evidence can be run without guessing.
- [ ] Human approvals are identified.
