"""Publish 0xSDLC contracts and portable provider skills in one rollout."""

from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1]
if str(SOURCE / "scripts") not in sys.path:
    sys.path.insert(0, str(SOURCE / "scripts"))
from sdlc_core.storage import lock_file

INSTALL_GUARD = ".0xsdlc-install.guard"
SKILLS_SOURCE = SOURCE / "support" / "integrations" / "portable-skills"
CODEX_METADATA_SOURCE = SOURCE / "support" / "integrations" / "codex" / "metadata"
SKILL_NAMES = ("0xsdlc-autopilot", "0xsdlc-agent", "0xsdlc-bootstrap")
MANAGED_MARKER = ".0xsdlc-managed.json"
# Four-location installs predating managed markers. Unknown versions are preserved.
LEGACY_SKILL_HASHES = {
    "0xsdlc-autopilot": {"90f5ab3de144f681d8b2abac2f193f9277235670b4ca78315951228b1c34786a"},
    "0xsdlc-agent": {"23f84c41b9d57d4250f1301dfa957b5ef25758d04aa7e3b12540ac1d5f301ac3"},
    "0xsdlc-bootstrap": {"9d8a81268be223138772d935c93f761d66fbb2c2f817adc3637a50c96af7a6f5"},
}
PUBLISH_PATHS = [
    "AGENTS.md",
    "README.md",
    "docs",
    "support",
    "templates",
    "schemas",
    "scripts",
    "coding-standards",
    "0xSDLC-autopilot",
    "0xSDLC-design",
    "0xSDLC-fix",
    "0xSDLC-implement",
    "0xSDLC-plan",
    "0xSDLC-verify",
    "orchestrator",
]


def default_system_agents() -> Path:
    override = os.environ.get("0XSDLC_AGENTS_HOME")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        user_root = Path(os.environ.get("USERPROFILE", str(Path.home())))
        return user_root / ".agents" / "0xsdlc"
    return Path.home() / ".agents" / "0xsdlc"


def default_codex_skills() -> Path:
    override = os.environ.get("CODEX_HOME")
    if override:
        return Path(override).expanduser() / "skills"
    return Path.home() / ".codex" / "skills"


def default_claude_skills() -> Path:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config_dir).expanduser() if config_dir else Path.home() / ".claude"
    return base / "skills"


def default_cursor_skills() -> Path:
    return Path.home() / ".cursor" / "skills"


def default_shared_skills() -> Path:
    return Path.home() / ".agents" / "skills"


def remove_published_path(path: Path, root: Path) -> None:
    """Remove one known published child without touching runtime sessions or siblings."""
    root = root.resolve()
    parent = path.parent.resolve()
    if parent != root and not parent.is_relative_to(root):
        raise ValueError(f"refusing to remove path outside publish root: {path}")
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _path_exists(path: Path) -> bool:
    return path.exists() or path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_managed_skill(path: Path, name: str, codex_metadata: bool,
                         legacy_without_metadata: bool = False) -> None:
    """Refuse to replace a wrapper with unknown content or local edits."""
    if not _path_exists(path):
        return
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()) or not path.is_dir():
        raise ValueError(f"unverified 0xSDLC skill path; preserved: {path}")
    entries = list(path.rglob("*"))
    if any(item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()) for item in entries):
        raise ValueError(f"linked content in 0xSDLC skill; preserved: {path}")
    files = {item.relative_to(path).as_posix(): item for item in entries if item.is_file()}
    directories = {item.relative_to(path).as_posix() for item in entries if item.is_dir()}
    allowed = {"SKILL.md"}
    if codex_metadata:
        allowed.add("agents/openai.yaml")
    marker = files.pop(MANAGED_MARKER, None)
    if marker is None and legacy_without_metadata:
        allowed = {"SKILL.md"}
    allowed_dirs = {"agents"} if "agents/openai.yaml" in allowed else set()
    if (set(files) != allowed or directories != allowed_dirs
            or any(not item.is_file() and not item.is_dir() for item in entries)):
        raise ValueError(f"unknown files in 0xSDLC skill; preserved: {path}")
    if marker is not None:
        try:
            record = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"invalid managed marker; preserved: {path}") from exc
        if record != {"schema": 1, "files": {relative: file_hash(item) for relative, item in files.items()}}:
            raise ValueError(f"modified 0xSDLC skill; preserved: {path}")
    else:
        allowed_hashes = LEGACY_SKILL_HASHES[name] | {file_hash(SKILLS_SOURCE / name / "SKILL.md")}
        if file_hash(files["SKILL.md"]) not in allowed_hashes:
            raise ValueError(f"unverified legacy 0xSDLC skill; preserved: {path}")
        if codex_metadata and not legacy_without_metadata:
            metadata = CODEX_METADATA_SOURCE / name / "openai.yaml"
            if file_hash(files["agents/openai.yaml"]) != file_hash(metadata):
                raise ValueError(f"modified Codex metadata; preserved: {path}")


