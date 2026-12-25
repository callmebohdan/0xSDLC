"""Dependency-free checks for the published JSON Schema contracts."""

from __future__ import annotations

from typing import Any

from .config import ROUTE_SCHEMA_VERSION
from .environment_retry import BLOCKER_ID_PATTERN
from .repair import FINDING_ID_PATTERN, require_native_repair_scope


ROUTE_REQUIRED = {
    "schema_version", "task_id", "request", "workspace", "classification", "model",
    "mode", "status", "current_phase", "phases", "routing", "phase_states", "events", "created_at",
}


def validate_route(route: dict[str, Any]) -> None:
    missing = ROUTE_REQUIRED - route.keys()
    if missing:
        raise ValueError(f"route missing required field(s): {', '.join(sorted(missing))}")
    if route["schema_version"] != ROUTE_SCHEMA_VERSION:
        raise ValueError(f"route must be migrated to schema {ROUTE_SCHEMA_VERSION}")
    if route["classification"] not in {"small", "standard", "high-risk"}:
        raise ValueError("invalid route classification")
    if route["mode"] not in {"change", "diagnose", "assessment"}:
        raise ValueError("invalid route mode")
    if route["mode"] in {"diagnose", "assessment"} and {"implement", "fix", "approval"}.intersection(route["phases"]):
        raise ValueError("read-only routes cannot contain implement, fix, or approval phases")
    if not isinstance(route["phases"], list) or not route["phases"]:
        raise ValueError("route phases must be a non-empty list")
    if route["current_phase"] not in route["phase_states"]:
        raise ValueError("current phase is absent from phase_states")
    routing = route["routing"]
    for field in ("design", "approval", "maintainability_review", "quality_control"):
        if not isinstance(routing.get(field), bool):
            raise ValueError(f"route routing.{field} must be boolean")
    for phase in route["phases"]:
        if phase not in route["phase_states"]:
            raise ValueError(f"phase has no state: {phase}")

    if "environment_retry" in route:
        gate = route["environment_retry"]
        if not isinstance(gate, dict) or not {
            "phase", "attempt_id", "artifact", "blockers", "retry_evidence", "retry_attempt_id",
        }.issubset(gate):
            raise ValueError("invalid environment retry gate")
        if gate["phase"] not in {"test", "verify"} or gate["phase"] != route["current_phase"]:
            raise ValueError("environment retry gate must belong to the current test or verification phase")
        ids = gate["blockers"]
        if not isinstance(ids, list) or not ids or any(
            not isinstance(item, str) or not BLOCKER_ID_PATTERN.fullmatch(item) for item in ids
        ) or len(ids) != len(set(ids)):
            raise ValueError("invalid environment blocker IDs in retry gate")
        for field in ("attempt_id", "artifact"):
            if not isinstance(gate[field], str) or not gate[field].strip():
                raise ValueError(f"invalid environment retry {field}")
        for field in ("retry_evidence", "retry_attempt_id"):
            if gate[field] is not None and (not isinstance(gate[field], str) or not gate[field].strip()):
                raise ValueError(f"invalid environment retry {field}")
        if gate["retry_attempt_id"] and not gate["retry_evidence"]:
            raise ValueError("environment retry attempt requires recorded changed-condition evidence")

    if route.get("execution") == "native" and "active_repair" in route:
        active = route["active_repair"]
        require_native_repair_scope(route)
        if not isinstance(active, dict) or not {
            "number", "phase", "previous_attempts", "source_phase", "source_artifact",
            "source_attempt_id", "resolution", "findings",
        }.issubset(active):
            raise ValueError("invalid native active repair")
        phase = active["phase"]
        if phase not in {"fix", "test", "review"} or phase not in route["phase_states"]:
            raise ValueError("invalid native repair phase")
        if active["source_phase"] not in {"test", "review"}:
            raise ValueError("invalid native repair source")
        if (
            type(active["number"]) is not int or not 0 < active["number"] <= route.get("fix_attempts", 0)
            or type(active["previous_attempts"]) is not int or active["previous_attempts"] < 0
        ):
            raise ValueError("invalid native repair reservation")
        for field in ("source_artifact", "source_attempt_id", "resolution"):
            if not isinstance(active[field], str) or not active[field].strip():
                raise ValueError(f"invalid native repair {field}")
        ids = active["findings"]
        if not isinstance(ids, list) or not ids or any(
            not isinstance(item, str) or not FINDING_ID_PATTERN.fullmatch(item) for item in ids
        ) or len(ids) != len(set(ids)):
            raise ValueError("invalid native repair finding IDs")
        if route.get("environment_retry") and route["environment_retry"]["phase"] != phase:
            raise ValueError("an environment gate cannot be bypassed through native repair")
