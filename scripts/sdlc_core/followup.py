"""Explicit continuation of a completed native change session."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .repair import FINDING_ID_PATTERN, require_native_repair_scope, reserve_repair
from .storage import utc_now


NEW_SCOPE_MESSAGE = 'new scope requires a new session: autopilot "<new request>" --parent-task <task-id>'


def active_followup(route: dict[str, Any]) -> dict[str, Any] | None:
    history = route.get("follow_ups", [])
    if isinstance(history, list) and history and isinstance(history[-1], dict) and history[-1].get("closed") is False:
        return history[-1]
    return None


def previous_completion(route: dict[str, Any], phases: list[str]) -> dict[str, Any]:
    states = route["phase_states"]
    verification = states["verify"]
    snapshot = {
        "completed_at": route.get("completed_at"),
        "verification": deepcopy(route.get("verification")),
        "verification_attempt_id": verification.get("attempt_id") or None,
    }
    # Legacy projections can be the only record of a completed phase's timestamps.
    # Normal attempt histories already preserve that information, so do not duplicate them.
    legacy = {}
    for name in phases:
        state = states[name]
        attempt_id = state.get("attempt_id")
        history = state.get("attempt_history", [])
        if not attempt_id or not any(attempt.get("attempt_id") == attempt_id for attempt in history):
            legacy[name] = deepcopy({key: value for key, value in state.items() if key != "attempt_history"})
    if legacy:
        snapshot["legacy_phase_results"] = legacy
    return snapshot


def start_followup(
    route: dict[str, Any], kind: str, findings: list[str], reason: str | None,
    decision: dict[str, Any],
) -> None:
    """Reserve a same-scope cycle or verification pass; caller saves atomically under task lock."""
    if kind == "new-scope":
        raise ValueError(NEW_SCOPE_MESSAGE)
    if kind not in {"repair", "verify"}:
        raise ValueError("invalid follow-up kind")
    require_native_repair_scope(route)
    states = route["phase_states"]
    if (
        route.get("status") != "completed" or route.get("current_phase") != "verify"
        or not route["phases"] or route["phases"][-1] != "verify"
        or any(states[phase]["status"] not in {"succeeded", "skipped"} for phase in route["phases"])
        or states["verify"]["status"] != "succeeded"
    ):
        raise ValueError("follow-up requires a completed full native change session")
    if route.get("active_repair") or route.get("environment_retry") or active_followup(route):
        raise ValueError("existing repair, environment gate or follow-up must be resolved first")
    text = (reason or "").strip()
    if not text or text.casefold() in {"none", "null", "unknown", "n/a"}:
        raise ValueError("--follow-up requires a stated --reason")
    if not findings or len(findings) != len(set(findings)) or any(not FINDING_ID_PATTERN.fullmatch(item) for item in findings):
        raise ValueError("--follow-up requires unique stable --finding IDs")
    if not decision.get("reference") or decision["reference"].casefold() in {"none", "null", "unknown", "n/a"}:
        raise ValueError("--follow-up requires a real --decision-reference (declaration, not authenticated)")
    affected = ["verify"] if kind == "verify" else [
        phase for phase in route["phases"] if phase in {"test", "review", "quality-control", "verify"}
    ]
    snapshot = previous_completion(route, affected)
    if kind == "repair":
        context = {
            "source_phase": "verify",
            "source_artifact": snapshot["verification"].get("artifact") if isinstance(snapshot["verification"], dict)
                               else states["verify"].get("last_artifact") or None,
            "source_attempt_id": snapshot["verification_attempt_id"],
            "resolution": text, "findings": findings, "decision_provenance": decision,
            "decision_source": "cli-declared", "identity_verified": False,
        }
        if not reserve_repair(route, "verify", findings, context=context):
            # No route save occurs for a rejected opening. The prior completed record remains intact.
            raise ValueError(route["blocked_reason"])
        states.setdefault("fix", {"status": "pending", "attempts": 0, "lanes": {"primary": {"status": "pending"}}})
    history = route.setdefault("follow_ups", [])
    history.append({
        "kind": kind, "reason": text, "findings": findings, "decision_provenance": decision,
        "opened_at": utc_now(), "closed": False, "previous_completion": snapshot,
    })
    route.pop("completed_at", None)
    route.pop("verification", None)
    route.pop("blocked_reason", None)
    route["completed_phases"] = [phase for phase in route.get("completed_phases", []) if phase not in affected]
    for name in affected:
        state = states[name]
        # These are the current phase projections only; prior attempt/history timestamps stay intact.
        state["status"] = "pending"
        state.pop("finished_at", None)
    route.update(status="prepared", current_phase="fix" if kind == "repair" else "verify")
    route.setdefault("events", []).append({
        "event": "follow-up-opened", "at": utc_now(), "follow_up": len(history),
        "kind": kind, "reason": text, "findings": findings,
    })


def close_followup(route: dict[str, Any]) -> None:
    entry = active_followup(route)
    if entry:
        if route["current_phase"] != "verify" or route.get("active_repair"):
            raise ValueError("follow-up completion requires new verification")
        entry["closed"] = True
        route.setdefault("events", []).append({
            "event": "follow-up-completed", "at": route["completed_at"], "follow_up": len(route["follow_ups"]),
        })