def write_managed_marker(staged: Path) -> None:
    files = {item.relative_to(staged).as_posix(): file_hash(item)
             for item in staged.rglob("*") if item.is_file()}
    (staged / MANAGED_MARKER).write_text(
        json.dumps({"schema": 1, "files": files}, sort_keys=True) + "\n", encoding="utf-8")


def preflight_install(runtime: Path, skill_targets: list[tuple[str, Path, bool]], upgrade: bool) -> list[Path]:
    """Check all collisions and sources before changing any published destination."""
    roots = [runtime, *(target for _, target, _ in skill_targets)]
    for index, left in enumerate(roots):
        if left == Path(left.anchor) or left == Path.home().resolve():
            raise ValueError(f"refusing to use a filesystem root or home directory as an install destination: {left}")
        if left == SOURCE or left.is_relative_to(SOURCE) or SOURCE.is_relative_to(left):
            raise ValueError(f"install target overlaps the source checkout: {left}")
        for right in roots[index + 1:]:
            if left == right or left.is_relative_to(right) or right.is_relative_to(left):
                raise ValueError(f"install destinations overlap: {left} and {right}")
        if _path_exists(left) and not left.is_dir():
            raise ValueError(f"install destination is not a directory: {left}")

    if any((parent / ".git").exists() for parent in (runtime, *runtime.parents)):
        raise ValueError(f"runtime destination must stay outside Git workspaces: {runtime}")
    missing_sources = [relative for relative in PUBLISH_PATHS if not _path_exists(SOURCE / relative)]
    missing_sources.extend(
        f"support/integrations/portable-skills/{name}"
        for name in SKILL_NAMES
        if not (SKILLS_SOURCE / name).is_dir()
    )
    missing_sources.extend(
        f"support/integrations/codex/metadata/{name}/openai.yaml"
        for name in SKILL_NAMES
        if not (CODEX_METADATA_SOURCE / name / "openai.yaml").is_file()
    )
    if missing_sources:
        raise FileNotFoundError("installer source is incomplete: " + ", ".join(missing_sources))

    if _path_exists(runtime) and any(path.name != INSTALL_GUARD for path in runtime.iterdir()) and not upgrade:
        raise FileExistsError(f"runtime destination is not empty (use --upgrade to replace managed paths): {runtime}")
    if not upgrade:
        conflicts = [
            target / name
            for _, target, _ in skill_targets
            for name in SKILL_NAMES
            if _path_exists(target / name)
        ]
        if conflicts:
            raise FileExistsError("0xSDLC skill paths already exist (use --upgrade to replace them): " + ", ".join(str(path) for path in conflicts))
    else:
        for label, target, codex_metadata in skill_targets:
            if label == "Cursor":
                continue  # Unverified Cursor folders are preserved, never published.
            for name in SKILL_NAMES:
                verify_managed_skill(target / name, name, codex_metadata,
                                     legacy_without_metadata=label == "portable")
    return roots


@contextmanager
def install_locks(roots: list[Path]):
    """Serialize cooperating installer invocations sharing any destination."""
    with ExitStack() as stack:
        for root in sorted(roots, key=lambda path: os.path.normcase(str(path))):
            root.mkdir(parents=True, exist_ok=True)
            guard_path = root / INSTALL_GUARD
            if guard_path.is_symlink() or (hasattr(guard_path, "is_junction") and guard_path.is_junction()):
                raise ValueError(f"unsafe linked installer guard: {guard_path}")
            guard = stack.enter_context(guard_path.open("a+b"))
            try:
                lock_file(guard)
            except OSError as exc:
                raise ValueError(f"another 0xSDLC install is using {root}; retry after it finishes") from exc
        for root in roots:
            if any(root.glob(".0xsdlc-stage-*")):
                raise ValueError(f"unfinished install recovery data in {root}; inspect it before retrying")
        yield


