"""Capture native check execution separately from model/phase telemetry."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from .artifacts import CHECK_ID_PATTERN, check_ids, passing_evidence
from .storage import read_json, utc_now, write_json


MAX_FINGERPRINT_BYTES = 256 * 1024 * 1024
MAX_FINGERPRINT_PATHS = 20_000


def _git(workspace: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=workspace, capture_output=True, check=False, timeout=10)


def worktree_fingerprint(workspace: Path, task_dir: Path) -> dict[str, Any]:
    """Hash observed tracked and nonignored untracked content; never claim a partial hash."""
    result: dict[str, Any] = {"algorithm": "git-worktree-sha256-v1", "commit": None, "digest": None, "reason": None}
    try:
        top = _git(workspace, "rev-parse", "--show-toplevel")
        if top.returncode:
            result["reason"] = "Git worktree unavailable"
            return result
        root = Path(os.fsdecode(top.stdout.rstrip(b"\r\n"))).resolve()
        head = _git(root, "rev-parse", "--verify", "HEAD")
        if head.returncode == 0:
            result["commit"] = head.stdout.decode("ascii").strip()
        files = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        if files.returncode:
            result["reason"] = "Git file inventory unavailable"
            return result
        names = sorted(set(files.stdout.split(b"\0")) - {b""})
        if len(names) > MAX_FINGERPRINT_PATHS:
            result["reason"] = "Git file inventory exceeds fingerprint path limit"
            return result
        digest = hashlib.sha256()
        total = 0

        def field(value: bytes) -> None:
            digest.update(len(value).to_bytes(8, "big"))
            digest.update(value)

        field((result["commit"] or "").encode("ascii"))
        for name in names:
            path = root / os.fsdecode(name)
            if path == task_dir or task_dir in path.parents:
                continue
            # A tracked link is represented by its target text, not external contents.
            # Reject paths through an outside directory, and unsupported submodules.
            if not path.parent.resolve().is_relative_to(root):
                result["reason"] = "Git file inventory contains a path outside the worktree"
                return result
            field(name)
            try:
                info = path.lstat()
            except FileNotFoundError:
                field(b"missing")
                continue
            if stat.S_ISLNK(info.st_mode):
                field(b"symlink")
                field(os.fsencode(os.readlink(path)))
            elif stat.S_ISREG(info.st_mode):
                field(b"file")
                field(str(info.st_mode & 0o111).encode("ascii"))
                total += info.st_size
                if total > MAX_FINGERPRINT_BYTES:
                    result["reason"] = "Git working-tree content exceeds fingerprint byte limit"
                    return result
                content = hashlib.sha256()
                with path.open("rb") as handle:
                    before = os.fstat(handle.fileno())
                    remaining = info.st_size
                    while remaining:
                        chunk = handle.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        content.update(chunk)
                        remaining -= len(chunk)
                    after = os.fstat(handle.fileno())
                    if remaining or handle.read(1) or any(
                        (a.st_size, a.st_mtime_ns, a.st_ino) != (info.st_size, info.st_mtime_ns, info.st_ino)
                        for a in (before, after)
                    ):
                        result["reason"] = "Working-tree file changed during fingerprinting"
                        return result
                field(content.digest())
            else:
                result["reason"] = "Unsupported Git worktree entry (for example, a submodule)"
                return result
        result["digest"] = digest.hexdigest()
    except (OSError, UnicodeError, ValueError, subprocess.TimeoutExpired):
        result["reason"] = "Cannot read complete Git working-tree fingerprint"
    return result


def recover_checks(task_dir: Path, attempt_id: str) -> None:
    """Mark an orphaned check unknown, without inventing an end time or exit status."""
    for path in (task_dir / "checks").glob("*.json"):
        check = read_json(path)
        if check.get("attempt_id") == attempt_id and check.get("outcome") == "running":
            check.update(outcome="interrupted", provenance="retrospective", recovered_at=utc_now())
            write_json(path, check)


def run_check(task_dir: Path, route: dict[str, Any], attempt_id: str, argv: list[str],
              *, cwd: Path | None = None, timeout: float | None = None, redact: list[int] | None = None) -> int:
    """Execute an explicit argv under the native task lock and journal the observed result."""
    phase = route["current_phase"]
    state = route["phase_states"][phase]
    if state["status"] != "running" or state.get("attempt_id") != attempt_id:
        raise ValueError(f"no open native phase for attempt {attempt_id}")
    if not argv or not argv[0]:
        raise ValueError("provide a check command after --")
    if timeout is not None and not 0 < timeout < float("inf"):
        raise ValueError("timeout must be positive and finite")
    redacted = sorted(set(redact or []))
    if any(index < 0 or index >= len(argv) for index in redacted):
        raise ValueError("redact-arg index is outside the command argv")
    recorded_argv = ["<redacted>" if index in redacted else arg for index, arg in enumerate(argv)]
    workspace = Path(route["workspace"]).resolve()
    cwd = (workspace / cwd).resolve() if cwd is not None else workspace
    if not cwd.is_dir() or not cwd.is_relative_to(workspace):
        raise ValueError("check working directory must be within the route workspace")
    recover_checks(task_dir, attempt_id)
    check_id = uuid.uuid4().hex
    directory = task_dir / "checks"
    directory.mkdir(exist_ok=True)
    journal = directory / f"{check_id}.json"
    event = {
        "schema_version": "0.1", "task_id": task_dir.name, "check_id": check_id, "attempt_id": attempt_id, "phase": phase,
        "source": "native-check", "provenance": "captured",
        "argv": recorded_argv, "redacted_argv_indexes": redacted, "cwd": str(cwd), "timeout_seconds": timeout,
        "fingerprint_start": worktree_fingerprint(workspace, task_dir),
        "fingerprint_end": None,
        "started_at": utc_now(), "finished_at": None, "duration_ms": None, "exit_code": None,
        "outcome": "running", "error": None,
    }
    write_json(journal, event)
    start = time.monotonic()
    try:
        # Inherit the terminal streams: commands may emit private data. Store only
        # execution metadata, never raw stdout/stderr or the environment.
        completed = subprocess.run(argv, cwd=cwd, check=False, timeout=timeout)
        code = completed.returncode
        event.update(exit_code=code, outcome="succeeded" if code == 0 else "failed")
        cli_code = code if code >= 0 else 128 - code
    except subprocess.TimeoutExpired:
        event.update(outcome="timed-out", error="command timed out")
        cli_code = 124
    except (OSError, ValueError) as exc:
        event.update(outcome="not-started", error=f"{type(exc).__name__} (errno={getattr(exc, 'errno', None)})")
        cli_code = 127
    except KeyboardInterrupt:
        event.update(outcome="interrupted", error="check interrupted", recovered_at=utc_now())
        cli_code = 130
    if event["outcome"] not in {"interrupted", "not-started"}:
        event.update(finished_at=utc_now(), duration_ms=int((time.monotonic() - start) * 1000))
        event["fingerprint_end"] = worktree_fingerprint(workspace, task_dir)
    elif event["outcome"] == "not-started":
        event["finished_at"] = utc_now()
    write_json(journal, event)
    print(f"0xSDLC check: {event['outcome']} ({journal})", file=sys.stderr)
    if event["error"]:
        print(event["error"], file=sys.stderr)
    return cli_code


def check_freshness(check: dict[str, Any], current: dict[str, Any]) -> str:
    end = check.get("fingerprint_end")
    if not isinstance(end, dict) or not end.get("digest") or not current.get("digest"):
        return "unknown"
    if not end.get("algorithm") or end["algorithm"] != current.get("algorithm"):
        return "unknown"
    return "fresh" if end["digest"] == current["digest"] else "stale"


def check_result(check: dict[str, Any]) -> str:
    outcome = check.get("outcome")
    code = check.get("exit_code")
    completed = bool(check.get("finished_at"))
    if completed and outcome == "succeeded" and type(code) is int and code == 0:
        return "succeeded"
    if completed and outcome == "failed" and type(code) is int and code != 0:
        return "failed"
    return "not_completed"


def summarize_checks(task_dir: Path, route: dict[str, Any], phase: str, attempt_id: str,
                     metadata: dict[str, str]) -> dict[str, Any]:
    """Snapshot this attempt's checks and validate any explicitly relied-on journals."""
    current = worktree_fingerprint(Path(route["workspace"]).resolve(), task_dir)
    attempts = {
        (name, item["attempt_id"])
        for name, state in route["phase_states"].items()
        for item in state.get("attempt_history", [])
        if item.get("source") == "native"
    }
    records: dict[str, dict[str, Any]] = {}
    summary: dict[str, Any] = {key: 0 for key in ("recorded", "succeeded", "failed", "not_completed", "stale", "unknown")}
    summary["fingerprint"] = current
    for path in (task_dir / "checks").glob("*.json"):
        check = read_json(path)
        own = check.get("attempt_id") == attempt_id
        identity = (check.get("phase"), check.get("attempt_id"))
        valid = (
            CHECK_ID_PATTERN.fullmatch(path.stem) and check.get("check_id") == path.stem
            and check.get("task_id") == route["task_id"]
            and check.get("source") == "native-check" and identity in attempts
        )
        if own and (not valid or identity[0] != phase):
            raise ValueError(f"invalid check journal for this attempt: {path.name}")
        if not valid:
            continue
        records[path.stem] = check
        if own:
            summary["recorded"] += 1
            summary[check_result(check)] += 1
            freshness = check_freshness(check, current)
            if freshness != "fresh":
                summary[freshness] += 1

    if metadata.get("schema_version") == "0.4":
        ids = check_ids(metadata)
        summary.update(cited=len(ids), reused=0, citation_unknown=0)
        allowed_phases = {"test", "verify"} if phase == "verify" else {"test"}
        for check_id in ids:
            check = records.get(check_id)
            if check is None or check["phase"] not in allowed_phases:
                raise ValueError(f"check_id {check_id} is not a known native {phase} evidence journal for this task")
            freshness = check_freshness(check, current)
            if check["attempt_id"] != attempt_id:
                summary["reused"] += 1
            if freshness == "unknown":
                summary["citation_unknown"] += 1
            if passing_evidence(metadata):
                if check_result(check) != "succeeded" or freshness == "stale":
                    raise ValueError(f"passing evidence cites failed, unfinished, or stale check {check_id}; rerun and cite a successful current check")
                if freshness == "unknown" and metadata["evidence_source"] not in {"external", "manual"}:
                    raise ValueError(f"check {check_id} has unknown fingerprint freshness; provide independent external/manual evidence or rerun with a comparable fingerprint")
    return summary


def check_status(route: dict[str, Any], phase: str) -> str | None:
    """Describe the current projection, never retroactively recompute old evidence."""
    state = route.get("phase_states", {}).get(phase)
    if not state or state.get("status") == "skipped":
        return None
    if state.get("status") in {"pending", "running"}:
        return f"{phase}: checks not closed"
    history = state.get("attempt_history", [])
    latest = history[-1] if history else {}
    if latest.get("outcome") == "interrupted":
        return f"{phase}: checks not closed (interrupted)"
    summary = latest.get("check_summary")
    if not isinstance(summary, dict):
        return f"{phase}: check summary unknown (no close-time summary)"
    count = summary["recorded"]
    text = (
        "no recorded checks" if not count else
        f"{count} recorded checks, {summary['succeeded']} succeeded, {summary['failed']} failed, "
        f"{summary['not_completed']} not completed, {summary['stale']} stale, {summary['unknown']} freshness unknown"
    )
    if "cited" in summary:
        text += f"; {summary['cited']} cited ({summary['reused']} reused, {summary['citation_unknown']} freshness unknown)"
    return f"{phase}: {text}"
