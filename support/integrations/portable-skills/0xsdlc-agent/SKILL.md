---
name: "0xsdlc-agent"
description: "Run one named 0xSDLC phase agent such as specify, audit, design, plan, implement, test, review, quality-control, fix, or verify in the current repository."
disable-model-invocation: true
---

# 0xSDLC phase agent

Use the named phase contract from `0XSDLC_AGENTS_HOME` when set, otherwise the user-level `.agents/0xsdlc` directory (Windows: `%USERPROFILE%\\.agents\\0xsdlc`). Supported phase names are `specify`, `audit`, `design`, `plan`, `implement`, `test`, `review`, `quality-control`, `fix`, and `verify`; select the corresponding contract under `support/agents/` or the root-level `0xSDLC-*` folders. Resolve the project root from the current workspace (Git root when available). Read the root `AGENTS.md` and the nearest nested instruction files that apply to the files in scope, along with the selected contract, task brief, and relevant prior artifacts. Do not treat the installed runtime's `AGENTS.md` as project instructions. `quality-control` is a manual/opt-in evidence-integrity gate and is never added to the default route.

Use the installed `scripts/0xSDLC.py` and its `docs/session-output.md`. In an existing native task, open the requested routed phase with `native open`. For standalone work, first prepare `autopilot "<request>" --native --phase <phase>`. Use `--sessions-root` when supplied, then `0XSDLC_SESSIONS_ROOT`, then `<project-root>/.agents/0xSDLC/sessions`. Never place new project task artifacts inside the shared runtime library. If the default is denied and no root was requested, pass a writable Git-ignored directory.

Perform only the requested phase. Write its report to the path returned by `native open`, then use `native close` with the outcome. Use `native check <task> <attempt-id> -- <command> <args>` for authorized ordinary local checks and cite the journal path in the report. Follow the session-output guidance on redaction and fingerprint limits. Use `native interrupt` to recover an abandoned attempt. Do not repeat environment-blocked test or verification phases: preserve stable blocker IDs and use `resume --retry-environment` only with fresh changed-condition evidence. Preserve the specification as source of truth and report changed files, commands, evidence, assumptions, failures, and remaining risks. Ask before dependencies, CI/release changes, public API changes, migrations, destructive actions, or secrets.
