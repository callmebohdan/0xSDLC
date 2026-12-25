"""Native-chat phase boundaries without launching a model adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .artifacts import record_verification, validate_artifact
from .checks import recover_checks, summarize_checks
from .config import PHASE_ARTIFACTS
from .environment_retry import record_environment_blockers
from .followup import active_followup, close_followup
from .prompts import prompt_for, sibling_artifact
from .repair import actionable_failure, advance_native_repair, require_native_repair_scope
from .provenance import prompt_provenance
from .routing import apply_route_directives, migrated_from_legacy_route
from .runner import finish_attempt, reserve_artifact, save_route, start_attempt, transition
from .storage import recover_interrupted, utc_now, write_text


def open_phase(task_dir: Path, route: dict[str, Any], phase: str) -> tuple[str, str, str]:
    if route["status"] in {"running", "needs-review", "needs-approval", "completed"}:
        raise ValueError(f"native route cannot open a phase while {route['status']}")
    states = route["phase_states"]
    active = route.get("active_repair")
    if active:
        require_native_repair_scope(route)
        expected = active["phase"]
    else:
        expected = next((name for name in route["phases"] if states[name]["status"] not in {"succeeded", "skipped"}), None)
    followup = active_followup(route)
    if followup and followup["kind"] == "verify" and phase != "verify":
        raise ValueError("verify-only follow-up cannot open a code-changing or other phase")
    if phase != expected or phase == "approval":
        raise ValueError(f"cannot open {phase}; next routed phase is {expected}")
    workspace = Path(route["workspace"])
    attempt = start_attempt(task_dir, workspace, route, phase)
    state = states[phase]
    preferred = PHASE_ARTIFACTS[phase]
    if followup:
        preferred = sibling_artifact(preferred, f"attempt-{attempt['attempt_id']}")
    artifact = reserve_artifact(task_dir, state, preferred)
    prompt = f"attempts/{attempt['attempt_id']}/prompt-{phase}.md"
    attempt["prompt"] = prompt
    state["lanes"]["primary"] = {"status": "running", "artifact": artifact}
    save_route(task_dir / "route.json", route)
    observations: list[dict[str, Any]] = []
    write_text(task_dir / prompt, prompt_for(task_dir, workspace, phase, route["model"], output_artifact=artifact, observations=observations))
    attempt["prompt_provenance"] = prompt_provenance(task_dir / prompt, task_dir, observations)
    save_route(task_dir / "route.json", route)
    return attempt["attempt_id"], artifact, prompt


def close_phase(task_dir: Path, route: dict[str, Any], attempt_id: str, outcome: str) -> None:
    phase = route["current_phase"]
    state = route["phase_states"][phase]
    if state["status"] != "running" or state.get("attempt_id") != attempt_id:
        raise ValueError(f"no open native phase for attempt {attempt_id}")
    recover_checks(task_dir, attempt_id)
    artifact = state["attempt_history"][-1]["artifacts"][0]
    metadata = validate_artifact(task_dir / artifact, task_dir.name, phase)
    if phase in {"test", "verify"}:
        if metadata.get("schema_version") != "0.4" and not migrated_from_legacy_route(route):
            raise ValueError(f"native {phase} reports for sessions created with route schema 0.6 require artifact schema 0.4; update the open report and close it again")
        state["attempt_history"][-1]["check_summary"] = summarize_checks(task_dir, route, phase, attempt_id, metadata)
    record_environment_blockers(route, metadata, artifact)
    if phase == "verify":
        if active_followup(route) and metadata["status"] == "verified" and (
            metadata.get("criteria_outcome") != "pass" or metadata.get("acceptance_status") not in {"not-required", "accepted"}
        ):
            raise ValueError("new follow-up verification must record passing criteria and satisfied acceptance")
        record_verification(route, metadata, artifact)
    if metadata["status"] in {"blocked", "needs-review"}:
        outcome = metadata["status"]
    if outcome == "succeeded" and (
        (phase == "test" and metadata.get("test_outcome") != "pass")
        or (phase == "review" and metadata.get("decision") != "approve")
    ):
        outcome = "needs-review"
    if not route.get("standalone_phase") and outcome == "failed" and actionable_failure(metadata):
        outcome = "needs-review"
    state["lanes"]["primary"]["status"] = outcome
    state["last_artifact"] = artifact
    if outcome == "succeeded":
        if not route.get("standalone_phase"):
            apply_route_directives(route, metadata, phase)
        if phase in route["phases"] and phase not in route.setdefault("completed_phases", []):
            route["completed_phases"].append(phase)
    route_path = task_dir / "route.json"
    finish_attempt(task_dir, Path(route["workspace"]), route, phase, outcome, persist=False, artifacts=[artifact])
    if route.get("active_repair"):
        advance_native_repair(route, phase, metadata, outcome)
    elif outcome == "succeeded":
        index = route["phases"].index(phase) + 1
        if index == len(route["phases"]):
            route.update(status="completed", completed_at=utc_now())
            close_followup(route)
        elif route["phases"][index] == "approval":
            transition(route_path, route, "approval", "needs-approval", persist=False)
    save_route(route_path, route)


def interrupt_phase(task_dir: Path, route: dict[str, Any], attempt_id: str) -> None:
    state = route["phase_states"][route["current_phase"]]
    if state["status"] != "running" or state.get("attempt_id") != attempt_id:
        raise ValueError(f"no open native phase for attempt {attempt_id}")
    recover_checks(task_dir, attempt_id)
    recover_interrupted(route)
    save_route(task_dir / "route.json", route)
