"""Command-line interface for 0xSDLC."""

from __future__ import annotations

import argparse
import os
import datetime as dt
import hashlib
import json
import re
import sys
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from .config import (
    ALLOWED_TRANSITIONS,
    BASE_PHASES,
    PHASE_ARTIFACTS,
    ROUTE_SCHEMA_VERSION,
    library_path,
    session_roots,
    sessions_root,
)
from .checks import check_status, run_check
from .environment_retry import resolve_environment_retry
from .followup import active_followup, start_followup, NEW_SCOPE_MESSAGE
from .native import close_phase, interrupt_phase, open_phase
from .repair import start_native_repair
from .project import agents_draft, current_git_branch, project_profile, readiness_report
from .prompts import prompt_for
from .provenance import declared_decision, prompt_provenance, runtime_identity
from .providers import select_model, validate_profiles
from .routing import migrate_route, route_payload
from .routing_decisions import resolve_routing
from .runner import run_full_cycle, run_phase, save_route, transition
from .schemas import validate_route
from .storage import TaskLock, check_session_writable, read_json, recover_interrupted, utc_now, write_json, write_text
from .telemetry import summarize, sync_metrics


# Keep one safe path component. The bounded slug fits common 255-byte
# filesystem component limits even if every character uses four UTF-8 bytes.
SLUG_LIMIT = 42
REQUEST_TOKEN = re.compile(r"""(?:"[^"]*"|'[^']*'|\S+)""")
URL_TOKEN = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*://|www\.)", re.IGNORECASE)
FLAG_TOKEN = re.compile(r"^--?[a-zA-Z][a-zA-Z0-9_-]*(?:=.*)?$")
FILE_TOKEN = re.compile(r"^(?:[^\s]*\.[a-zA-Z][a-zA-Z0-9]{0,9}|\.[a-zA-Z][a-zA-Z0-9_-]*)$")


def _request_words(value: str) -> str:
    """Remove recognizable URL, command flag and file/path tokens, not prose."""
    words = []
    for token in REQUEST_TOKEN.findall(value):
        stripped = token.strip("\"'()[]{}<>,;:!?.")
        # Leading dots and slashes are meaningful for paths; inspect the raw
        # token as well as a punctuation-trimmed version.
        raw = token.strip("\"'()[]{}<>,;:!?")
        if URL_TOKEN.match(stripped) or FLAG_TOKEN.fullmatch(stripped):
            continue
        if "/" in raw or "\\" in raw or FILE_TOKEN.fullmatch(raw.rstrip(".")):
            continue
        words.append(token)
    return " ".join(words)


def _normalize_slug(value: str) -> str:
    value = unicodedata.normalize("NFC", unicodedata.normalize("NFC", value).casefold())
    chars: list[str] = []
    for char in value:
        kind = unicodedata.category(char)[0]
        if kind in {"L", "N"} or (kind == "M" and chars and chars[-1] != "-"):
            chars.append(char)
        elif chars and chars[-1] != "-":
            chars.append("-")
    slug = "".join(chars).strip("-")
    if len(slug) > SLUG_LIMIT:
        prefix = slug[:SLUG_LIMIT]
        # If the next character is a separator, the prefix already ends at a
        # full word. Otherwise prefer the last complete word, if one exists.
        if slug[SLUG_LIMIT] != "-" and "-" in prefix:
            prefix = prefix.rsplit("-", 1)[0]
        slug = prefix.rstrip("-")
    return slug


def slugify(value: str) -> str:
    return _normalize_slug(_request_words(value)) or "task"


def now_id(request: str, title: str | None = None) -> str:
    slug = _normalize_slug(title) if title is not None else ""
    return f"{dt.datetime.now().strftime('%Y-%m-%d')}_{slug or slugify(request)}_{uuid.uuid4().hex[:8]}"


def render_template(path: Path, values: dict[str, str]) -> str:
    content = path.read_text(encoding="utf-8")
    pattern = re.compile(r"\{\{(" + "|".join(map(re.escape, values)) + r")\}\}")
    return pattern.sub(lambda match: values[match.group(1)], content)


