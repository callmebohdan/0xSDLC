"""Retry gates for checks explicitly blocked by unavailable environment evidence."""

from __future__ import annotations

import re
from typing import Any

from .storage import utc_now


BLOCKER_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")


def blocker_ids(metadata: dict[str, str]) -> list[str]:
    raw = metadata.get("environment_blockers")
    if raw is None:
        return []
    if not raw.startswith("[") or not raw.endswith("]"):
        raise ValueError("environment_blockers must be a bracketed list of stable IDs")
    inner = raw[1:-1].strip()
    if not inner:
        return []
    ids = [item.strip().strip('"\'') for item in inner.split(",")]
    if len(set(ids)) != len(ids) or any(not BLOCKER_ID_PATTERN.fullmatch(item) for item in ids):
        raise ValueError("environment_blockers must contain unique stable IDs")
    return ids


def validate_blockers(metadata: dict[str, str]) -> None:
    if not blocker_ids(metadata):
        return
    if metadata["phase"] not in {"test", "verify"} or metadata["status"] not in {"blocked", "needs-review"}:
        raise ValueError("environment_blockers require blocked or needs-review test/verification evidence")
    if metadata["phase"] == "test" and metadata.get("test_outcome") not in {None, "needs-review"}:
        raise ValueError("a test with environment_blockers cannot report pass or product failure")
    if metadata["phase"] == "verify" and metadata.get("criteria_outcome") == "pass":
        raise ValueError("verification with environment_blockers cannot report passing criteria")


def record_environment_blockers(route: dict[str, Any], metadata: dict[str, str], artifact: str) -> None:
    ids = blocker_ids(metadata)
    phase = metadata["phase"]
    attempt_id = route["phase_states"][phase]["attempt_id"]
    previous = route.get("environment_retry")
    if previous and previous["phase"] == phase and previous.get("retry_attempt_id") == attempt_id:
        if "environment_blockers" not in metadata:
            raise ValueError("an environment retry report must explicitly list environment_blockers, including [] when resolved")
        if not ids:
            route.setdefault("events", []).append({
                "event": "environment-retry-reported-clear", "at": utc_now(), **previous,
                "reason": "the new phase report declares no remaining environment blockers",
            })
            del route["environment_retry"]
            return
    if not ids:
        return
    gate = {
        "phase": phase,
        "attempt_id": attempt_id,
        "artifact": artifact,
        "blockers": ids,
        "retry_evidence": None, "retry_attempt_id": None,
    }
    route["environment_retry"] = gate
    route.setdefault("events", []).append({
        "event": "environment-blocked", "at": utc_now(), **gate,
        "reason": "required test or verification evidence is unavailable",
    })


def _normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


def resolve_environment_retry(route: dict[str, Any], evidence: str | None) -> bool:
    """Record evidence of a changed condition for one subsequent attempt, not a pass."""
    gate = route.get("environment_retry")
    if not gate:
        if evidence is not None:
            raise ValueError("--retry-environment applies only to a recorded environment blocker")
        return False
    pending = gate.get("retry_evidence") and not gate.get("retry_attempt_id")
    if evidence is None:
        if pending:
            return False
        raise ValueError(
            "required environment evidence is blocked; resolve the recorded condition and use "
            'resume --retry-environment "<changed condition and evidence reference>"'
        )
    if pending:
        raise ValueError("the current environment retry already has evidence recorded; use that attempt first")
    normalized = _normalized(evidence)
    if normalized in {"", "none", "null", "unknown", "n/a", "retry", "try again"}:
        raise ValueError("--retry-environment requires a changed condition and evidence reference")
    for event in route.get("events", []):
        if (
            event.get("event") == "environment-retry-recorded"
            and set(gate["blockers"]).intersection(event.get("blockers", []))
            and _normalized(event.get("reason", "")) == normalized
        ):
            raise ValueError("that evidence was already used for this blocker; record fresh changed-condition evidence")
    gate["retry_evidence"] = evidence.strip()
    gate["retry_attempt_id"] = None
    route.setdefault("events", []).append({
        "event": "environment-retry-recorded", "at": utc_now(), **gate, "reason": evidence.strip(), "evidence_source": "cli-declared",
    })
    return True


def consume_environment_retry(route: dict[str, Any], phase: str, attempt_id: str) -> None:
    gate = route.get("environment_retry")
    if not gate:
        return
    if gate["phase"] != phase or not gate.get("retry_evidence") or gate.get("retry_attempt_id"):
        raise ValueError(
            "environment retry is blocked; record changed-condition evidence with resume --retry-environment first"
        )
    gate["retry_attempt_id"] = attempt_id
    route.setdefault("events", []).append({
        "event": "environment-retry-started", "at": utc_now(), **gate,
        "reason": "begin one attempt after recorded changed-condition evidence",
    })
