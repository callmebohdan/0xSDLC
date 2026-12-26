# 0xSDLC

0xSDLC is a lightweight, model-neutral harness for reliable software changes with AI coding agents.

```mermaid
flowchart TD
    request([Request]) --> mode{Change code?}

    mode -->|No: diagnose| diagnose["Audit → Test → Review<br/>→ QC* → Verify"]
    mode -->|No: assess| assess["Specify → Audit → Design* → Plan<br/>→ Review → QC* → Verify"]
    diagnose --> report([Findings, no code changes])
    assess --> report

    mode -->|Yes| specify["Specify<br/>(skipped for small tasks)"]
    specify --> audit[Audit]
    audit --> design["Design*"]
    design --> plan[Plan]
    plan --> approval{{"Human approval*<br/>(high-risk or requested)"}}
    approval --> implement[Implement]
    implement --> test[Test]
    test -->|Pass| review[Review]
    review -->|Approve| quality["Quality control*"]
    quality --> verify[Verify]
    verify -->|Proven| done([Verified])

    test -->|Defect| repair{{"Repair gate<br/>(scope, approval, budget)"}}
    review -->|Defect| repair
    repair -->|Allowed| fix["Fix<br/>(max 2 per finding, 4 per task)"]
    fix --> test
    repair -->|Not allowed| human([Stop for human decision])
    verify -->|Proof missing| human

    done -.->|Repair follow-up| repair
    done -.->|Verify-only| verify
    done -.->|New scope| linked([New linked session])

    classDef gate fill:#fff3cd,stroke:#b7791f,color:#1f2937
    classDef stop fill:#fde2e2,stroke:#b91c1c,color:#1f2937
    classDef good fill:#dcfce7,stroke:#15803d,color:#1f2937
    class approval,repair gate
    class human stop
    class done,report good
```

\* Optional phases. Design and approval are required for high-risk changes; approval may also be requested. Quality control (QC) runs only when requested, including read-only routes. Verification requires proven criteria and satisfied acceptance; missing proof or acceptance stops the task. Native repair requires an explicit scoped decision and stable findings; adapter repair may proceed within the authorized scope and budget. Any phase can stop for missing input or evidence; an environment blocker requires changed-condition evidence before retry.

Dashed follow-up paths apply only to completed full native change sessions. Such a session can reopen only after required approvals are satisfied and with a reason, stable finding IDs and a decision reference. A same-scope repair repeats fix, test, review, routed quality control and verification within the existing budget. An evidence/acceptance-only follow-up repeats verification without code changes. New scope starts a separate linked session (`--parent-task`); prior completion and evidence are preserved.

The goal is not to make an AI agent autonomous at any cost. The goal is to make AI-assisted engineering understandable, repeatable, recoverable, and safe enough to supervise.

## Quick start

Requires Python 3.10+ and Git. From a new checkout:

```shell
git clone https://github.com/callmebohdan/0xSDLC.git
cd 0xSDLC
python scripts/install.py
```

For an existing installation, update your clean main checkout and run:

```shell
git pull --ff-only origin main
python scripts/install.py --force
```

This publishes the user-level runtime and portable skills, preserving project sessions and sibling skills. Restart or rescan your coding host, then invoke the installed autopilot or agent skill.

### Optional hourly updates (Windows)

From the repository, enable automatic user-level updates while signed in:

```powershell
python scripts/0xsdlc-autoupdate.py install
python scripts/0xsdlc-autoupdate.py status
python scripts/0xsdlc-autoupdate.py uninstall
```

The updater uses a separate clone of this repository's main branch, runs the full regression suite and a staged install before publishing, and defers when known sessions or installers are active. It does not touch your working checkout. Uninstalling the scheduled task leaves 0xSDLC installed. See [installation and automatic-update safeguards](docs/install.md#windows-hourly-auto-update) for supported locations, manual checks and limitations.

## Why 0xSDLC exists

Coding models are good at producing code quickly, but speed alone does not guarantee that the change solves the right problem. Common failures include:

- requirements disappearing into chat history;
- implementation beginning before the behavior is defined;
- changes being made in the wrong files or at the wrong scope;
- tests proving only that code runs, not that the requested behavior is correct;
- reviewers seeing incomplete context;
- failures being patched repeatedly without a stopping rule;
- agents claiming success without durable evidence.

0xSDLC addresses these problems with small phase agents, explicit input/output contracts, durable Markdown artifacts, structured route state, human gates, and provider-neutral adapters.

## When to use it

Use 0xSDLC when a task benefits from traceability, independent checking, or a controlled handoff between AI sessions:

| Situation | Recommended route | Why |
| --- | --- | --- |
| Typo, isolated test, or obvious local correction | `audit → plan → implement → test → review → verify` | Keeps process proportional to risk |
| Feature, bug fix, refactor, or multi-file change | `specify → audit → design → plan → implement → test → review → verify` | Defines behavior before implementation |
| Investigate a symptom without changing code | `audit → test → review → verify` (`--mode diagnose`) | Preserves a read-only boundary |
| Assess a repository or proposal | `specify → audit → [design] → plan → review → verify` (`--mode assessment`) | Produces recommendations without implementation or product tests |
| Security, authentication, secrets, migration, deletion, production, payment, privacy, or public API work | Standard route plus `approval` before implementation | Makes blast radius and human authorization explicit |