def create_task(args: argparse.Namespace) -> tuple[Path, Path, dict[str, Any], str]:
    workspace = args.workspace.expanduser().resolve()
    if not workspace.is_dir():
        raise ValueError(f"workspace is not a directory: {workspace}")
    decision_path = args.routing_decision
    decision = read_json(decision_path) if decision_path is not None else None
    if decision_path is not None and decision is None:
        raise ValueError("routing decision must be a JSON object")
    routing = resolve_routing(args.request, kind=args.kind, mode=args.mode, design=args.design, decision=decision)
    if decision_path is not None and routing["classification"] == "high-risk" and args.phase in {"implement", "fix"}:
        raise ValueError("sensitive changes require a full route with an approval gate before implementation")
    parent_id = None
    if args.parent_task:
        if Path(args.parent_task).name != args.parent_task:
            raise ValueError("--parent-task requires an existing task ID")
        parent_path = resolve_task(args.parent_task, args.sessions_root, workspace)
        parent_route = read_json(parent_path / "route.json")
        if not isinstance(parent_route, dict) or parent_route.get("task_id") != args.parent_task:
            raise ValueError("--parent-task could not resolve a matching task ID")
        parent_id = args.parent_task
    tasks = sessions_root(args.sessions_root, workspace)
    check_session_writable(tasks)
    task_id = now_id(args.request, args.title)
    task_dir = tasks / task_id
    task_dir.mkdir()
    if args.native:
        model = "native" if args.model == "auto" else args.model
    else:
        model = select_model(args.model)
    kind, mode, include_design = routing["classification"], routing["mode"], routing["design"]
    route = route_payload(
        task_id,
        args.request,
        kind,
        model,
        include_design,
        args.approval or kind == "high-risk",
        str(workspace),
        args.maintainability_review,
        mode,
        args.quality_control,
    )
    route["git_branch"] = current_git_branch(workspace)
    route["runtime_identity"] = runtime_identity()
    if parent_id:
        route["parent_task_id"] = parent_id
    route["routing_decision"] = routing
    route["events"][0]["reason"] = routing["reason"]
    if args.native:
        route["execution"] = "native"
    if args.parallel_checks:
        route["routing"]["parallel_checks"] = True
    if args.phase:
        route.update(phases=[args.phase], current_phase=args.phase, standalone_phase=True, human_gates=[])
        route["phase_states"] = {args.phase: {"status": "pending", "attempts": 0, "lanes": {"primary": {"status": "pending"}}}}
        route["routing"].update(design=args.phase == "design", approval=False, quality_control=args.phase == "quality-control")
    if args.maintainability_review:
        route["events"].append({
            "event": "review-lane-selected",
            "at": utc_now(),
            "reason": "CLI requested focused maintainability review",
        })
    write_text(task_dir / "brief.md", render_template(library_path("templates/brief.md"), {"task_id": task_id, "request": args.request, "mode": mode}), preserve=True)
    profile = project_profile(workspace)
    write_json(task_dir / "project-profile.json", profile)
    if profile["agents"]["status"] != "ready":
        existing = (workspace / "AGENTS.md").read_text(encoding="utf-8", errors="replace") if (workspace / "AGENTS.md").is_file() else None
        context = agents_draft(profile) if existing is None else readiness_report(profile)
        write_text(task_dir / "project-context.md", context)
        route["events"].append({
            "event": f"project-instructions-{profile['agents']['status']}",
            "at": utc_now(),
            "reason": "; ".join(profile["agents"]["findings"]),
        })
    save_route(task_dir / "route.json", route)
    initial_prompt = task_dir / f"prompt-{route['current_phase']}.md"
    observations: list[dict[str, Any]] = []
    write_text(initial_prompt, prompt_for(task_dir, workspace, route["current_phase"], model, observations=observations))
    route["prepared_prompt_provenance"] = prompt_provenance(initial_prompt, task_dir, observations)
    save_route(task_dir / "route.json", route)
    return task_dir, workspace, route, model


