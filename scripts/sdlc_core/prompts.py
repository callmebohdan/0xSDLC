"""Minimal phase packet assembly."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .config import PHASE_AGENTS, PHASE_ARTIFACTS, PHASE_CONTRACTS, library_path
from .provenance import missing_contract, read_contract
from .storage import read_json


def sibling_artifact(artifact: str, label: str) -> str:
    path = Path(artifact)
    return f"{path.stem}-{label}{path.suffix}"


PRACTICE_PHASES = {
    "design": ("support/engineering-practices/architecture.md", "support/engineering-practices/design-patterns.md"),
    "implement": ("support/engineering-practices/maintainability.md",),
    "fix": ("support/engineering-practices/maintainability.md",),
}
LANGUAGE_PROFILES = {"C++": "support/engineering-practices/languages/cpp.md"}


def selected_practice_paths(task_dir: Path, phase: str, lane: str) -> list[str]:
    """Select only phase- and language-relevant supplements to cap prompt cost."""
    selected = list(PRACTICE_PHASES.get(phase, ()))
    if lane == "maintainability":
        selected = [
            "support/engineering-practices/maintainability.md",
            "support/engineering-practices/architecture.md",
            "support/engineering-practices/design-patterns.md",
        ]
    profile_path = task_dir / "project-profile.json"
    if profile_path.is_file() and (phase in {"design", "implement", "fix", "test", "review"} or lane == "maintainability"):
        languages = read_json(profile_path).get("languages", {})
        route = read_json(task_dir / "route.json") if (task_dir / "route.json").is_file() else {}
        dedicated_review = phase == "review" and route.get("routing", {}).get("maintainability_review")
        if not dedicated_review or lane == "maintainability":
            selected.extend(path for language, path in LANGUAGE_PROFILES.items() if language in languages)
    return list(dict.fromkeys(selected))


def practice_context(task_dir: Path, phase: str, lane: str, observations: list[dict[str, Any]] | None = None) -> str:
    paths = selected_practice_paths(task_dir, phase, lane)
    if not paths:
        return ""
    sections = []
    for relative in paths:
        path = library_path(relative)
        if path.is_file():
            sections.append(f"### {relative}\n\n{read_contract(relative, observations)}")
        else:
            missing_contract(relative, observations)
    if not sections:
        return ""
    return "\n## Applicable engineering practices\n\nProject instructions and checked-in tool configuration override these generic supplements.\n\n" + "\n\n".join(sections) + "\n"


def prompt_for(
    task_dir: Path,
    workspace: Path,
    phase: str,
    model: str,
    lane: str = "primary",
    output_artifact: str | None = None,
    evidence_inputs: list[str] | None = None,
    observations: list[dict[str, Any]] | None = None,
) -> str:
    contract_relative = "support/engineering-practices/maintainability-review.md" if lane == "maintainability" else PHASE_CONTRACTS.get(phase, "support/adapters/generic.md")
    contract = library_path(contract_relative)
    if not contract.is_file():
        missing_contract(contract_relative, observations)
        contract_relative = "support/adapters/generic.md"
    route = json.loads((task_dir / "route.json").read_text(encoding="utf-8"))
    for state in route["phase_states"].values():
        state.pop("attempt_history", None)
    for field in ("telemetry", "legacy_telemetry", "runtime_identity", "prepared_prompt_provenance"):
        route.pop(field, None)
    mode_guard = ""
    followups = route.pop("follow_ups", [])
    if followups and not followups[-1]["closed"]:
        entry = followups[-1]
        route["current_follow_up"] = {key: entry[key] for key in ("kind", "reason", "findings", "decision_provenance")}
        if entry["kind"] == "verify":
            mode_guard = "\n## Verify-only follow-up boundary\n\nRe-evaluate existing evidence or explicit user acceptance without editing product code or tests. Visual/reference work remains pending until an actual user response is recorded.\n"
    if route.get("mode") in {"diagnose", "assessment"}:
        mode_guard = (
            f"\n## Read-only route boundary ({route['mode']})\n\n"
            "Do not edit product source, tests, configuration, or project instructions. "
            "Do not add implementation or repair phases. Preserve findings as evidence and recommendations only. "
            "The orchestrator will not run implementation or automatic repair for this route.\n"
        )
    names = sorted(path.name for path in task_dir.iterdir() if path.is_file() and not path.name.startswith("adapter-"))
    project_instructions = workspace / "AGENTS.md"
    project_context = ""
    if project_instructions.is_file():
        project_context = (
            f"\n## Project instructions\n\n{project_instructions.read_text(encoding='utf-8', errors='replace')}\n\n"
            "Before acting on files below the repository root, locate and read the nearest nested `AGENTS.md` "
            "files that apply to those paths. For work spanning multiple subtrees, follow each subtree's instructions.\n"
        )
    else:
        project_context = (
            "\n## Project instructions\n\nNo root `AGENTS.md` exists. Check for applicable nested `AGENTS.md` files. "
            "Use `project-context.md` if supplied; do not invent repository commands or conventions.\n"
        )
    readiness_context = task_dir / "project-context.md"
    if readiness_context.is_file():
        project_context += f"\n## Project readiness evidence\n\n{readiness_context.read_text(encoding='utf-8', errors='replace')}\n"
    synthesis_inputs = ""
    if phase == "synthesis" and evidence_inputs:
        listed = ", ".join(f"`{name}`" for name in evidence_inputs)
        synthesis_inputs = f"\nReconcile only {listed} for source phase `{lane}`. Do not change source.\n"
    review_handoff = ""
    if phase == "review":
        latest_test_report = route["phase_states"].get("test", {}).get("last_artifact")
        test_evidence = (
            f"Read the latest test report `{latest_test_report}`. "
            if latest_test_report else "Read available test evidence; report when none exists. "
        )
        review_handoff = (
            "\n## Fresh review handoff\n\nStart this review in a fresh model context. "
            "Read `brief.md`, `spec.md`, and the current workspace diff before deciding. "
            + test_evidence +
            "Use relevant project instructions and source as needed. Do not import the implementer's conversation. "
            "Record the context source and any isolation limit in the review report. "
            "A native recorder cannot verify which conversation the host opened.\n"
        )
    return f"""# 0xSDLC phase packet

Task ID: `{task_dir.name}`
Model adapter: `{model}`
Phase: `{phase}`
Agent: `{PHASE_AGENTS.get(phase, 'orchestrator')}`
Lane: `{lane}`
Workspace: `{workspace}`

## Outcome and evidence rule

Perform only this phase. Write `{output_artifact or PHASE_ARTIFACTS.get(phase, f'{phase}.md')}` in `{task_dir}` with valid front matter. Report only evidence obtained. Stop for missing proof or approval. Do not fill gaps with plausible reasoning.
Use the route's `last_artifact` and `last_synthesis_artifact` paths for completed phases when older reports also exist.

## Route

```json
{json.dumps(route, indent=2)}
```
{mode_guard}

## Available task artifacts

{os.linesep.join(f'- `{name}`' for name in names)}
{synthesis_inputs}
{review_handoff}

## Phase contract

{read_contract(contract_relative, observations)}
{project_context}
{practice_context(task_dir, phase, lane, observations)}
## Global boundaries

{read_contract('support/conventions/boundaries.md', observations)}
"""