Do not use the harness to disguise an unclear product decision. If two interpretations could lead to materially different behavior, the specification or human gate should stop and expose that decision.

## What it provides

### Focused subagents

Each agent has one responsibility:

- `specify`: define observable behavior and acceptance criteria;
- `audit`: inspect the repository, constraints, and existing patterns;
- `design`: choose the smallest safe technical approach;
- `plan`: divide the work into verifiable implementation slices;
- `implement`: change one planned slice;
- `test`: run focused behavioral and regression checks;
- `review`: independently assess correctness, risk, and contract conformance;
- `fix`: resolve one review finding with evidence;
- `verify`: map every acceptance criterion to final proof.

Intake is intentionally folded into the generated brief and specification. Quality control is an executable but opt-in evidence-integrity gate (`--quality-control`) for release, compliance, regulated, or other high-assurance work; it is not a default phase.

### Durable handoffs

Every phase produces a named artifact such as `spec.md`, `audit.md`, `design.md`, `plan.md`, `implementation.md`, `test-report.md`, `review.md`, or `verification.md`. The artifacts preserve:

- the source request and scope;
- assumptions and unresolved decisions;
- acceptance criteria and invariants;
- changed files and commands;
- evidence, failures, limitations, and residual risks;
- the exact next action.

The next agent can continue from these files without replaying the entire conversation.

### Controlled autonomy

Autopilot selects a risk-based route, invokes configured model adapters, records phase transitions in `route.json`, validates artifact metadata, pauses at approval gates, and stops on missing proof or unsafe conditions. It does not silently approve production actions, secrets, destructive changes, or unresolved requirements.

Review findings can trigger `fix → test → review`, but recovery is bounded: each stable finding receives at most two attempts and a cycle receives at most four total attempts.

In change mode, a test report with `test_outcome: fail` and stable finding IDs enters the same bounded repair loop. Diagnosis and assessment routes never invoke implementation or automatic repair. `needs-approval` is reserved for an explicit approval gate; `needs-review` pauses for human judgment and requires an explicit resolution before the affected phase is rerun.

### Model neutrality

The core contracts do not depend on a vendor SDK. Codex, Claude, Cursor, Qwen, Llama, and future providers can use the same phase semantics and artifact schemas through provider-specific integration wrappers.

## Lifecycle boundary

0xSDLC takes engineering work through local verification and a human handoff. It does not implicitly merge, release, deploy, operate, monitor, maintain, or retire a product. Production and release actions require separate explicit authorization and project-owned procedures.

## AI maturity

0xSDLC is a strong L2 system with early L3 capabilities.

It already provides repeatable workflows, phase boundaries, structured artifacts, risk-based routing, approval gates, resumable routes, evidence checks, bounded recovery, and optional independent audit/review lanes.

It is not yet a full L3/L4 platform. The runner already has versioned route and artifact schemas, atomic route writes, per-task locking, interrupted-run recovery, dynamic route events, cost/call telemetry, provider capability profiles, project bootstrap, and explicit synthesis of parallel evidence. The remaining path to L3 is operational proof: cross-provider conformance, representative evaluations, measured quality/cost thresholds, provider health/cancellation, and policy-enforced tool permissions.

## Repository layout

```text
0xSDLC/
├── 0xSDLC-{autopilot,design,fix,implement,plan,verify}/  regular agents
├── support/
│   ├── agents/                                           less-frequent agents
│   ├── conventions/                                      shared rules
│   ├── adapters/                                         provider invocation contracts
│   ├── integrations/                                     provider-specific wrappers
│   └── mcp/                                              optional tool integration boundary
├── templates/                                             artifact templates and skill tests
├── orchestrator/                                          manifest and route metadata
├── docs/operations/                                       operating procedures
├── docs/                                                  rationale and reference
└── scripts/                                               dependency-free Python tooling
```

`AGENTS.md` remains at the repository root as the project-level instruction file.

Source contracts are versioned in this repository. Provider integrations consume the published model-neutral contracts. The installed runtime library lives in the user-level agent directory, while task state, reports, call telemetry, and recovery evidence live with the project:

```text
<repository>\\.agents\\0xSDLC\\sessions\\YYYY-MM-DD_short-description_XXXXXXXX\\
```

This keeps each project's evidence together and Git-ignored, without mixing it with the shared runtime library. For workspaces outside a Git repository, 0xSDLC uses the workspace directory as the project root. Existing sessions in `%USERPROFILE%\\.agents\\0xsdlc\\sessions` remain discoverable by task ID as a legacy location.

## Use the installed skills

