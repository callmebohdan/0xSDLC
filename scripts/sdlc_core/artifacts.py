"""Artifact metadata parsing and backward-compatible validation."""

from __future__ import annotations

import re
from pathlib import Path

from .config import ARTIFACT_SCHEMA_VERSION, VALID_ARTIFACT_STATUS
from .environment_retry import validate_blockers


SUPPORTED_ARTIFACT_SCHEMAS = {"0.1", "0.2", "0.3", ARTIFACT_SCHEMA_VERSION}
CHECK_ID_PATTERN = re.compile(r"^[a-f0-9]{32}$")


def parse_front_matter(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("missing YAML front matter")
    try:
        end = next(index for index, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration as exc:
        raise ValueError("unterminated YAML front matter") from exc
    result: dict[str, str] = {}
    for line in lines[1:end]:
        match = re.match(r"^([A-Za-z_][\w-]*):\s*(.*?)\s*$", line)
        if match:
            result[match.group(1)] = match.group(2).strip().strip('"\'')
    return result


def list_value(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [item.strip().strip('"\'') for item in raw.strip("[]").split(",") if item.strip()]


def validate_artifact(path: Path, task_id: str, phase: str) -> dict[str, str]:
    metadata = parse_front_matter(path)
    schema = metadata.get("schema_version", "0.1")
    if schema not in SUPPORTED_ARTIFACT_SCHEMAS:
        raise ValueError(f"unsupported artifact schema {schema!r}; supported: {sorted(SUPPORTED_ARTIFACT_SCHEMAS)}")
    missing = [key for key in ("task_id", "phase", "status") if not metadata.get(key)]
    if missing:
        raise ValueError(f"missing required front-matter field(s): {', '.join(missing)}")
    if metadata["task_id"] != task_id:
        raise ValueError(f"task_id is {metadata['task_id']!r}, expected {task_id!r}")
    if metadata["phase"] != phase:
        raise ValueError(f"phase is {metadata['phase']!r}, expected {phase!r}")
    if metadata["status"] not in VALID_ARTIFACT_STATUS:
        raise ValueError(f"invalid artifact status {metadata['status']!r}")
    if metadata["status"] == "verified" and phase != "verify":
        raise ValueError("only verification artifacts may use status: verified")
    if phase == "verify" and metadata["status"] == "ready":
        raise ValueError("verification artifact requires status: verified, needs-review, or blocked")
    if phase == "review" and metadata.get("decision") not in {"approve", "fix", "needs-review"}:
        raise ValueError("review artifact requires decision: approve, fix, or needs-review")
    if phase == "test" and schema in {"0.2", "0.3", "0.4"}:
        outcome = metadata.get("test_outcome")
        if outcome not in {"pass", "fail", "needs-review"}:
            raise ValueError("test artifact requires test_outcome: pass, fail, or needs-review")
        if outcome == "fail" and not list_value(metadata.get("blocking_findings")):
            raise ValueError("failed test artifact requires stable blocking_findings IDs")
    if phase == "verify":
        validate_verification(metadata, required=schema in {"0.3", "0.4"})
        if schema == "0.4" and metadata["acceptance_status"] == "not-required" and not stated_reason(metadata.get("acceptance_reason")):
            raise ValueError("not-required verification requires acceptance_reason")
    if schema == "0.4" and phase in {"test", "verify"}:
        validate_evidence(metadata)
    validate_blockers(metadata)
    return metadata


def stated_reason(value: str | None) -> bool:
    return bool(value and value.strip().casefold() not in {"", "null", "none", "unknown", "[]", "n/a"})


def check_ids(metadata: dict[str, str]) -> list[str]:
    raw = metadata.get("check_ids", "[]")
    if not re.fullmatch(r"\[\s*(?:(?:[a-f0-9]{32}|\"[a-f0-9]{32}\"|'[a-f0-9]{32}')\s*(?:,\s*(?:[a-f0-9]{32}|\"[a-f0-9]{32}\"|'[a-f0-9]{32}')\s*)*)?\]", raw):
        raise ValueError("check_ids must be a bracketed list of 32-character check IDs")
    ids = list_value(raw)
    if len(ids) != len(set(ids)) or any(not CHECK_ID_PATTERN.fullmatch(item) for item in ids):
        raise ValueError("check_ids must contain unique check IDs")
    return ids


def passing_evidence(metadata: dict[str, str]) -> bool:
    return metadata.get("test_outcome") == "pass" or metadata.get("criteria_outcome") == "pass" or metadata.get("status") == "verified"


def validate_evidence(metadata: dict[str, str]) -> None:
    source = metadata.get("evidence_source")
    ids = check_ids(metadata)
    if source not in {"checks", "external", "manual", "absent"}:
        raise ValueError("evidence_source must be checks, external, manual, or absent")
    if source == "checks" and not ids:
        raise ValueError("evidence_source checks requires at least one check_id")
    if source != "checks" and not stated_reason(metadata.get("evidence_reason")):
        raise ValueError("external, manual, or absent evidence requires evidence_reason")
    if source == "absent" and (ids or passing_evidence(metadata)):
        raise ValueError("absent evidence cannot cite checks or support a pass")


def validate_verification(metadata: dict[str, str], *, required: bool) -> None:
    fields = {"criteria_outcome", "acceptance_status", "acceptance_evidence"}
    if not required and not fields.intersection(metadata):
        return
    criteria = metadata.get("criteria_outcome")
    acceptance = metadata.get("acceptance_status")
    if criteria not in {"pass", "fail", "blocked", "needs-review"}:
        raise ValueError("verification requires criteria_outcome: pass, fail, blocked, or needs-review")
    if acceptance not in {"not-required", "pending", "accepted", "rejected"}:
        raise ValueError("verification requires acceptance_status: not-required, pending, accepted, or rejected")
    evidence = metadata.get("acceptance_evidence", "").strip()
    if acceptance in {"accepted", "rejected"} and evidence.lower() in {"", "null", "none", "unknown", "[]"}:
        raise ValueError("accepted or rejected verification requires explicit human acceptance_evidence")
    if metadata["status"] == "verified" and (criteria != "pass" or acceptance not in {"not-required", "accepted"}):
        raise ValueError("status: verified requires passing criteria and satisfied acceptance")


def record_verification(route: dict, metadata: dict[str, str], artifact: str) -> None:
    """Keep verification and acceptance visible, including unknown legacy values."""
    route["verification"] = {
        "artifact": artifact,
        "status": metadata["status"],
        "criteria_outcome": metadata.get("criteria_outcome"),
        "acceptance_status": metadata.get("acceptance_status"),
        "acceptance_evidence": metadata.get("acceptance_evidence") or None,
    }
    if metadata.get("schema_version") == "0.4" and metadata.get("acceptance_reason"):
        route["verification"]["acceptance_reason"] = metadata["acceptance_reason"]
    if metadata.get("acceptance_status") in {"accepted", "rejected"}:
        route["verification"]["acceptance_provenance"] = {
            "source": "artifact-declared", "claimed_actor": "human",
            "identity_verified": False, "reference_verified": False,
        }
