"""Observed local runner/contract identity and explicit decision-source metadata."""

from __future__ import annotations

import hashlib
import platform
import sys
from pathlib import Path
from typing import Any

from .config import HARNESS_ROOT, library_path, system_library
from .storage import utc_now


def runtime_identity() -> dict[str, Any]:
    """Fingerprint observed runner source, not the external model, environment or loaded bytecode."""
    scripts = HARNESS_ROOT / "scripts"
    result = {
        "algorithm": "sha256-runner-source-v1", "sha256": None, "file_count": None,
        "observed_at": utc_now(), "reason": None,
        "python_implementation": platform.python_implementation(), "python_version": platform.python_version(),
        "entrypoint": Path(sys.argv[0]).name if Path(sys.argv[0]).name in {"0xSDLC.py", "0xSDLC-autopilot.py"} else None,
    }
    try:
        modules = sorted((scripts / "sdlc_core").glob("*.py"))
        if not modules or Path(__file__).resolve() not in [path.resolve() for path in modules]:
            raise ValueError("runner module inventory unavailable")
        names = [scripts / "0xSDLC.py", scripts / "0xSDLC-autopilot.py", *modules]
        digest = hashlib.sha256()
        for path in names:
            relative = path.relative_to(HARNESS_ROOT).as_posix().encode("utf-8")
            data = path.read_bytes()
            digest.update(len(relative).to_bytes(8, "big"))
            digest.update(relative)
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
        result.update(sha256=digest.hexdigest(), file_count=len(names))
    except (OSError, UnicodeError, ValueError):
        result["reason"] = "complete runner source fingerprint unavailable"
    return result


def _contract_source(relative: str, path: Path) -> str:
    return "installed" if path == system_library() / relative else "runner-fallback"


def read_contract(relative: str, observations: list[dict[str, Any]] | None = None) -> str:
    """Capture the normalized text actually read for the prompt, without storing it twice."""
    path = library_path(relative)
    text = path.read_text(encoding="utf-8")
    if observations is not None:
        observations.append({
            "path": relative, "source": _contract_source(relative, path),
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        })
    return text


def missing_contract(relative: str, observations: list[dict[str, Any]] | None) -> None:
    if observations is not None:
        path = library_path(relative)
        observations.append({"path": relative, "source": _contract_source(relative, path), "text_sha256": None})


def prompt_provenance(path: Path, task_dir: Path, contracts: list[dict[str, Any]]) -> dict[str, Any]:
    """Identify the exact materialized prompt bytes, plus its observed library inputs."""
    result = {"path": path.relative_to(task_dir).as_posix(), "sha256": None, "contracts": contracts, "reason": None}
    try:
        result["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        result["reason"] = "materialized prompt fingerprint unavailable"
    return result


def declared_decision(option: str, actor: str | None = None, reference: str | None = None) -> dict[str, Any]:
    """CLI arguments are assertions; the runner has no authenticated human approval channel."""
    if actor not in {None, "unknown", "human", "agent"}:
        raise ValueError("invalid declared decision actor")
    if reference is not None and not reference.strip():
        raise ValueError("decision reference must not be blank")
    return {
        "source": "cli-declared", "option": option, "claimed_actor": actor or "unknown",
        "identity_verified": False, "reference": reference.strip() if reference is not None else None,
        "reference_verified": False,
    }
