"""Shared bounded repair reservations and native in-session continuation."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .artifacts import list_value, validate_artifact
from .config import MAX_FIX_ATTEMPTS_PER_FINDING, MAX_TOTAL_FIX_ATTEMPTS
from .storage import utc_now


FINDING_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")


def reserve_repair(
    route: dict[str, Any], source_phase: str, findings: list[str], *, context: dict[str, Any] | None = None,
) -> bool:
    """Reserve one fix/test/review cycle; retrying an interrupted phase does not reserve a new cycle."""
    findings = list(dict.fromkeys(findings))
    if not findings or route.get("active_repair"):
        raise ValueError("a repair reservation requires findings and no active repair")
    history = route.setdefault("finding_attempts", {})
    total = route.get("fix_attempts", 0)
    exhausted = [finding for finding in findings if history.get(finding, 0) >= MAX_FIX_ATTEMPTS_PER_FINDING]
    if exhausted or total >= MAX_TOTAL_FIX_ATTEMPTS:
        route.update(status="needs-review", blocked_reason=f"fix limit reached for: {', '.join(exhausted) or 'cycle'}")
        route.setdefault("events", []).append({
            "event": "fix-limit-reached", "findings": exhausted, "at": utc_now(),
            "reason": "bounded repair budget exhausted",
        })
        return False
    number = total + 1
    route["fix_attempts"] = number
    for finding in findings:
        history[finding] = history.get(finding, 0) + 1
    details = context or {}
    route.setdefault("fix_history", []).append({
        "attempt": number, "findings": findings, "at": utc_now(), **details,
    })
    route.setdefault("events", []).append({
        "event": "repair-loop-started", "source_phase": source_phase, "attempt": number,
        "findings": findings, "at": utc_now(), "reason": f"{source_phase} reported stable blocking findings", **details,
    })
    route["active_repair"] = {
        "number": number, "phase": "fix", "previous_attempts": route["phase_states"].get("fix", {}).get("attempts", 0),
        **details,
    }
    route.pop("blocked_reason", None)
    return True


def require_native_repair_scope(route: dict[str, Any]) -> None:
    if (
        route.get("execution") != "native" or route.get("standalone_phase") or route.get("mode") != "change"
        or not {"implement", "test", "review"}.issubset(route["phases"])
    ):
        raise ValueError("in-session repair requires a full native change route; read-only and standalone routes cannot add repair")
    states = route["phase_states"]
    if states["implement"]["status"] != "succeeded":
        raise ValueError("repair requires the original implementation phase to have completed")
    if route["routing"].get("approval") or route.get("classification") == "high-risk" or "approval" in route["phases"] or "approval" in route.get("human_gates", []):
        if states.get("approval", {}).get("status") != "succeeded":
            raise ValueError("repair cannot bypass the original approval gate")


def actionable_failure(metadata: dict[str, str]) -> bool:
    return (
        metadata.get("phase") == "test" and metadata.get("test_outcome") == "fail"
        or metadata.get("phase") == "review" and metadata.get("decision") == "fix"
    )


def start_native_repair(task_dir: Path, route: dict[str, Any], resolution: str, *, decision_provenance: dict[str, Any] | None = None) -> bool:
    """Start an explicitly scoped repair after a recorded product finding, not an environment gap."""
    require_native_repair_scope(route)
    if route.get("environment_retry"):
        raise ValueError("resolve the environment blocker and retry its phase before starting repair")
    if route.get("active_repair") or route.get("status") != "needs-review":
        raise ValueError("repair applies only to a native route paused for a new test or review finding")
    scope = resolution.strip()
    if " ".join(scope.split()).casefold() in {"", "null", "none", "unknown", "yes", "continue", "retry", "fix"}:
        raise ValueError("--repair requires an explicit review resolution identifying the approved repair scope")
    phase = route["current_phase"]
    if phase not in {"test", "review"}:
        raise ValueError("repair requires a test failure or review fix decision")
    state = route["phase_states"][phase]
    artifact = state.get("last_artifact")
    if not artifact or not state.get("attempt_id"):
        raise ValueError("repair requires a recorded prior test or review artifact")
    source = (task_dir / artifact).resolve()
    if not source.is_relative_to(task_dir.resolve()):
        raise ValueError("repair source artifact must belong to the current task")
    metadata = validate_artifact(source, task_dir.name, phase)
    if metadata["status"] == "blocked" or not actionable_failure(metadata):
        raise ValueError("repair requires a reproduced product test failure or review fix decision")
    findings = list_value(metadata.get("blocking_findings"))
    if not findings or len(set(findings)) != len(findings) or any(not FINDING_ID_PATTERN.fullmatch(item) for item in findings):
        raise ValueError("repair requires unique stable blocking_findings IDs")
    context = {
        "source_artifact": artifact, "source_attempt_id": state["attempt_id"], "source_phase": phase,
        "resolution": scope, "decision_source": "cli-declared", "identity_verified": False, "findings": findings,
    }
    if decision_provenance is not None:
        context["decision_provenance"] = decision_provenance
    if not reserve_repair(route, phase, findings, context=context):
        return False
    states = route["phase_states"]
    states.setdefault("fix", {"status": "pending", "attempts": 0, "lanes": {"primary": {"status": "pending"}}})
    # A code repair invalidates the previous test/review completion; their original attempt
    # records and artifacts remain visible until new evidence replaces the latest result.
    route["completed_phases"] = [done for done in route.get("completed_phases", []) if done not in {"test", "review"}]
    for name in ("test", "review"):
        prior = states[name]
        if prior["status"] == "succeeded":
            prior["status"] = "pending"
            prior.pop("finished_at", None)
            route.setdefault("events", []).append({
                "event": "phase-reopened", "phase": name, "from": "succeeded", "to": "pending",
                "at": utc_now(), "reason": "repair requires fresh test/review evidence",
            })
    route["status"] = "prepared"
    return True


def advance_native_repair(route: dict[str, Any], phase: str, metadata: dict[str, str], outcome: str) -> None:
    active = route["active_repair"]
    if phase != active["phase"]:
        raise ValueError("active repair cannot advance out of phase order")
    if outcome == "succeeded":
        next_phase = {"fix": "test", "test": "review"}.get(phase)
        if next_phase:
            active.update(phase=next_phase, previous_attempts=route["phase_states"][next_phase]["attempts"])
            return
        # Successful review ends the cycle, not the task. The original route
        # still needs its remaining quality-control/verification phases.
        route.setdefault("events", []).append({
            "event": "repair-loop-reviewed", "attempt": active["number"], "findings": active["findings"],
            "at": utc_now(), "reason": "repair retest and review completed; verification remains required",
        })
        del route["active_repair"]
    elif outcome == "needs-review" and actionable_failure(metadata) and not route.get("environment_retry"):
        route.setdefault("events", []).append({
            "event": "repair-loop-stopped", "attempt": active["number"], "phase": phase,
            "findings": list_value(metadata.get("blocking_findings")), "at": utc_now(),
            "reason": "new repair requires an explicit review resolution and unused repair budget",
        })
        del route["active_repair"]
    # Blocked or interrupted retries retain the current phase and reservation.
