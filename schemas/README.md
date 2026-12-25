# Runtime schemas

`route.schema.json` defines the current machine-readable task state. `artifact.schema.json` defines the metadata at the top of every Markdown handoff. The Python runner performs the required dependency-free subset of these checks; external tooling may use a full JSON Schema validator.

Route schema `0.5` is current. It adds explicit task intent (`change`, `diagnose`, or `assessment`) and the opt-in quality-control route flag. The JSON Schema and dependency-free runtime validator both reject read-only routes containing `implement`, `fix`, or `approval`. The runner migrates `0.2`–`0.4` routes in memory, writes an explicit `route-migrated` event, and preserves `route.json.bak` before saving the migrated form. Artifact schemas `0.1` and `0.2` are accepted so existing sessions remain readable. Unknown versions stop with a clear error rather than being guessed into compatibility.

Migration to `0.5` supplies `mode: "change"` and `routing.quality_control: false` for old routes. Within a current schema, optional routing fields are normalized explicitly and recorded as route events.

Optional attempt history, nullable usage totals, and per-metric coverage extend `0.5` without requiring a format change for existing routes. On resume, the runner retains legacy aggregates under `legacy_telemetry` and rebuilds covered totals from call journals. See [Sessions and output](../docs/session-output.md) for the call record layout.

The optional `git_branch` route field records the branch at task creation independently of the task ID. It is `null` outside a named Git branch; older routes without the field remain valid.

## Artifact schema 0.3

New verification reports use `0.3`. They require `criteria_outcome` (`pass`, `fail`, `blocked`, `needs-review`) and `acceptance_status` (`not-required`, `pending`, `accepted`, `rejected`). Accepted or rejected decisions require a nonempty explicit human decision reference in `acceptance_evidence`. `verified` requires `criteria_outcome: pass` and acceptance `not-required` or `accepted`.

Artifact schemas `0.1` and `0.2` remain valid. No historical report is rewritten. Reports without the new fields retain unknown criterion/acceptance summaries rather than acquiring inferred acceptance. If a legacy verification report supplies the new fields, their consistency is checked. Version `0.2` and `0.3` test artifacts both require `test_outcome`.

Route schema `0.5` gains an optional `verification` summary with the artifact path, report status, criterion result, acceptance status and decision reference. Missing legacy values are null. Native and adapter execution both populate it, including honest stops. The `status` command displays criterion and acceptance outcomes when available.

The validator enforces consistency of declared metadata. It cannot independently establish visual fidelity, completeness of criteria or authenticity of a cited human decision. Those require the direct evidence and explicit responses specified by the phase contracts.

Schema changes must include migration behavior, regression tests, and release notes. Never rewrite old task artifacts solely to make them appear current.