Follow the [Quick start](#quick-start) to publish the runtime and portable skill wrappers. The installer does not install provider CLIs or configure credentials.

The contract library is shared; the invocation surface is provider-specific:

| Tool | Native invocation surface | Current 0xSDLC integration | Where native wrappers live |
| --- | --- | --- | --- |
| Codex | `$0xsdlc-autopilot`, `$0xsdlc-agent` | Native wrappers installed by this rollout | `%USERPROFILE%\\.codex\\skills` |
| Claude Code | `/0xsdlc-autopilot`, `/0xsdlc-agent` | Portable wrappers installed by this rollout | `%USERPROFILE%\\.claude\\skills` |
| Cursor | `/0xsdlc-autopilot`, `/0xsdlc-agent` | Portable wrappers installed by this rollout | `%USERPROFILE%\\.cursor\\skills` or `%USERPROFILE%\\.agents\\skills` |
| Qwen, Llama, Kiwi, other tools | Tool-specific command, skill, slash command, or rules mechanism | Shared library or adapter, if the tool supports one | Provider-specific location |

`$` and `/` are not 0xSDLC commands by themselves. They are host syntax for invoking a wrapper that loads the canonical contracts from `%USERPROFILE%\\.agents\\0xsdlc`. Native discovery happens only after the wrapper is copied into the host’s skill directory. This installer performs that registration for Codex, Claude Code, Cursor, and the portable `%USERPROFILE%\\.agents\\skills` location.

### Codex chat

After the rollout is visible to Codex, invoke the installed skills with `$`:

```text
$0xsdlc-autopilot Add CSV export to the reports page
$0xsdlc-agent Design the approved CSV export task
```

Use `$0xsdlc-autopilot` for the complete bounded route. Use `$0xsdlc-agent` when you explicitly want one phase such as `specify`, `audit`, `design`, `plan`, `implement`, `fix`, `test`, `review`, or `verify`.

### Claude Code

Claude Code can use the same contracts through the CLI adapter:

```powershell
$env:0XSDLC_CLAUDE_COMMAND = 'claude --print --prompt-file {prompt_file}'
python scripts\\0xSDLC.py autopilot "Add CSV export to the reports page" --model claude --execute --full
```

After installation, invoke `/0xsdlc-autopilot` or `/0xsdlc-agent` in Claude Code. Claude Code discovers the portable `SKILL.md` wrappers from `%USERPROFILE%\\.claude\\skills`; the wrappers then load the canonical contracts from `%USERPROFILE%\\.agents\\0xsdlc`.

### Cursor

Cursor can use the generated prompt interactively or through a local bridge/CLI:

```powershell
$env:0XSDLC_CURSOR_COMMAND = '<your Cursor bridge> {prompt_file}'
python scripts\\0xSDLC.py autopilot "Add CSV export to the reports page" --model cursor --execute --full
```

After installation, invoke `/0xsdlc-autopilot` or `/0xsdlc-agent` in Cursor. Cursor discovers user-level skills from `%USERPROFILE%\\.cursor\\skills` and the compatible `%USERPROFILE%\\.agents\\skills` location. Project-local installations can use `.cursor/skills/` when a workflow should travel with a repository.

### Other providers

Qwen, Llama, Kiwi, and future providers use the same adapter boundary:

```powershell
$env:0XSDLC_QWEN_COMMAND = '<provider command> {prompt_file}'
python scripts\\0xSDLC.py autopilot "Describe the change" --model qwen --execute --full
```

Use the provider’s actual command syntax and keep credentials outside the repository. Every provider still receives the same phase contracts, route state, artifact schema, and safety rules.

### Local-only preparation

To create a route and prompt packet without calling a model:

```powershell
python scripts\\0xSDLC.py autopilot "Describe the change you want"
```

See [AI readiness](docs/ai-readiness.md), [architecture](docs/architecture.md), [Git integration](docs/integrations/git.md), and [the agent library](docs/agent-library.md) for details.

## References and influences

The 0xSDLC contract model, spec-driven workflow, agent boundaries, artifact handoffs, and harness design were informed by these references:

- [Addy Osmani — Good spec](https://addyosmani.com/blog/good-spec/)
- [Thoughtworks — Spec-driven development: unpacking a new wave of engineering practices](https://www.thoughtworks.com/en-us/insights/blog/agile-engineering-practices/spec-driven-development-unpacking-2025-new-engineering-practices)
- [Addy Osmani — How to write a good spec for AI agents](https://addyo.substack.com/p/how-to-write-a-good-spec-for-ai-agents)
- [BrainGrid — Spec-driven development](https://www.braingrid.ai/spec-driven-development)
- [Anthropic — Building effective agents](https://www.anthropic.com/engineering/building-effective-agents#building-blocks-workflows-and-agents)
- [Anthropic — Harness design for long-running apps](https://www.anthropic.com/engineering/harness-design-long-running-apps)
- [Anthropic — Claude Code cheatsheet](https://support.claude.com/en/articles/14553413-claude-code-cheatsheet)
- [agents.md — Repository instruction convention](https://agents.md/)
- [Cursor — Custom commands](https://docs.cursor.com/en/agent/chat/commands)
- [Cursor — Rules](https://docs.cursor.com/context/rules)
- [OpenAI Developers — Model guidance and Codex skill invocation](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-5.5)
