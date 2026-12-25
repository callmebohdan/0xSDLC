"""Dependency-free checks for the published JSON Schema contracts."""

from __future__ import annotations

from typing import Any

from .config import ROUTE_SCHEMA_VERSION
from .environment_retry import BLOCKER_ID_PATTERN
from .repair import FINDING_ID_PATTERN, require_native_repair_scope
from .followup import active_followup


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

    for phase in ("test", "verify"):
        for attempt in route["phase_states"].get(phase, {}).get("attempt_history", []):
            if "check_summary" in attempt:
                summary = attempt["check_summary"]
                fields = ("recorded", "succeeded", "failed", "not_completed", "stale", "unknown")
                if not isinstance(summary, dict) or any(type(summary.get(key)) is not int or summary[key] < 0 for key in fields):
                    raise ValueError("invalid native check summary counts")
                if summary["recorded"] != sum(summary[key] for key in ("succeeded", "failed", "not_completed")) or summary["stale"] + summary["unknown"] > summary["recorded"]:
                    raise ValueError("inconsistent native check summary counts")
                fingerprint = summary.get("fingerprint")
                if not isinstance(fingerprint, dict) or not {"algorithm", "commit", "digest", "reason"}.issubset(fingerprint):
                    raise ValueError("native check summary requires close-time fingerprint")
                citations = ("cited", "reused", "citation_unknown")
                if any(key in summary for key in citations):
                    if any(type(summary.get(key)) is not int or summary[key] < 0 for key in citations) or max(summary["reused"], summary["citation_unknown"]) > summary["cited"]:
                        raise ValueError("invalid native check citation counts")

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

    if "parent_task_id" in route:
        parent = route["parent_task_id"]
        if not isinstance(parent, str) or not parent.strip() or parent == route["task_id"]:
            raise ValueError("invalid parent task identity")
    if "follow_ups" in route:
        require_native_repair_scope(route)
        history = route["follow_ups"]
        if not isinstance(history, list) or not history:
            raise ValueError("invalid follow-up history")
        for index, entry in enumerate(history):
            if not isinstance(entry, dict) or not {
                "kind", "reason", "findings", "decision_provenance", "opened_at", "closed", "previous_completion",
            }.issubset(entry):
                raise ValueError("invalid follow-up entry")
            if entry["kind"] not in {"repair", "verify"} or type(entry["closed"]) is not bool:
                raise ValueError("invalid follow-up kind or state")
            if not entry["closed"] and index != len(history) - 1:
                raise ValueError("only the last follow-up may be open")
            for field in ("reason", "opened_at"):
                if not isinstance(entry[field], str) or not entry[field].strip():
                    raise ValueError(f"invalid follow-up {field}")
            ids = entry["findings"]
            if not isinstance(ids, list) or not ids or any(
                not isinstance(item, str) or not FINDING_ID_PATTERN.fullmatch(item) for item in ids
            ) or len(ids) != len(set(ids)):
                raise ValueError("invalid follow-up finding IDs")
            decision = entry["decision_provenance"]
            if not isinstance(decision, dict) or decision.get("source") != "cli-declared" or not isinstance(decision.get("reference"), str) or not decision["reference"].strip() or decision.get("identity_verified") is not False or decision.get("reference_verified") is not False:
                raise ValueError("invalid follow-up decision reference")
            snapshot = entry["previous_completion"]
            if not isinstance(snapshot, dict) or not {"completed_at", "verification", "verification_attempt_id"}.issubset(snapshot):
                raise ValueError("invalid previous completion snapshot")
        followup = active_followup(route)
        if followup:
            if route["status"] == "completed" or route.get("completed_at") is not None:
                raise ValueError("open follow-up cannot be completed")
            if followup["kind"] == "verify" and (route["current_phase"] != "verify" or route.get("active_repair")):
                raise ValueError("verify-only follow-up cannot enter repair or another phase")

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
        from_verify = active["source_phase"] == "verify"
        followup = active_followup(route)
        if active["source_phase"] not in {"test", "review"} and not (
            from_verify and followup and followup["kind"] == "repair"
        ):
            raise ValueError("invalid native repair source")
        if (
            type(active["number"]) is not int or not 0 < active["number"] <= route.get("fix_attempts", 0)
            or type(active["previous_attempts"]) is not int or active["previous_attempts"] < 0
        ):
            raise ValueError("invalid native repair reservation")
        for field in ("source_artifact", "source_attempt_id", "resolution"):
            if from_verify and field != "resolution" and active[field] is None:
                continue
            if not isinstance(active[field], str) or not active[field].strip():
                raise ValueError(f"invalid native repair {field}")
        ids = active["findings"]
        if not isinstance(ids, list) or not ids or any(
            not isinstance(item, str) or not FINDING_ID_PATTERN.fullmatch(item) for item in ids
        ) or len(ids) != len(set(ids)):
            raise ValueError("invalid native repair finding IDs")
        if route.get("environment_retry") and route["environment_retry"]["phase"] != phase:
            raise ValueError("an environment gate cannot be bypassed through native repair")
