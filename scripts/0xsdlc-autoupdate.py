"""Opt-in hourly 0xSDLC updates on Windows using an isolated clone."""
from __future__ import annotations

import argparse
import ast
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from itertools import chain
from pathlib import Path
from typing import Any

REPO = "https://github.com/callmebohdan/0xSDLC.git"
BRANCH = "main"
TASK = "0xSDLC auto-update"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GRACE_SECONDS = 30 * 60
MAX_SCAN_DIRS = 4000
MAX_SCAN_SECONDS = 15
TEST_TIMEOUT = 1800
INSTALL_GUARD = ".0xsdlc-install.guard"
SKIP_DIRS = {".git", ".agents", ".venv", "venv", "node_modules", "__pycache__", "build", "dist", ".cache", ".0xsdlc-updater"}
TERMINAL = {"completed", "succeeded", "adapter-completed", "retrospective"}


class Deferred(RuntimeError):
    """An update should wait rather than publish now."""


def atomic_write(path: Path, text: str) -> None:
    fd, name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def lock_file(handle) -> None:
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def updater_lock(path: Path):
    with path.open("a+b") as handle:
        try:
            lock_file(handle)
        except OSError as exc:
            raise Deferred("another updater invocation is running") from exc
        yield


def linked(path: Path) -> bool:
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        return True
    if os.name == "nt":
        try:
            return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        except FileNotFoundError:
            return False
    return False


def console_python() -> Path:
    python = Path(sys.executable).resolve()
    if python.name.lower() == "pythonw.exe":
        sibling = python.with_name("python.exe")
        if sibling.is_file():
            return sibling
    return python


def clean_env(overrides: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GIT_", "0XSDLC_", "SDLC_UPDATER_", "PYTHON"))
           and k.upper() not in {"CODEX_HOME", "CLAUDE_CONFIG_DIR", "GH_TOKEN", "GITHUB_TOKEN"}}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
               GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.update(overrides or {})
    return env


