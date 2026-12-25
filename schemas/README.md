# Runtime schemas

`route.schema.json` defines the current machine-readable task state. `artifact.schema.json` defines the metadata at the top of every Markdown handoff. The Python runner performs the required dependency-free subset of these checks; external tooling may use a full JSON Schema validator.

Route schema `0.6` is current (artifact schema is `0.4`). It adds explicit task intent (`change`, `diagnose`, or `assessment`) and the opt-in quality-control route flag. The JSON Schema and dependency-free runtime validator both reject read-only routes containing `implement`, `fix`, or `approval`. The runner migrates `0.2`–`0.5` routes in memory, writes an explicit `route-migrated` event, and preserves `route.json.bak` before saving the migrated form. Artifact schemas `0.1`–`0.4` are accepted so existing sessions remain readable. Unknown versions stop with a clear error rather than being guessed into compatibility.

Older migration rules supply `mode: "change"` and `routing.quality_control: false` for old routes. Within a current schema, optional routing fields are normalized explicitly and recorded as route events.

Optional attempt history, nullable usage totals, and per-metric coverage extend `0.5` without requiring a format change for existing routes. On resume, the runner retains legacy aggregates under `legacy_telemetry` and rebuilds covered totals from call journals. See [Sessions and output](../docs/session-output.md) for the call record layout.

The optional `git_branch` route field records the branch at task creation independently of the task ID. It is `null` outside a named Git branch; older routes without the field remain valid.

## Initial routing decisions

`routing-decision.schema.json` describes the optional `--routing-decision` JSON input. It requires a classification, intent mode, design choice, observable reason and list of planned sensitive effects. The runtime validates this structure before creating a session and promotes declared sensitive change effects to a high-risk route with design and approval. Standalone implementation cannot bypass this gate. Read-only decisions cannot declare planned sensitive changes.

Route schema `0.5` adds optional `routing_decision` provenance. It records the normalized initial decision, source (`decision-file`, `cli`, or `heuristic`), reason and any safety adjustment. Later audit evidence can add gates without rewriting this initial record. Older routes remain valid and their original decision provenance stays unknown.

Decision validation checks declared effects and choices. It cannot prove that an agent found every sensitive effect or correctly interpreted user authorization. The audit contract requires that scope check. Wording heuristics remain a limited fallback with synthetic English/Ukrainian regressions.

## Artifact schema 0.4

New test and verification reports use `0.4`. Set `check_ids` to unique native check IDs relied on (without paths), and `evidence_source` to `checks`, or declare `external`, `manual`, or `absent` with a specific `evidence_reason`. External/manual may also cite checks. A pass cannot cite failed, unfinished or stale checks; unknown fingerprint freshness requires independent external/manual evidence. Absent evidence cannot support a pass. Mention superseded failures in the report body, not as relied-on citations. Verification may cite fresh same-task test checks. Not-required acceptance requires a stated `acceptance_reason`. They require `criteria_outcome` (`pass`, `fail`, `blocked`, `needs-review`) and `acceptance_status` (`not-required`, `pending`, `accepted`, `rejected`). Accepted or rejected decisions require a nonempty explicit human decision reference in `acceptance_evidence`. `verified` requires `criteria_outcome: pass` and acceptance `not-required` or `accepted`.

Artifact schemas `0.1`–`0.3` remain valid. Native closing of test/verify in a route created with schema `0.6` requires artifact `0.4`; the existing `route-migrated` event records the exception for earlier route schemas. Historical artifact validation and adapter execution remain unchanged. No historical report is rewritten. Reports without the new fields retain unknown criterion/acceptance summaries rather than acquiring inferred acceptance. If a legacy verification report supplies the new fields, their consistency is checked. Version `0.2`–`0.4` test artifacts both require `test_outcome`.

Route schema `0.6` retains the optional `verification` summary with the artifact path, report status, criterion result, acceptance status and decision reference. Missing legacy values are null. Native and adapter execution both populate it, including honest stops. The `status` command displays criterion and acceptance outcomes when available.

The validator enforces consistency of declared metadata. It cannot independently establish visual fidelity, completeness of criteria or authenticity of a cited human decision. Those require the direct evidence and explicit responses specified by the phase contracts.

Schema changes must include migration behavior, regression tests, and release notes. Never rewrite old task artifacts solely to make them appear current.

Route schema `0.6` adds optional parent linkage and completed-session follow-up history. Migration of schema 0.5 only updates the schema version and records the migration event; it does not backfill completion, verification, attempts, or history. Schema 0.6 prevents an older runner from silently continuing a reopened route without understanding the new state invariants. Previous completion snapshots are retained, with null historical unknowns; only a new successful verification closes an open follow-up.

Task IDs retain the date, slug and eight hexadecimal suffix. The schema accepts old ASCII slugs and new Unicode single-component slugs; the generator restricts new slugs to normalized letters, numbers, attached combining marks and hyphens, up to 42 codepoints. The portable regex checks the ID structure and excludes separators and unsafe path characters rather than enforcing Unicode category rules. Earlier ASCII-only schema validators may reject new names; no migration or rename is required for existing IDs.
