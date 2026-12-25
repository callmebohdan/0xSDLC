"""Artifact metadata parsing and backward-compatible validation."""

from __future__ import annotations

import re
from pathlib import Path

from .config import ARTIFACT_SCHEMA_VERSION, VALID_ARTIFACT_STATUS
from .environment_retry import validate_blockers


SUPPORTED_ARTIFACT_SCHEMAS = {"0.1", "0.2", ARTIFACT_SCHEMA_VERSION}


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
    if phase == "test" and schema in {"0.2", "0.3"}:
        outcome = metadata.get("test_outcome")
        if outcome not in {"pass", "fail", "needs-review"}:
            raise ValueError("test artifact requires test_outcome: pass, fail, or needs-review")
        if outcome == "fail" and not list_value(metadata.get("blocking_findings")):
            raise ValueError("failed test artifact requires stable blocking_findings IDs")
    if phase == "verify":
        validate_verification(metadata, required=schema == "0.3")
    validate_blockers(metadata)
    return metadata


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
    if metadata.get("acceptance_status") in {"accepted", "rejected"}:
        route["verification"]["acceptance_provenance"] = {
            "source": "artifact-declared", "claimed_actor": "human",
            "identity_verified": False, "reference_verified": False,
        }