def cmd_autopilot(args: argparse.Namespace) -> int:
    if (args.native and (args.execute or args.parallel_checks or args.maintainability_review)) or (args.phase and not args.native):
        print("Native routes use recorder commands. --phase requires --native, and native routes do not use adapter execution or parallel lanes.", file=sys.stderr)
        return 2
    if args.phase and args.approval:
        print("Use a full native route to add an approval gate.", file=sys.stderr)
        return 2
    if args.full and not args.execute:
        print("--full requires --execute.", file=sys.stderr)
        return 2
    if args.parallel_checks and not args.full:
        print("--parallel-checks requires --full.", file=sys.stderr)
        return 2
    if args.maintainability_review and not args.full:
        print("--maintainability-review requires --full.", file=sys.stderr)
        return 2
    try:
        task_dir, workspace, route, model = create_task(args)
    except (OSError, ValueError) as exc:
        print(f"Cannot prepare task: {exc}", file=sys.stderr)
        return 2
    model_label = "Model" if args.native else "Model adapter"
    print(f"Task: {task_dir.name}\nWorkspace: {workspace}\nClassification: {route['classification']}\nMode: {route['mode']}\n{model_label}: {model}\nRoute: {' -> '.join(route['phases'])}\nArtifacts: {task_dir}")
    if not args.execute:
        print(f"Prepared prompt: {task_dir / ('prompt-' + route['current_phase'] + '.md')}")
        return 0
    try:
        check_session_writable(task_dir)
        with TaskLock(task_dir):
            if args.full:
                return run_full_cycle(task_dir, workspace, route, model, args.parallel_checks, args.maintainability_review)
            result = run_phase(task_dir, workspace, route, route["current_phase"], model)
            return 0 if result in {0, 4} else result
    except (OSError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 5


def resolve_task(value: str, override: Path | None = None, workspace: Path | None = None) -> Path:
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        return candidate.resolve()
    roots = session_roots(override, workspace)
    if candidate.name != value:
        raise ValueError(f"task {value!r} not found; use --sessions-root or pass the session directory")
    for root in roots:
        task_dir = root / value
        if (task_dir / "route.json").is_file():
            return task_dir
    searched = ", ".join(str(root) for root in roots)
    raise ValueError(f"task {value!r} not found in {searched}; use --sessions-root or pass the session directory")


def load_runnable_route(task_dir: Path) -> tuple[dict[str, Any], list[str]]:
    raw = read_json(task_dir / "route.json")
    if is_retrospective(raw):
        raise ValueError("retrospective evidence is not a runnable route")
    route, migrations = migrate_route(raw)
    validate_route(route)
    return route, migrations


def is_retrospective(route: dict[str, Any]) -> bool:
    return route.get("provenance") == "retrospective" or route.get("execution") == "retrospective" or route.get("resumable") is False


def cmd_resume(args: argparse.Namespace) -> int:
    try:
        if args.follow_up == "new-scope":
            raise ValueError(NEW_SCOPE_MESSAGE.replace("<task-id>", Path(args.task).name))
        if args.follow_up and (args.approve is not None or args.resolve_review is not None or args.repair or args.retry_environment is not None or args.execute or args.full or args.parallel_checks or args.maintainability_review or args.model or args.workspace):
            raise ValueError("--follow-up cannot be combined with other resume actions or execution overrides")
        if not args.follow_up and (args.finding or args.reason is not None):
            raise ValueError("--finding and --reason require --follow-up")
        if (args.decision_actor is not None or args.decision_reference is not None) and not (args.approve or args.resolve_review or args.follow_up):
            raise ValueError("decision metadata requires --approve, --resolve-review or --follow-up")
        review_provenance = declared_decision("--resolve-review", args.decision_actor, args.decision_reference) if args.resolve_review else None
        approval_provenance = declared_decision("--approve", args.decision_actor, args.decision_reference) if args.approve else None
        task_dir = resolve_task(args.task, args.sessions_root, args.workspace or Path.cwd())
        check_session_writable(task_dir)
        with TaskLock(task_dir, stale_seconds=args.stale_lock_seconds):
            route, migrations = load_runnable_route(task_dir)
            if args.follow_up:
                decision = declared_decision("--follow-up", args.decision_actor, args.decision_reference)
                start_followup(route, args.follow_up, args.finding, args.reason, decision)
                save_route(task_dir / "route.json", route)
                print(f"Follow-up {len(route['follow_ups'])} ({args.follow_up}) opened: {task_dir}")
                return 0
            native = route.get("execution") == "native"
            if native and (args.execute or args.parallel_checks or args.maintainability_review or route["status"] == "running"):
                raise ValueError("use native open, close, or interrupt for native phases")
            recovered = recover_interrupted(route) if not native else False
            telemetry_changed = sync_metrics(task_dir, route, recover=True)
            if migrations or recovered or telemetry_changed:
                save_route(task_dir / "route.json", route)
            environment_changed = resolve_environment_retry(route, args.retry_environment)
            if args.repair:
                if not args.resolve_review:
                    raise ValueError("--repair requires --resolve-review with the explicit repair scope and decision reference")
                if not start_native_repair(task_dir, route, args.resolve_review, decision_provenance=review_provenance):
                    save_route(task_dir / "route.json", route)
                    print(route["blocked_reason"], file=sys.stderr)
                    return 2
                save_route(task_dir / "route.json", route)
            elif route.get("status") == "needs-review":
                if not args.resolve_review:
                    print("Task is waiting for a human review resolution. Resume with --resolve-review and record the decision.", file=sys.stderr)
                    return 2
                phase = route.get("current_phase")
                if phase not in route.get("phase_states", {}):
                    raise ValueError("needs-review route has no current phase to reopen")
                state = route["phase_states"][phase]
                if state.get("status") in {"succeeded", "needs-review"}:
                    previous_state = state["status"]
                    if previous_state == "succeeded" and "pending" not in ALLOWED_TRANSITIONS.get("succeeded", set()):
                        raise ValueError("phase cannot be reopened under the current transition policy")
                    prior = state.get("last_artifact")
                    if prior and (task_dir / prior).is_file():
                        source = task_dir / prior
                        archive = task_dir / f"{source.stem}-before-human-resolution{source.suffix}"
                        suffix = 2
                        while archive.exists():
                            archive = task_dir / f"{source.stem}-before-human-resolution-{suffix}{source.suffix}"
                            suffix += 1
                        write_text(archive, source.read_text(encoding="utf-8"))
                    if previous_state == "succeeded":
                        state["status"] = "pending"
                        state.pop("finished_at", None)
                        route["completed_phases"] = [done for done in route.get("completed_phases", []) if done != phase]
                        route.setdefault("events", []).append({
                            "event": "phase-reopened", "phase": phase, "from": "succeeded", "to": "pending",
                            "at": utc_now(), "reason": "CLI-declared review resolution",
                        })
                route["status"] = "prepared"
                route.setdefault("events", []).append({
                    "event": "review-resolution-recorded", "legacy_event": "human-review-resolved", "phase": phase, "at": utc_now(),
                    "reason": args.resolve_review, "decision_provenance": review_provenance,
                })
                save_route(task_dir / "route.json", route)
            elif args.resolve_review:
                print("--resolve-review applies only to a route waiting for human review.", file=sys.stderr)
                return 2
            elif environment_changed:
                save_route(task_dir / "route.json", route)
            workspace = (args.workspace or Path(route.get("workspace") or ".")).expanduser().resolve()
            if not workspace.is_dir():
                raise ValueError(f"workspace is not available: {workspace}")
            model = args.model or route["model"]
            if args.parallel_checks and not route["routing"].get("parallel_checks"):
                route["routing"]["parallel_checks"] = True
                route["events"].append({"event": "parallel-lanes-added", "at": utc_now(), "reason": "CLI requested parallel checks on resume"})
                save_route(task_dir / "route.json", route)
            if args.maintainability_review and not route.setdefault("routing", {}).get("maintainability_review"):
                route["routing"]["maintainability_review"] = True
                route.setdefault("events", []).append({
                    "event": "review-lane-added", "at": utc_now(),
                    "reason": "CLI requested maintainability review on resume",
                })
                save_route(task_dir / "route.json", route)
            approval = route["phase_states"].get("approval")
            if approval and approval["status"] == "needs-approval":
                if not args.approve:
                    print("Task is waiting for approval. Use --approve with approved scope and constraints.", file=sys.stderr)
                    return 2
                write_text(task_dir / "approval.md", f"---\nschema_version: \"0.2\"\ntask_id: \"{task_dir.name}\"\nphase: \"approval\"\nstatus: \"ready\"\n---\n\n# Declared approval\n\n- Decision: {args.approve}\n- Recorded at: {utc_now()}\n- Source: CLI-declared; claimed actor: {approval_provenance['claimed_actor']}\n- Reference (unverified): {approval_provenance['reference'] or 'not supplied'}\n- The runner does not authenticate the decision author or reference.\n")
                transition(task_dir / "route.json", route, "approval", "succeeded", artifact="approval.md", decision=args.approve, decision_provenance=approval_provenance)
            if not args.execute:
                print(f"Task is ready to resume: {task_dir}")
                return 0
            if not args.full:
                print("Resume requires --full to preserve route ordering.", file=sys.stderr)
                return 2
            return run_full_cycle(
                task_dir,
                workspace,
                route,
                model,
                bool(route["routing"].get("parallel_checks")),
                bool(route.get("routing", {}).get("maintainability_review")),
            )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"Cannot resume task: {exc}", file=sys.stderr)
        return 2


