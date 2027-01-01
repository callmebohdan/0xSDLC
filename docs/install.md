# Local rollout

## Prerequisites

- Python 3.10 or newer. Python 3.14 is supported.
- A repository to inspect. `init` checks whether root `AGENTS.md` is missing or lacks guidance reflected in repository build, test, CI, and style evidence; it prepares a task-local draft for review before adoption.
- An installed provider CLI only if `--execute` will be used.

On Windows, use a fresh terminal after changing PATH. If PATH is not refreshed, call the interpreter directly, for example:

```powershell
& 'C:\Users\bohan\AppData\Local\Programs\Python\Python314\python.exe' scripts\validate_harness.py
```

## Publish the global contract library

From this repository:

```text
python scripts\install.py
```

The shared runtime library is installed into `%USERPROFILE%\\.agents\\0xsdlc` on Windows or `~/.agents/0xsdlc` on macOS/Linux. Project instructions and project task artifacts use the current repository: `AGENTS.md` (plus applicable nested `AGENTS.md` files) and `<project-root>/.agents/0xSDLC/sessions/<task-id>/`. These locations serve different purposes.

The first install refuses occupied destinations unless you request an upgrade. `--upgrade` (the backward-compatible `--force` alias) replaces published contract paths and verified managed skill folders. It preserves legacy runtime `sessions/`, project-local `.agents/0xSDLC/sessions/`, sibling skills, and other files outside those managed paths. Runtime contract paths still follow the existing replacement policy. Skill folders with unknown files, altered content, or unexpected links are preserved and stop the upgrade; unverified legacy Cursor folders are left in place. The installer stages changes and restores verified retired folders if publication fails.

For a controlled location:

```text
python scripts\install.py --agents-dir C:\path\to\.agents\0xsdlc
```

Set `0XSDLC_AGENTS_HOME` to make the orchestrator use another published copy. The repository's root-level contract folders remain the source fallback.

## Windows hourly auto-update

Automatic updates are optional. They use Windows Task Scheduler under your signed-in, limited user account; no administrator privileges, stored password or persistent daemon are required. Run from a checkout of this repository:

```powershell
python scripts/0xsdlc-autoupdate.py install
python scripts/0xsdlc-autoupdate.py status
python scripts/0xsdlc-autoupdate.py run
python scripts/0xsdlc-autoupdate.py uninstall
```

`install` attempts an update now, copies the updater into `%USERPROFILE%\.0xsdlc-updater\updater.py`, and registers **0xSDLC auto-update** for every hour while you are signed in. If the initial attempt fails or defers, inspect status; scheduled checks can retry. `run` requests one check using the same safeguards. `uninstall` removes only the scheduled task, leaving the runtime, clone, logs and sessions intact. The scheduled copy does not update itself. After this skill-layout change reaches `main`, run `install` from an updated checkout to replace the scheduled copy; the old updater expects four populated skill locations and cannot verify the new layout. Once installed, the same commands can run against the copied updater script rather than your checkout.

The updater fetches only `https://github.com/callmebohdan/0xSDLC.git` main into its own clone. It does not use a configurable upstream or manipulate your working checkout. A dirty clone, unexpected Git configuration, divergent recorded commit or a custom destination override stops automatic publishing. The built-in user-level runtime and provider skill locations are used; custom installations should continue using the manual rollout command. Before publishing a change, it runs all unit tests, harness validation and a staged temporary-home install, then compares the installed managed paths with the staged candidate. A failed validation cannot install. Network operations and tests are bounded; a live staged publication is not forcibly timed out, to avoid leaving a partial replacement. Last verified revision and managed-file fingerprint are recorded only after successful readback. `status` reports the last verified installed revision, whether managed files still match it, scheduled check details and recent log. A successful scheduled exit may mean a deferred/no-change check, not a new install.