def stage_copy(source: Path, destination: Path, root: Path, stage_roots: list[Path], operations: list[dict[str, Path]]) -> None:
    stage_root = Path(tempfile.mkdtemp(prefix=".0xsdlc-stage-", dir=root))
    stage_roots.append(stage_root)
    staged = stage_root / "new"
    if source.is_dir():
        shutil.copytree(source, staged, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    else:
        shutil.copy2(source, staged)
    (stage_root / "destination.json").write_text(json.dumps({"name": destination.name}), encoding="utf-8")
    operations.append({"root": root, "destination": destination, "staged": staged, "backup": stage_root / "backup"})


def stage_retire(destination: Path, root: Path, stage_roots: list[Path], operations: list[dict[str, Path | None]]) -> None:
    stage_root = Path(tempfile.mkdtemp(prefix=".0xsdlc-stage-", dir=root))
    stage_roots.append(stage_root)
    (stage_root / "destination.json").write_text(json.dumps({"name": destination.name}), encoding="utf-8")
    operations.append({"root": root, "destination": destination, "staged": None, "backup": stage_root / "backup"})


class RollbackError(OSError):
    """An install rollback failed; staging directories contain recovery data."""


def apply_staged(operations: list[dict[str, Path]], stage_roots: list[Path]) -> None:
    committed: list[dict[str, Path | bool]] = []
    rollback_errors: list[str] = []
    preserve_stage_roots = False
    try:
        for operation in operations:
            destination = operation["destination"]
            backup = operation["backup"]
            had_destination = _path_exists(destination)
            if had_destination:
                os.replace(destination, backup)
            try:
                if operation["staged"] is not None:
                    os.replace(operation["staged"], destination)
            except OSError:
                if had_destination:
                    try:
                        os.replace(backup, destination)
                    except OSError as exc:
                        rollback_errors.append(f"could not restore {destination} from {backup}: {exc}")
                raise
            committed.append({**operation, "had_destination": had_destination})
    except OSError:
        for operation in reversed(committed):
            destination = operation["destination"]
            try:
                remove_published_path(destination, operation["root"])
            except OSError as exc:
                rollback_errors.append(f"could not remove partially published {destination}: {exc}")
            if operation["had_destination"]:
                try:
                    os.replace(operation["backup"], destination)
                except OSError as exc:
                    rollback_errors.append(f"could not restore {destination} from {operation['backup']}: {exc}")
        if rollback_errors:
            preserve_stage_roots = True
            preserved = ", ".join(str(path) for path in stage_roots)
            details = "; ".join(rollback_errors)
            raise RollbackError(
                f"install failed and rollback was incomplete ({details}); recovery backups were preserved in: {preserved}"
            )
        raise
    finally:
        if not preserve_stage_roots:
            for stage_root in stage_roots:
                shutil.rmtree(stage_root, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish 0xSDLC contracts to the user-level agent directory")
    parser.add_argument(
        "--agents-dir",
        type=Path,
        default=default_system_agents(),
        help="contract directory (default: user-level .agents/0xsdlc)",
    )
    parser.add_argument(
        "--skills-dir",
        type=Path,
        help="deprecated alias for the legacy Codex skill retirement directory",
    )
    parser.add_argument("--codex-skills-dir", type=Path, default=default_codex_skills())
    parser.add_argument("--claude-skills-dir", type=Path, default=default_claude_skills())
    parser.add_argument("--cursor-skills-dir", type=Path, default=default_cursor_skills())
    parser.add_argument(
        "--portable-skills-dir",
        "--shared-skills-dir",
        dest="portable_skills_dir",
        type=Path,
        default=default_shared_skills(),
        help="portable skill directory (default: user-level .agents/skills)",
    )
    parser.add_argument(
        "--skip-codex-skills",
        action="store_true",
        help="deprecated; use --skip-provider-skills for a contracts-only install",
    )
    parser.add_argument("--skip-provider-skills", action="store_true", help="publish contracts only; install no skill wrappers")
    parser.add_argument(
        "--upgrade", "--force", dest="force", action="store_true",
        help="replace only published 0xSDLC paths and named skill folders; preserve sessions and sibling skills",
    )
    parser.add_argument("--expect-managed-snapshot", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.skip_codex_skills:
        parser.error("--skip-codex-skills is incompatible with shared Codex skills; use --skip-provider-skills")
    target = args.agents_dir.expanduser().resolve()
    skill_targets: list[tuple[str, Path, bool]] = []
    if not args.skip_provider_skills:
        codex_target = (args.skills_dir or args.codex_skills_dir).expanduser().resolve()
        skill_targets = [
            ("Claude Code", args.claude_skills_dir.expanduser().resolve(), False),
            ("Cursor", args.cursor_skills_dir.expanduser().resolve(), False),
            ("portable", args.portable_skills_dir.expanduser().resolve(), True),
        ]
        if not args.skip_codex_skills:
            skill_targets.insert(0, ("Codex", codex_target, True))
    stage_roots: list[Path] = []
    try:
        roots = preflight_install(target, skill_targets, args.force)
        # Legacy native roots are locked only when already present; fresh
        # installs do not create Codex or Cursor skill directories.
        lock_roots = [root for index, root in enumerate(roots)
                      if index in (0, 2, 4) or root.exists()]
        with install_locks(lock_roots):
            def verify_snapshot() -> None:
                if args.expect_managed_snapshot is None:
                    return
                if len(roots) != 5 or args.skip_codex_skills or args.skip_provider_skills:
                    raise ValueError("managed snapshot requires all five install destinations")
                updater = runpy.run_path(str(SOURCE / "scripts" / "0xsdlc-autoupdate.py"))
                expectation = json.loads(args.expect_managed_snapshot.read_text(encoding="utf-8"))
                observed = updater["install_fingerprint"](roots, expectation["managed"], allow_missing=True)
                if not observed or observed != expectation["fingerprint"]:
                    raise ValueError("managed paths changed before publication; refusing update")
            verify_snapshot()
            preflight_install(target, skill_targets, args.force)
            operations: list[dict[str, Path]] = []
            for relative in PUBLISH_PATHS:
                stage_copy(SOURCE / relative, target / relative, target, stage_roots, operations)
            if not args.skip_provider_skills:
                for label, skills_target, codex_metadata in skill_targets:
                    for name in SKILL_NAMES:
                        destination = skills_target / name
                        if label in ("portable", "Claude Code"):
                            stage_copy(SKILLS_SOURCE / name, destination, skills_target, stage_roots, operations)
                            if label == "portable":
                                shutil.copytree(CODEX_METADATA_SOURCE / name, operations[-1]["staged"] / "agents")
                            write_managed_marker(operations[-1]["staged"])
                        elif label == "Codex" and _path_exists(destination):
                            stage_retire(destination, skills_target, stage_roots, operations)
                        elif label == "Cursor" and _path_exists(destination):
                            try:
                                verify_managed_skill(destination, name, False)
                            except ValueError:
                                print(f"Preserved unverified Cursor skill: {destination}", file=sys.stderr)
                            else:
                                stage_retire(destination, skills_target, stage_roots, operations)
            for label, skills_target, codex_metadata in skill_targets:
                if label != "Cursor":
                    for name in SKILL_NAMES:
                        verify_managed_skill(skills_target / name, name, codex_metadata,
                                             legacy_without_metadata=label == "portable")
            for operation in operations:
                if operation["staged"] is None:
                    verify_managed_skill(operation["destination"], operation["destination"].name,
                                         operation["root"] == codex_target)
            verify_snapshot()
            apply_staged(operations, stage_roots)
    except (FileExistsError, FileNotFoundError, OSError, ValueError) as exc:
        if not isinstance(exc, RollbackError):
            for stage_root in stage_roots:
                shutil.rmtree(stage_root, ignore_errors=True)
        print(f"Install stopped: {exc}", file=sys.stderr)
        return 2
    print(f"Installed 0xSDLC into {target}")
    for label, skills_target, _ in skill_targets:
        if label in ("portable", "Claude Code"):
            print(f"Installed 0xSDLC skills for {label} into {skills_target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