def cmd_bootstrap(args: argparse.Namespace) -> int:
    if args.title is not None and (args.check or args.adopt):
        print("--title applies only when creating a bootstrap session.", file=sys.stderr)
        return 2
    try:
        if (args.decision_actor is not None or args.decision_reference is not None) and not (args.approve and (args.adopt or args.write)):
            raise ValueError("decision metadata requires --approve with --adopt or --write")
        approval_provenance = declared_decision("--approve", args.decision_actor, args.decision_reference) if args.approve else None
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.check and (args.adopt or args.write):
        print("Use --check by itself; it does not prepare or adopt a draft.", file=sys.stderr)
        return 2
    if args.adopt:
        if args.write:
            print("Use either --adopt or --write, not both.", file=sys.stderr)
            return 2
        if not args.approve:
            print("--adopt requires --approve with the human review decision.", file=sys.stderr)
            return 2
        try:
            task_dir = resolve_task(args.adopt, args.sessions_root, args.workspace)
            with TaskLock(task_dir):
                route, _ = load_runnable_route(task_dir)
                workspace = Path(route["workspace"]).expanduser().resolve()
                draft = task_dir / "agents-draft.md"
                target = workspace / "AGENTS.md"
                if not draft.is_file():
                    raise ValueError("reviewed agents-draft.md is missing")
                profile = read_json(task_dir / "project-profile.json")
                original_sha = profile.get("agents", {}).get("sha256")
                if original_sha is None:
                    if target.exists():
                        raise ValueError(f"{target} was created after the draft; prepare a fresh readiness report")
                else:
                    if not target.is_file():
                        raise ValueError(f"{target} was removed after the draft; prepare a fresh readiness report")
                    current_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                    if current_sha != original_sha:
                        raise ValueError(f"{target} changed after the draft was prepared; prepare a fresh readiness report")
                write_text(target, draft.read_text(encoding="utf-8"))
                for phase in ("approval", "implement", "verify"):
                    route["phase_states"][phase]["status"] = "succeeded"
                route.update({"status": "completed", "current_phase": "verify", "completed_at": utc_now()})
                route["phase_states"]["approval"].update(decision=args.approve, decision_provenance=approval_provenance)
                route["events"].append({"event": "bootstrap-adopted", "at": utc_now(), "reason": args.approve, "artifact": str(target), "decision_provenance": approval_provenance, "runtime_identity": runtime_identity()})
                save_route(task_dir / "route.json", route)
                print(f"Adopted reviewed project instructions: {target}")
                return 0
        except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
            print(f"Cannot adopt bootstrap draft: {exc}", file=sys.stderr)
            return 2
    workspace = args.workspace.expanduser().resolve()
    if not workspace.is_dir():
        print(f"Workspace is not a directory: {workspace}", file=sys.stderr)
        return 2
    target = workspace / "AGENTS.md"
    profile = project_profile(workspace)
    if args.check:
        print(readiness_report(profile))
        return 0
    if args.write and not args.approve:
        print("--write requires --approve with the human review decision.", file=sys.stderr)
        return 2
    if args.write and target.exists():
        print(f"Refusing to replace existing {target} with --write; review the draft and adopt it instead.", file=sys.stderr)
        return 2
    default_title = f"init-{workspace.name}"
    task_id = now_id(default_title, args.title if args.title and _normalize_slug(args.title) else default_title)
    root = sessions_root(args.sessions_root, workspace)
    try:
        check_session_writable(root)
        task_dir = root / task_id
        task_dir.mkdir()
    except OSError as exc:
        print(f"Cannot prepare bootstrap task: {exc}", file=sys.stderr)
        return 2
    existing_agents = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
    draft = agents_draft(profile, existing_agents)
    write_json(task_dir / "project-profile.json", profile)
    write_text(task_dir / "readiness.md", readiness_report(profile))
    ready = profile["agents"]["status"] == "ready"
    if not ready:
        write_text(task_dir / "agents-draft.md", draft)
    write_json(task_dir / "route.json", {
        "schema_version": ROUTE_SCHEMA_VERSION, "task_id": task_id, "request": "Initialize project readiness",
        "mode": "change",
        "workspace": str(workspace), "git_branch": current_git_branch(workspace), "runtime_identity": runtime_identity(),
        "classification": "standard", "model": "deterministic",
        "status": "completed" if args.write or ready else "needs-approval", "current_phase": "verify" if args.write or ready else "approval",
        "phases": ["audit", "approval", "implement", "verify"],
        "phase_states": {
            "audit": {"status": "succeeded", "attempts": 1, "lanes": {"primary": {"status": "succeeded"}}},
            "approval": {"status": "needs-approval" if not args.write and not ready else "succeeded", "attempts": 0, "lanes": {"primary": {"status": "pending"}}, **({"decision": args.approve, "decision_provenance": approval_provenance} if args.write else {})},
            "implement": {"status": "pending" if not args.write and not ready else "succeeded", "attempts": 0, "lanes": {"primary": {"status": "pending"}}},
            "verify": {"status": "pending" if not args.write and not ready else "succeeded", "attempts": 0, "lanes": {"primary": {"status": "pending"}}},
        },
        "routing": {"design": False, "approval": True, "maintainability_review": False, "quality_control": False}, "limits": {}, "human_gates": ["approval"],
        "events": [{"event": "project-readiness-assessed", "at": utc_now(), "reason": profile["agents"]["status"]}] + ([{"event": "bootstrap-write-approved", "at": utc_now(), "reason": args.approve, "decision_provenance": approval_provenance}] if args.write else []),
        "telemetry": summarize([]), "created_at": utc_now(),
    })
    if args.write:
        write_text(target, draft)
        print(f"Created reviewed project instructions: {target}")
    else:
        print(f"Readiness: {profile['agents']['status']}\nReport: {task_dir / 'readiness.md'}")
        if ready:
            print("Project instructions look ready; no AGENTS.md draft was needed.")
        else:
            print(f"Draft prepared for human review: {task_dir / 'agents-draft.md'}")
            print(
                "To adopt this exact draft: "
                f'python scripts\\0xSDLC.py init --adopt "{task_dir}" '
                '--approve "reviewed project instructions"'
            )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    roots = session_roots(args.sessions_root, Path.cwd())
    found = False
    for tasks in roots:
        if not tasks.exists():
            continue
        found = True
        for route_path in sorted(tasks.glob("*/route.json"), reverse=True):
            try:
                route = read_json(route_path)
                status = "retrospective" if is_retrospective(route) else route.get("status", "invalid")
                verification = route.get("verification", {})
                summary = ""
                followup = active_followup(route)
                if route.get("parent_task_id"):
                    summary += f" | parent={route['parent_task_id']}"
                if followup:
                    summary += f" | follow-up={len(route['follow_ups'])}:{followup['kind']} (open)"
                if verification and not followup:
                    summary += f" | criteria={verification.get('criteria_outcome') or 'unknown'} | acceptance={verification.get('acceptance_status') or 'unknown'}"
                active = route.get("active_repair")
                if active and route.get("execution") == "native":
                    summary += f" | repair={active['number']}:{active['phase']}"
                gate = route.get("environment_retry")
                if gate:
                    retry = "required"
                    if route.get("status") == "running":
                        retry = "running"
                    elif gate.get("retry_evidence") and not gate.get("retry_attempt_id"):
                        retry = "recorded"
                    summary += f" | environment-retry={retry} ({', '.join(gate['blockers'])})"
                if route.get("execution") == "native":
                    for phase in ("test", "verify"):
                        evidence = check_status(route, phase)
                        if evidence:
                            summary += f" | {evidence}"
                print(f"{route.get('task_id', route_path.parent.name)} | {status} | {route.get('classification', '-')} | {route.get('current_phase', '-')} | {route_path.parent}{summary}")
            except (OSError, json.JSONDecodeError):
                print(f"{route_path.parent.name} | invalid route.json | {route_path.parent}")
    if not found:
        print("No 0xSDLC tasks yet.")
    return 0