The installer serializes cooperating manual and scheduled installers that share a destination using OS-held locks. It stages files and rolls back ordinary filesystem failures; incomplete staging/rollback data is preserved and blocks future publication until inspected. Each stage records its destination name; if execution is interrupted, inspect the destination and `backup` in each stage before recovery. Do not delete staging folders blindly. The scheduled task disallows hard termination and does not force a live publication timeout; a hung installer may require manual diagnosis, and a power failure can still interrupt publication. Project and legacy sessions, unrelated sibling skills and files outside managed paths are never intentionally replaced. First enrollment adopts an already matching installation or installs into empty managed paths. Existing unverified or locally modified managed paths are not overwritten: inspect them and deliberately run the manual upgrade first if appropriate, then retry enrollment. Later unexpected managed-file drift also defers; the installer checks the expected managed snapshot while holding destination locks before publishing. Enable automatic updates only if you trust this repository's main branch to install code under your user account.

### Idle checks and coverage

Before validating/publishing a new revision, the updater checks for active 0xSDLC/installer Python processes, destination locks, and project session indicators. It scans the legacy runtime sessions and known project roots under Documents (github, Development, Codex) and the system drive's workspace directory. Supply additional roots or explicit session directories when enabling updates:

```powershell
python scripts/0xsdlc-autoupdate.py install --project-root "D:\Projects" --session-root "D:\DevSessions"
```

A running route or held task lock defers an update; recent nonterminal activity defers for 30 minutes. Old paused/prepared routes do not block indefinitely. A stale running route must be recovered/interrupted through the normal native workflow before automatic updates can proceed. Scanning is bounded and fails closed on a detected scan limit; use manual installation if the default or configured scan is too large. The updater cannot discover every custom session root or prove that a coding host is idle between phase commands. Older installers and clients that do not share these locks can race with an update. These are best-effort idle checks, not a global workflow lock. Prefer updating while no work is in progress, and use manual installation if your work cannot tolerate a runtime change.

## Dry-run first

Initialize a repository and inspect its build, test, CI, and `AGENTS.md` readiness before the first task:

```text
python scripts\0xSDLC.py init --workspace C:\path\to\repo
```

Use `--check` for a console-only report. If the instructions need work, review the session's `readiness.md` and `agents-draft.md`, then adopt the reviewed draft with the printed `init --adopt ... --approve ...` command.

```text
python scripts\0xSDLC.py autopilot "Add CSV export to reports"
python scripts\0xSDLC.py status
```

Inspect `<project-root>\\.agents\\0xSDLC\\sessions\\<task-id>\\brief.md`, `route.json`, and the first prompt before execution. The runtime library path is not used for new project sessions.

The rollout command publishes runtime contracts plus Codex and Claude Code skill wrappers:

```text
python scripts\\install.py --upgrade
```

Codex uses user-level `.agents/skills`; its display metadata is published there too. Claude Code uses `.claude/skills`. The installer no longer publishes `.codex/skills` or `.cursor/skills` wrappers. On upgrade it retires only exact verified installer-managed folders at those old locations. The `--codex-skills-dir`, `--cursor-skills-dir`, and deprecated `--skills-dir` options select legacy retirement paths; `--portable-skills-dir` or `--shared-skills-dir` selects the shared destination, and `--claude-skills-dir` selects Claude's. `--skip-codex-skills` now reports an error because it cannot omit Codex without omitting the shared location; use `--skip-provider-skills` for contracts only. Repeat an initial install with no flags only when targets are empty; use `--upgrade` for existing installations. The managed marker in each new skill folder lets later upgrades reject local edits.

Filesystem placement does not prove interactive discovery. Restart or rescan each host and run a harmless invocation before recording live conformance.

## Configure a provider

```powershell
$env:0XSDLC_CODEX_COMMAND = 'codex exec --file {prompt_file}'
python scripts\0xSDLC.py autopilot "Add CSV export to reports" --model codex --execute
```

Start with a harmless test task. Review the provider's tool permissions and command semantics before giving it write access.

Engineering-practice supplements are published with the runtime contracts. They are selected automatically by phase and detected language. `--maintainability-review` also requires a provider profile with parallel-process capability because it runs beside the primary review.

## Validation

```text
python scripts\validate_harness.py
```

Validation checks the repository source library and manifest. It does not prove that a provider CLI is installed, that a remote model is available, or that an application task is correct.

## Updating the library

1. Change the versioned files under the root-level `0xSDLC-*`, `support/`, `templates/`, or convention folders.
2. Run validation and a representative dry-run.
3. Review the diff as a harness change.
4. Republish with `scripts/install.py --upgrade` to replace the managed 0xSDLC paths.
5. Record compatibility or migration notes if contracts or templates changed.