def run(*args: str | Path, cwd: Path | None = None, timeout: int | None = 180,
        env: dict[str, str] | None = None, label: str | None = None) -> str:
    result = subprocess.run([str(arg) for arg in args], cwd=cwd, env=clean_env(env),
                            capture_output=True, encoding="utf-8", errors="replace",
                            timeout=timeout, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    if result.returncode:
        # No arbitrary subprocess output or environment values in the update log.
        raise RuntimeError(f"{label or Path(str(args[0])).name} failed (exit {result.returncode})")
    return result.stdout.strip()


TASK_OWNER_CHECK = (
    "$owner=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;"
    "function OwnsTask($t){"
    "$id=$t.Principal.UserId;"
    "if($id -match '^S-1-'){return $id -eq $owner};"
    "try{return (New-Object Security.Principal.NTAccount($id)).Translate([Security.Principal.SecurityIdentifier]).Value -eq $owner}catch{return $false}};"
)


def powershell(command: str, **env: str) -> str:
    return run("powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
               "$ErrorActionPreference='Stop'; " + command, env=env, timeout=60)


def destinations(home: Path) -> list[Path]:
    return [home / ".agents" / "0xsdlc", home / ".codex" / "skills",
            home / ".claude" / "skills", home / ".cursor" / "skills", home / ".agents" / "skills"]


def installer_args(roots: list[Path]) -> list[str | Path]:
    flags = ("--agents-dir", "--codex-skills-dir", "--claude-skills-dir",
             "--cursor-skills-dir", "--portable-skills-dir")
    return [arg for pair in zip(flags, roots) for arg in pair]


def installer_manifest(source: Path) -> list[list[Any]]:
    """Read the candidate installer publication lists without executing it."""
    tree = ast.parse((source / "scripts" / "install.py").read_text(encoding="utf-8"))
    constants = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in {"PUBLISH_PATHS", "SKILL_NAMES"}:
                constants[node.targets[0].id] = ast.literal_eval(node.value)
    managed = [[0, name] for name in constants["PUBLISH_PATHS"]]
    # Codex native entries are tracked as absent after migration. Cursor is no
    # longer published; older state still retains its historical fingerprint.
    managed.extend([index, name] for index in (1, 2, 4) for name in constants["SKILL_NAMES"])
    validate_manifest(managed)
    return managed


def validate_manifest(managed: list[list[Any]]) -> None:
    if not isinstance(managed, list) or not managed:
        raise ValueError("invalid managed install manifest")
    for item in managed:
        if (not isinstance(item, list) or len(item) != 2 or type(item[0]) is not int
                or not 0 <= item[0] < 5 or not isinstance(item[1], str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", item[1])
                or item[1].casefold() in {"sessions", "logs"}):
            raise ValueError("unsafe managed install path")


def file_content_digest(path: Path) -> bytes:
    """Hash LF-normalized text; preserve raw bytes for files containing NUL."""
    raw = hashlib.sha256()
    text = hashlib.sha256()
    binary = False
    trailing_cr = b""
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            raw.update(chunk)
            binary = binary or b"\0" in chunk
            if not binary:
                chunk = trailing_cr + chunk
                trailing_cr = b"\r" if chunk.endswith(b"\r") else b""
                if trailing_cr:
                    chunk = chunk[:-1]
                text.update(chunk.replace(b"\r\n", b"\n"))
    text.update(trailing_cr)
    return raw.digest() if binary else text.digest()


def install_fingerprint(roots: list[Path], managed: list[list[Any]], *, allow_missing: bool = False) -> str | None:
    validate_manifest(managed)
    digest = hashlib.sha256()
    for index, name in managed:
        root = roots[index]
        child = root / name
        if linked(child) or linked(root):
            return None
        digest.update(f"{index}:{name}\0".encode())
        if not child.exists():
            if not allow_missing:
                return None
            digest.update(b"missing\0")
            continue
        paths = [child] if child.is_file() else sorted(child.rglob("*"))
        for path in paths:
            relative = path.relative_to(child)
            if "__pycache__" in relative.parts or path.suffix == ".pyc":
                continue
            if linked(path):
                return None
            digest.update(str(relative.as_posix()).encode("utf-8") + b"\0")
            if path.is_file():
                digest.update(b"file\0")
                digest.update(file_content_digest(path))
            elif path.is_dir():
                digest.update(b"dir\0")
            else:
                return None
    return digest.hexdigest()


# A py launcher can forward through a venv redirector. Exclude at most those
# two verified ancestors, and never an ordinary Python process with matching args.
PROCESS_SCAN = (
    "$own=$processes | Where-Object {$_.ProcessId -eq [int]$env:U_PID};"
    "$launchers=@();"
    "$pythonName='^(python(?:[0-9.]+)?w?|py)(\\.exe)?$';"
    "function Tail($command){return ($command -replace '^\\s*(?:\"[^\"]+\"|\\S+)\\s*','')};"
    "function LauncherKind($p,$child){"
    "if(!$p -or !$child -or !$p.CreationDate -or !$child.CreationDate -or $p.CreationDate -gt $child.CreationDate){return ''};"
    "$argsTail=Tail $p.CommandLine;"
    "if($p.Name -match '^py(\\.exe)?$'){"
    "$argsTail=$argsTail -replace '^-(?:[23](?:\\.[0-9]+)?(?:-[0-9]+)?|V:[^ ]+)\\s+','';"
    "if($argsTail -and $argsTail -ceq (Tail $child.CommandLine)){return 'py'};return ''};"
    "if($p.Name -notmatch $pythonName -or !$p.ExecutablePath -or !$child.ExecutablePath -or "
    "$p.ExecutablePath -eq $child.ExecutablePath -or $p.ExecutablePath -notmatch '[\\\\/]Scripts[\\\\/]python(?:[0-9.]+)?w?\\.exe$' "
    "-or !$argsTail -or $argsTail -cne (Tail $child.CommandLine)){return ''};"
    "$venv=Split-Path -Parent (Split-Path -Parent $p.ExecutablePath);"
    "if(Test-Path -LiteralPath (Join-Path $venv 'pyvenv.cfg') -PathType Leaf){return 'venv'};return ''};"
    "$parent=$processes | Where-Object {$_.ProcessId -eq $own.ParentProcessId};"
    "$kind=LauncherKind $parent $own;"
    "if($kind){$launchers+= $parent.ProcessId};"
    "if($kind -eq 'venv'){"
    "$grand=$processes | Where-Object {$_.ProcessId -eq $parent.ParentProcessId};"
    "if((LauncherKind $grand $parent) -eq 'py'){$launchers+= $grand.ProcessId}};"
    "$p=$processes | Where-Object { $_.ProcessId -ne [int]$env:U_PID -and "
    "$_.ProcessId -notin $launchers -and $_.Name -match $pythonName "
    "-and $_.CommandLine -match '(?i)(0xsdlc\\.py|install\\.py|0xsdlc-autoupdate\\.py|[\\\\/]updater\\.py)' };"
    "if($p){'active'}else{'idle'}"
)

def active_processes() -> bool:
    return powershell("$processes=Get-CimInstance Win32_Process;" + PROCESS_SCAN,
                      U_PID=str(os.getpid())) != "idle"


def session_busy(root: Path, now: float, deadline: float | None = None) -> bool:
    if not root.is_dir():
        return False
    for index, task in enumerate(root.iterdir()):
        if index >= MAX_SCAN_DIRS or (deadline is not None and time.monotonic() > deadline):
            raise Deferred("session scan reached its safety limit")
        if not task.is_dir() or linked(task):
            continue
        route = task / "route.json"
        marker = task / ".0xsdlc.lock"
        guard = task / ".0xsdlc.guard"
        if guard.is_file():
            try:
                with guard.open("r+b") as handle:
                    lock_file(handle)
            except OSError:
                return True
        if marker.is_file() and now - marker.stat().st_mtime < GRACE_SECONDS:
            return True
        if not route.is_file():
            continue
        recent = now - route.stat().st_mtime < GRACE_SECONDS
        try:
            status = json.loads(route.read_text(encoding="utf-8")).get("status", "unknown")
        except (OSError, ValueError, AttributeError):
            if recent:
                return True
            continue
        if status == "running" or (recent and status not in TERMINAL):
            return True
    return False


def project_session_roots(projects: list[Path], deadline: float):
    count = 0
    def fail(error):
        raise Deferred("could not inspect a configured project root") from error
    for root in projects:
        if not root.exists():
            continue
        for directory, dirs, _ in os.walk(root, topdown=True, onerror=fail, followlinks=False):
            count += 1
            if count > MAX_SCAN_DIRS or time.monotonic() > deadline:
                raise Deferred("project scan reached its safety limit; narrow configured roots")
            project = Path(directory)
            yield project / ".agents" / "0xSDLC" / "sessions"
            yield project / ".agents" / "0xsdlc" / "sessions"
            # Legacy session roots are immediate children of a project's logs folder.
            if (project / ".git").exists():
                logs = project / "logs"
                if logs.is_dir():
                    yield from (path for path in logs.iterdir() if path.is_dir() and not linked(path))
                dirs[:] = []
            else:
                dirs[:] = [name for name in dirs if name.casefold() not in SKIP_DIRS
                           and not linked(project / name)]


class Updater:
    def __init__(self, home: Path, repo: str = REPO, *, process_probe=active_processes):
        self.user_home = home.resolve()
        self.home = self.user_home / ".0xsdlc-updater"
        self.home.mkdir(parents=True, exist_ok=True)
        if linked(self.home):
            raise ValueError("updater directory must not be a junction or symlink")
        self.repo = repo  # Production CLI never accepts a repository override.
        self.clone = self.home / "repo"
        self.state = self.home / "state.json"
        self.config = self.home / "roots.json"
        self.log_path = self.home / "log.txt"
        self.script = self.home / "updater.py"
        self.python = console_python()
        self.roots = destinations(self.user_home)
        self.process_probe = process_probe

    def log(self, message: str) -> None:
        line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {message}"
        old = self.log_path.read_text(encoding="utf-8").splitlines() if self.log_path.exists() else []
        atomic_write(self.log_path, "\n".join([*old, line][-200:]) + "\n")
        if sys.stdout:
            print(line)

    def configured_roots(self) -> tuple[list[Path], list[Path]]:
        defaults = [self.user_home / "Documents" / name for name in ("github", "Development", "Codex")]
        if os.name == "nt":
            defaults.append(Path(self.user_home.anchor) / "workspace")
        configured = json.loads(self.config.read_text(encoding="utf-8")) if self.config.exists() else {}
        projects = [*defaults, *(Path(p) for p in configured.get("projects", []))]
        sessions = [self.roots[0] / "sessions", *(Path(p) for p in configured.get("sessions", []))]
        if os.environ.get("0XSDLC_SESSIONS_ROOT"):
            sessions.append(Path(os.environ["0XSDLC_SESSIONS_ROOT"]).expanduser())
        return list(dict.fromkeys(p.resolve() for p in projects)), list(dict.fromkeys(p.resolve() for p in sessions))

    def require_idle(self) -> None:
        if self.process_probe():
            raise Deferred("0xSDLC or installer process detected")
        for root in self.roots:
            if any(linked(path) for path in (root, *root.parents) if path.exists()):
                raise Deferred("a managed install root traverses a junction or symlink")
            if root.is_dir() and any(root.glob(".0xsdlc-stage-*")):
                raise Deferred("unfinished installer recovery data; inspect before retrying")
            guard = root / INSTALL_GUARD
            if guard.is_file():
                try:
                    with guard.open("r+b") as handle:
                        lock_file(handle)
                except OSError as exc:
                    raise Deferred("another installer holds a destination lock") from exc
        projects, sessions = self.configured_roots()
        now = time.time()
        deadline = time.monotonic() + MAX_SCAN_SECONDS
        for root in chain(sessions, project_session_roots(projects, deadline)):
            if time.monotonic() > deadline:
                raise Deferred("session scan reached its safety limit")
            if session_busy(root, now, deadline):
                raise Deferred("active or recently changed session detected")

    def git(self, *args: str | Path, cwd: Path | None = None) -> str:
        hooks = self.home / "empty-hooks"
        hooks.mkdir(exist_ok=True)
        if linked(hooks) or any(hooks.iterdir()):
            raise Deferred("updater hooks directory is not empty")
        return run("git", "-c", "credential.helper=", "-c", f"core.hooksPath={hooks}",
                   "-c", "http.followRedirects=false", *args, cwd=cwd)

    def fetch(self) -> str:
        if not self.clone.exists():
            with tempfile.TemporaryDirectory(prefix="clone-", dir=self.home) as temp:
                fresh = Path(temp) / "repo"
                self.git("clone", "--quiet", "--single-branch", "--branch", BRANCH, "--no-tags",
                         self.repo, fresh)
                fresh.rename(self.clone)
        if linked(self.clone) or linked(self.clone / ".git") or not (self.clone / ".git").is_dir():
            raise Deferred("updater clone is not a normal Git checkout; no files removed")
        allowed = {"core.repositoryformatversion", "core.filemode", "core.bare", "core.logallrefupdates",
                   "core.symlinks", "core.ignorecase", "remote.origin.url", "remote.origin.fetch",
                   "remote.origin.tagopt", "branch.main.remote", "branch.main.merge"}
        keys = self.git("config", "--local", "--no-includes", "--name-only", "--list", cwd=self.clone).splitlines()
        if set(keys) - allowed:
            raise Deferred("updater clone contains unexpected local Git configuration")
        if self.git("config", "--local", "--get", "remote.origin.url", cwd=self.clone) != self.repo:
            raise Deferred("updater clone remote differs from the authorized repository")
        if self.git("status", "--porcelain", cwd=self.clone):
            raise Deferred("updater clone is dirty; no files overwritten")
        self.git("fetch", "--quiet", "--no-tags", self.repo, f"refs/heads/{BRANCH}", cwd=self.clone)
        latest = self.git("rev-parse", "FETCH_HEAD", cwd=self.clone)
        if not re.fullmatch(r"[a-f0-9]{40}", latest):
            raise ValueError("unexpected fetched commit")
        return latest

    def read_state(self) -> dict[str, Any]:
        if not self.state.is_file():
            return {}
        state = json.loads(self.state.read_text(encoding="utf-8"))
        validate_manifest(state["managed"])
        if not re.fullmatch(r"[a-f0-9]{40}", state["commit"]) or not re.fullmatch(r"[a-f0-9]{64}", state["fingerprint"]):
            raise ValueError("invalid updater state")
        return state

    def update(self) -> None:
        # Never follow production environment overrides to a surprise destination.
        if any(os.environ.get(key) for key in ("0XSDLC_AGENTS_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR")):
            raise Deferred("custom install destination override detected; use manual installation")
        latest = self.fetch()
        state = self.read_state()
        current = install_fingerprint(self.roots, state["managed"], allow_missing=True) if state else None
        if state and state["commit"] == latest and current == state["fingerprint"] and not any(
                root.is_dir() and any(root.glob(".0xsdlc-stage-*")) for root in self.roots):
            self.log(f"already current at {latest[:8]} (managed files verified)")
            return
        self.require_idle()
        if state:
            self.git("merge-base", "--is-ancestor", state["commit"], latest, cwd=self.clone)
        self.git("checkout", "--quiet", "--detach", latest, cwd=self.clone)
        managed = installer_manifest(self.clone)
        with tempfile.TemporaryDirectory(prefix="validation-", dir=self.home) as directory:
            home = Path(directory) / "home"
            home.mkdir()
            test_env = {"HOME": str(home), "USERPROFILE": str(home)}
            run(self.python, "-s", "-B", "-m", "unittest", "discover", "-s", "tests", cwd=self.clone,
                timeout=TEST_TIMEOUT, env=test_env, label="regression tests")
            run(self.python, "-s", "-B", self.clone / "scripts" / "validate_harness.py", cwd=self.clone, env=test_env, label="harness validation")
            staged = destinations(home)
            run(self.python, "-s", "-B", self.clone / "scripts" / "install.py", "--force", *installer_args(staged),
                cwd=self.clone, timeout=300, env=test_env, label="staged installation")
            retired_names = [name for index, name in managed if index == 1]
            if any((staged[index] / name).exists() or linked(staged[index] / name)
                   for index in (1, 3) for name in retired_names):
                raise RuntimeError("candidate installation recreated a retired native skill entry")
            expected = install_fingerprint(staged, managed, allow_missing=True)
            if not expected:
                raise RuntimeError("candidate installation could not be verified")
            if self.git("status", "--porcelain", cwd=self.clone):
                raise RuntimeError("candidate validation changed the source checkout")
            actual = install_fingerprint(self.roots, managed, allow_missing=True)
            if actual != expected:
                if state and install_fingerprint(self.roots, state["managed"], allow_missing=True) != state["fingerprint"]:
                    raise Deferred("managed files changed since the last verified update; inspect or update manually")
                if not state and any((self.roots[index] / name).exists() or linked(self.roots[index] / name)
                                     for index, name in managed):
                    raise Deferred("existing managed files are unverified; inspect and manually upgrade before enrolling")
                previous = state.get("managed", [])
                if any((self.roots[index] / name).exists() or linked(self.roots[index] / name)
                       for index, name in managed if [index, name] not in previous) and state:
                    raise Deferred("new managed path already exists; inspect and update manually")
                snapshot_paths = [*managed, *(item for item in previous if item not in managed)]
                snapshot = install_fingerprint(self.roots, snapshot_paths, allow_missing=True)
                if state and install_fingerprint(self.roots, state["managed"], allow_missing=True) != state["fingerprint"]:
                    raise Deferred("managed files changed while preparing publication")
                if state and any((self.roots[index] / name).exists() or linked(self.roots[index] / name)
                                 for index, name in managed if [index, name] not in previous):
                    raise Deferred("new managed path appeared while preparing publication")
                if not state and snapshot != install_fingerprint(destinations(Path(directory) / "empty"), snapshot_paths, allow_missing=True):
                    raise Deferred("managed files appeared while preparing enrollment")
                if not snapshot:
                    raise Deferred("could not safely snapshot managed files")
                snapshot_file = Path(directory) / "expected-install.json"
                snapshot_file.write_text(json.dumps({"managed": snapshot_paths, "fingerprint": snapshot}), encoding="utf-8")
                self.require_idle()
                # The installer holds destination locks and stages/rolls back its own publication.
                # Do not impose a forced timeout during live filesystem replacement.
                run(self.python, "-s", "-B", self.clone / "scripts" / "install.py", "--force", *installer_args(self.roots),
                    "--expect-managed-snapshot", snapshot_file,
                    cwd=self.clone, timeout=None, label="live installation; inspect recovery data if present")
                if install_fingerprint(self.roots, managed, allow_missing=True) != expected:
                    raise RuntimeError("installer completed but managed files do not match the validated candidate")
            atomic_write(self.state, json.dumps({"commit": latest, "fingerprint": expected,
                                                "managed": managed}, indent=2) + "\n")
            self.log(f"verified and installed {latest[:8]}")

    def try_update(self) -> int:
        try:
            self.update()
            return 0
        except Deferred as exc:
            self.log(f"deferred: {exc}")
            return 0
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
            self.log(f"NOT updated; will retry: {exc}")
            return 1

    def register(self, task: str = TASK) -> None:
        windowless = self.python.with_name("pythonw.exe")
        powershell(
            TASK_OWNER_CHECK + "$existing=Get-ScheduledTask -TaskPath '\\' -TaskName $env:U_TASK -ErrorAction SilentlyContinue;"
            "if($existing -and (!(OwnsTask $existing) -or $existing.Actions.Count -ne 1 -or $existing.Actions.Execute -ne $env:U_PY -or $existing.Actions.Arguments -ne ('-I \"'+$env:U_SCRIPT+'\" run'))){throw 'Different task already exists'};"
            "$a=New-ScheduledTaskAction -Execute $env:U_PY -Argument ('-I \"'+$env:U_SCRIPT+'\" run');"
            "$t=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 1);"
            "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable "
            "-MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0);"
            "$s.AllowHardTerminate=$false;"
            "$p=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) "
            "-LogonType Interactive -RunLevel Limited;"
            "Register-ScheduledTask -TaskPath '\\' -TaskName $env:U_TASK -Action $a -Trigger $t -Settings $s -Principal $p -Force | Out-Null;"
            "$registered=Get-ScheduledTask -TaskPath '\\' -TaskName $env:U_TASK;"
            "if($registered.Actions.Execute -ne $env:U_PY -or $registered.Triggers.Repetition.Interval -ne 'PT1H' -or $registered.Settings.AllowHardTerminate){throw 'Task verification failed'}",
            U_PY=str(windowless if windowless.is_file() else self.python), U_SCRIPT=str(self.script), U_TASK=task)

    def scheduler_status(self, task: str = TASK) -> str:
        return powershell(
            "$t=Get-ScheduledTask -TaskPath '\\' -TaskName $env:U_TASK -ErrorAction SilentlyContinue;"
            "if(!$t){'Automatic updates: off';return};"
            "$i=$t | Get-ScheduledTaskInfo;"
            "if($i.LastTaskResult -eq 267011){$last='not run yet'}else{$last=[string]$i.LastRunTime};"
            "'Automatic updates: '+$t.State+', last: '+$last+', result: '+$i.LastTaskResult+', next: '+$i.NextRunTime;"
            "'Action: '+$t.Actions.Execute+' '+$t.Actions.Arguments+', interval: '+$t.Triggers.Repetition.Interval",
            U_TASK=task)

    def status(self) -> int:
        state = self.read_state()
        verified = bool(state and install_fingerprint(self.roots, state["managed"], allow_missing=True) == state["fingerprint"])
        print("Last verified installed commit:", state.get("commit", "none"))
        print("Managed files:", "match last verified install" if verified else "not verified (unknown or changed)")
        print(self.scheduler_status())
        if self.log_path.exists():
            print("\n".join(self.log_path.read_text(encoding="utf-8").splitlines()[-10:]))
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "run", "status", "uninstall"))
    parser.add_argument("--project-root", action="append", type=Path, default=[])
    parser.add_argument("--session-root", action="append", type=Path, default=[])
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("automatic updates require Windows Task Scheduler")
    if args.command != "install" and (args.project_root or args.session_root):
        parser.error("additional scan roots apply only to install")
    updater = Updater(Path.home())
    try:
        if args.command == "status":
            return updater.status()
        with updater_lock(updater.home / "update.guard"):
            if args.command == "uninstall":
                powershell(TASK_OWNER_CHECK + "$t=Get-ScheduledTask -TaskPath '\\' -TaskName $env:U_TASK -ErrorAction SilentlyContinue;"
                           "if($t){if(!(OwnsTask $t) -or $t.Actions.Count -ne 1 -or $t.Actions.Execute -ne $env:U_PY -or $t.Actions.Arguments -ne ('-I \"'+$env:U_SCRIPT+'\" run')){throw 'Different task exists'};"
                           "Unregister-ScheduledTask -TaskPath '\\' -TaskName $env:U_TASK -Confirm:$false}",
                           U_TASK=TASK, U_SCRIPT=str(updater.script),
                           U_PY=str(updater.python.with_name("pythonw.exe") if updater.python.with_name("pythonw.exe").is_file() else updater.python))
                print("Automatic updates are off; 0xSDLC and updater data remain installed.")
                return 0
            if args.command == "run":
                return updater.try_update()
            if args.project_root or args.session_root or not updater.config.exists():
                atomic_write(updater.config, json.dumps({"projects": [str(p.resolve()) for p in args.project_root],
                                                         "sessions": [str(p.resolve()) for p in args.session_root]}, indent=2))
            if Path(__file__).resolve() != updater.script.resolve():
                atomic_write(updater.script, Path(__file__).read_text(encoding="utf-8"))
            initial = updater.try_update()
            updater.register()
            print(updater.scheduler_status())
            if initial:
                print("Initial update failed; scheduled checks will retry. See the local log.")
            return initial
    except Deferred as exc:
        print(f"Deferred: {exc}", file=sys.stderr)
        return 0 if args.command == "run" else 1
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"Updater stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