def cmd_native(args: argparse.Namespace) -> int:
    try:
        task_dir = resolve_task(args.task, args.sessions_root, Path.cwd())
        check_session_writable(task_dir)
        with TaskLock(task_dir):
            route, _ = load_runnable_route(task_dir)
            if route.get("execution") != "native":
                raise ValueError("prepare a native route with autopilot --native")
            if args.action == "open":
                attempt, artifact, prompt = open_phase(task_dir, route, args.phase)
                print(json.dumps({"attempt_id": attempt, "artifact": str(task_dir / artifact), "prompt": str(task_dir / prompt)}))
            elif args.action == "check":
                argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
                return run_check(task_dir, route, args.attempt, argv, cwd=args.cwd, timeout=args.timeout, redact=args.redact_arg)
            elif args.action == "close":
                close_phase(task_dir, route, args.attempt, args.outcome)
                print(route["status"])
            else:
                interrupt_phase(task_dir, route, args.attempt)
                print(route["status"])
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Cannot record native phase: {exc}", file=sys.stderr)
        return 2
    return 0


def cmd_providers(_: argparse.Namespace) -> int:
    errors = validate_profiles()
    if errors:
        print("Provider profile validation failed:\n" + "\n".join(f"- {error}" for error in errors), file=sys.stderr)
        return 1
    print("Provider profiles passed structural conformance: generic, codex, claude, cursor.")
    print("Live CLI authentication, permissions, and interactive discovery still require host-level checks.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="0xSDLC", description="Lightweight spec-driven agent harness")
    sub = parser.add_subparsers(dest="command", required=True)
    autopilot = sub.add_parser("autopilot", help="prepare or execute a routed SDLC task")
    autopilot.add_argument("request")
    autopilot.add_argument("--title", help="short readable session title; request is preserved unchanged")
    autopilot.add_argument("--workspace", type=Path, default=Path.cwd())
    autopilot.add_argument("--model", default="auto")
    autopilot.add_argument("--kind", choices=sorted(BASE_PHASES))
    autopilot.add_argument("--routing-decision", type=Path, help="JSON decision with classification, mode, design, reason and planned risk_signals")
    design = autopilot.add_mutually_exclusive_group()
    design.add_argument("--with-design", dest="design", action="store_true")
    design.add_argument("--without-design", dest="design", action="store_false")
    autopilot.set_defaults(design=None)
    autopilot.add_argument("--approval", action="store_true")
    autopilot.add_argument("--mode", choices=["auto", "change", "diagnose", "assessment"], default="auto", help="select change, read-only diagnosis, or read-only assessment routing")
    autopilot.add_argument("--execute", action="store_true")
    autopilot.add_argument("--full", action="store_true")
    autopilot.add_argument("--native", action="store_true", help="prepare a route for native-chat phase recording")
    autopilot.add_argument("--phase", choices=sorted(PHASE_ARTIFACTS), help="prepare only the requested native phase")
    autopilot.add_argument("--parallel-checks", action="store_true")
    autopilot.add_argument(
        "--maintainability-review",
        action="store_true",
        help="add one focused review lane plus synthesis; costs two model calls",
    )
    autopilot.add_argument(
        "--quality-control",
        action="store_true",
        help="add the optional evidence-integrity gate after review; costs one model call",
    )
    autopilot.add_argument("--parent-task", help="link an existing parent task ID without inheriting scope or approval")
    autopilot.set_defaults(func=cmd_autopilot)

    resume = sub.add_parser("resume", help="recover and continue an existing task")
    resume.add_argument("task")
    resume.add_argument("--workspace", type=Path)
    resume.add_argument("--model")
    resume.add_argument("--approve")
    resume.add_argument("--resolve-review", help="record a declared review resolution and rerun the stopped phase")
    resume.add_argument("--repair", action="store_true", help="start a bounded in-session native repair with --resolve-review")
    resume.add_argument("--follow-up", choices=["repair", "verify", "new-scope"], help="explicitly reopen a completed native session in its existing scope")
    resume.add_argument("--finding", action="append", default=[], help="stable follow-up finding ID (repeatable)")
    resume.add_argument("--reason", help="reason for reopening a completed session")
    resume.add_argument("--retry-environment", help="record new evidence of a changed environment condition for one retry")
    resume.add_argument("--execute", action="store_true")
    resume.add_argument("--full", action="store_true")
    resume.add_argument("--parallel-checks", action="store_true")
    resume.add_argument("--maintainability-review", action="store_true")
    resume.add_argument("--stale-lock-seconds", type=int, default=1800, help="minimum age to recover a legacy lock whose local owner has exited")
    resume.add_argument("--decision-actor", choices=["human", "agent", "unknown"], help="declared decision actor, not authenticated")
    resume.add_argument("--decision-reference", help="optional external decision reference, not verified by runner")
    resume.set_defaults(func=cmd_resume)

    bootstrap = sub.add_parser("bootstrap", aliases=["init"], help="assess project readiness and prepare a reviewable AGENTS.md draft")
    bootstrap.add_argument("--title", help="short readable title for a new bootstrap session")
    bootstrap.add_argument("--workspace", type=Path, default=Path.cwd())
    bootstrap.add_argument("--adopt", metavar="TASK_ID", help="adopt the exact reviewed draft from an existing bootstrap task")
    bootstrap.add_argument("--check", action="store_true", help="print readiness without creating a session or draft")
    bootstrap.add_argument("--write", action="store_true", help="create a missing AGENTS.md directly; requires --approve")
    bootstrap.add_argument("--approve", help="human review decision required with --write or --adopt")
    bootstrap.add_argument("--decision-actor", choices=["human", "agent", "unknown"], help="declared decision actor, not authenticated")
    bootstrap.add_argument("--decision-reference", help="optional external decision reference, not verified by runner")
    bootstrap.set_defaults(func=cmd_bootstrap)

    status = sub.add_parser("status", help="list generated task routes")
    status.set_defaults(func=cmd_status)
    native = sub.add_parser("native", help="record native-chat phases without a model adapter")
    actions = native.add_subparsers(dest="action", required=True)
    open_native = actions.add_parser("open")
    open_native.add_argument("task")
    open_native.add_argument("phase", choices=sorted(PHASE_ARTIFACTS))
    close_native = actions.add_parser("close")
    close_native.add_argument("task")
    close_native.add_argument("attempt")
    close_native.add_argument("--outcome", choices=["succeeded", "failed", "blocked", "needs-review"], required=True)
    check_native = actions.add_parser("check", help="run a local command and capture evidence for an open native phase")
    check_native.add_argument("--cwd", type=Path, help="check directory within the route workspace (default: workspace)")
    check_native.add_argument("--timeout", type=float, help="check timeout in seconds")
    check_native.add_argument("--redact-arg", type=int, action="append", help="zero-based argv index to redact from evidence (repeatable)")
    check_native.add_argument("task")
    check_native.add_argument("attempt")
    check_native.add_argument("argv", nargs=argparse.REMAINDER, help="command and arguments after --")
    interrupt_native = actions.add_parser("interrupt")
    interrupt_native.add_argument("task")
    interrupt_native.add_argument("attempt")
    for command in (autopilot, resume, bootstrap, status, open_native, close_native, interrupt_native, check_native):
        command.add_argument("--sessions-root", type=Path, help="session directory (overrides 0XSDLC_SESSIONS_ROOT)")
    for command in (open_native, close_native, interrupt_native, check_native):
        command.set_defaults(func=cmd_native)
    providers = sub.add_parser("providers", help="validate provider capability profiles")
    providers.set_defaults(func=cmd_providers)
    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows redirected streams otherwise default to a legacy code page;
    # emit UTF-8 for pipes/files unless the caller explicitly chooses one.
    if sys.platform == "win32" and not os.environ.get("PYTHONIOENCODING"):
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure") and not stream.isatty():
                stream.reconfigure(encoding="utf-8")
    parsed = build_parser().parse_args(argv)
    return parsed.func(parsed)
