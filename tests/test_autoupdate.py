"""Controlled updater tests: no real home, scheduler, network or user project writes."""
from __future__ import annotations

import importlib.util
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("sdlc_updater", ROOT / "scripts" / "0xsdlc-autoupdate.py")
assert SPEC is not None and SPEC.loader is not None
U = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(U)


class UpdaterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()

    def test_manifest_tracks_native_codex_absence_without_cursor_publication(self) -> None:
        managed = U.installer_manifest(ROOT)
        self.assertIn([1, "0xsdlc-agent"], managed)
        self.assertIn([2, "0xsdlc-agent"], managed)
        self.assertIn([4, "0xsdlc-agent"], managed)
        self.assertNotIn([3, "0xsdlc-agent"], managed)
        roots = U.destinations(self.home)
        empty = U.install_fingerprint(roots, managed, allow_missing=True)
        self.assertIsNotNone(empty)
        duplicate = roots[1] / "0xsdlc-agent" / "SKILL.md"
        duplicate.parent.mkdir(parents=True)
        duplicate.write_text("duplicate", encoding="utf-8")
        self.assertNotEqual(U.install_fingerprint(roots, managed, allow_missing=True), empty)

    def test_fingerprint_normalizes_text_only_and_preserves_lf_identity(self) -> None:
        roots = U.destinations(self.home)
        root = roots[0]
        root.mkdir(parents=True)
        path = root / "fixture.txt"
        managed = [[0, "fixture.txt"]]
        lf = b"first\nsecond\n"
        path.write_bytes(lf)
        expected = hashlib.sha256(b"0:fixture.txt\0.\0file\0" + hashlib.sha256(lf).digest()).hexdigest()
        self.assertEqual(U.install_fingerprint(roots, managed), expected)
        path.write_bytes(b"first\r\nsecond\r\n")
        self.assertEqual(U.install_fingerprint(roots, managed), expected)
        path.write_bytes(b"first\r\nseconD\r\n")
        self.assertNotEqual(U.install_fingerprint(roots, managed), expected)
        # The CR/LF pair crosses the one-MiB read boundary.
        path.write_bytes(b"x" * (1024 * 1024 - 1) + b"\n")
        boundary_lf = U.install_fingerprint(roots, managed)
        path.write_bytes(b"x" * (1024 * 1024 - 1) + b"\r\n")
        self.assertEqual(U.install_fingerprint(roots, managed), boundary_lf)
        path.write_bytes(b"first\x00\nsecond\n")
        binary_lf = U.install_fingerprint(roots, managed)
        path.write_bytes(b"first\x00\r\nsecond\r\n")
        self.assertNotEqual(U.install_fingerprint(roots, managed), binary_lf)
        # A NUL in a later chunk forces raw hashing of the entire file.
        binary = b"first\r\n" + b"x" * (1024 * 1024) + b"\x00"
        path.write_bytes(binary)
        self.assertEqual(U.file_content_digest(path), hashlib.sha256(binary).digest())
        for content in (b"first\rsecond", b"first\nsecond", b"first\nsecond\r"):
            path.write_bytes(content)
            self.assertEqual(U.file_content_digest(path), hashlib.sha256(content).digest())
        path.write_bytes(b"first\nsecond")
        self.assertNotEqual(U.install_fingerprint(roots, managed), expected)

    @unittest.skipUnless(os.name == "nt", "Windows process scanner")
    def test_launcher_parent_only_is_excluded(self) -> None:
        fixture = (
            "$stamp=Get-Date;"
            "$processes=@("
            "[pscustomobject]@{ProcessId=10;ParentProcessId=9;Name='python.exe';"
            "CommandLine='python.exe -B 0xsdlc-autoupdate.py run';CreationDate=$stamp},"
            "[pscustomobject]@{ProcessId=9;ParentProcessId=8;Name='py.exe';"
            "CommandLine='py.exe -3.14 -B 0xsdlc-autoupdate.py run';CreationDate=$stamp});"
        )
        self.assertEqual(U.powershell(fixture + U.PROCESS_SCAN, U_PID="10"), "idle")
        unrelated = (
            "$processes += [pscustomobject]@{ProcessId=11;ParentProcessId=8;Name='python.exe';"
            "CommandLine='python.exe -B 0xSDLC.py native open';CreationDate=$stamp};"
        )
        self.assertEqual(U.powershell(fixture + unrelated + U.PROCESS_SCAN, U_PID="10"), "active")
        changed_parent = "$processes[1].CommandLine='py.exe 0xSDLC.py resume';"
        self.assertEqual(U.powershell(fixture + changed_parent + U.PROCESS_SCAN, U_PID="10"), "active")
        ordinary_parent = (
            "$processes[1].Name='python.exe';"
            "$processes[1].CommandLine=$processes[0].CommandLine;"
            "$processes[0] | Add-Member ExecutablePath 'C:\\Python\\python.exe';"
            "$processes[1] | Add-Member ExecutablePath 'C:\\Python\\python.exe';"
        )
        self.assertEqual(U.powershell(fixture + ordinary_parent + U.PROCESS_SCAN, U_PID="10"), "active")
        venv = self.base / "venv"
        (venv / "Scripts").mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("fixture")
        chain = (
            "$processes[1].ProcessId=8;"
            "$processes[0] | Add-Member ExecutablePath 'C:\\Python\\python.exe';"
            "$processes += [pscustomobject]@{ProcessId=9;ParentProcessId=8;Name='python.exe';"
            "ExecutablePath=$env:U_VENV;CommandLine=$processes[0].CommandLine;CreationDate=$stamp};"
        )
        # The known py -> venv redirector -> real interpreter chain is idle.
        self.assertEqual(U.powershell(fixture + chain + U.PROCESS_SCAN, U_PID="10",
                                      U_VENV=str(venv / "Scripts" / "python.exe")), "idle")
        self.assertEqual(U.powershell(fixture + chain + unrelated + U.PROCESS_SCAN, U_PID="10",
                                      U_VENV=str(venv / "Scripts" / "python.exe")), "active")

    def test_lf_persisted_snapshot_accepts_crlf_only_change(self) -> None:
        roots = U.destinations(self.home)
        roots[0].mkdir(parents=True)
        path = roots[0] / "AGENTS.md"
        managed = [[0, "AGENTS.md"]]
        lf = b"one\ntwo\n"
        prior = hashlib.sha256(b"0:AGENTS.md\0.\0file\0" + hashlib.sha256(lf).digest()).hexdigest()
        snapshot = self.base / "snapshot.json"
        snapshot.write_text(json.dumps({"managed": managed, "fingerprint": prior}), encoding="utf-8")
        path.write_bytes(b"one\r\ntwO\r\n")
        command = [sys.executable, "-B", str(ROOT / "scripts" / "install.py"), "--force",
                   *map(str, U.installer_args(roots)), "--expect-managed-snapshot", str(snapshot)]
        refused = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertEqual(path.read_bytes(), b"one\r\ntwO\r\n")
        path.write_bytes(b"one\r\ntwo\r\n")
        accepted = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(path.read_bytes(), (ROOT / "AGENTS.md").read_bytes())

    def test_idle_detection_stale_pause_active_running_and_lock(self) -> None:
        root = self.base / "sessions"
        task = root / "fixture"
        task.mkdir(parents=True)
        route = task / "route.json"
        old = time.time() - U.GRACE_SECONDS - 10
        for status, stamp, expected in (
            ("prepared", old, False), ("needs-review", old, False),
            ("prepared", time.time(), True), ("running", old, True),
            ("completed", time.time(), False),
        ):
            with self.subTest(status=status, stamp=stamp):
                route.write_text(json.dumps({"status": status}), encoding="utf-8")
                os.utime(route, (stamp, stamp))
                self.assertEqual(U.session_busy(root, time.time()), expected)
        guard = task / ".0xsdlc.guard"
        with U.updater_lock(guard):
            self.assertTrue(U.session_busy(root, time.time()))
        self.assertFalse(U.session_busy(root, time.time()))
        with U.updater_lock(self.base / "update.guard"):
            with self.assertRaises(U.Deferred):
                with U.updater_lock(self.base / "update.guard"):
                    self.fail("concurrent update lock admitted")

    def test_idle_scan_limits_and_process_defer(self) -> None:
        updater = U.Updater(self.home, process_probe=lambda: True)
        with self.assertRaisesRegex(U.Deferred, "process"):
            updater.require_idle()
        updater.process_probe = lambda: False
        project = self.base / "project"
        project.mkdir()
        session = project / ".agents" / "0xSDLC" / "sessions" / "task"
        session.mkdir(parents=True)
        (session / "route.json").write_text('{"status":"running"}', encoding="utf-8")
        with patch.object(updater, "configured_roots", return_value=([project], [])):
            with self.assertRaisesRegex(U.Deferred, "active"):
                updater.require_idle()
        with patch.object(U, "MAX_SCAN_DIRS", 0):
            with self.assertRaisesRegex(U.Deferred, "safety limit"):
                list(U.project_session_roots([project], time.monotonic() + 1))

    def test_production_repo_and_env_are_not_overrideable(self) -> None:
        with patch.dict(os.environ, {"SDLC_UPDATER_REPO": "https://example.invalid/repo",
                                    "GIT_CONFIG_COUNT": "9", "GH_TOKEN": "synthetic",
                                    "PYTHONPATH": "synthetic"}):
            updater = U.Updater(self.home)
            self.assertEqual(updater.repo, U.REPO)
            env = U.clean_env()
            for key in ("SDLC_UPDATER_REPO", "GIT_CONFIG_COUNT", "GH_TOKEN", "PYTHONPATH"):
                self.assertNotIn(key, env)
            self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        with patch.dict(os.environ, {"CODEX_HOME": "synthetic"}):
            with self.assertRaisesRegex(U.Deferred, "custom install destination"):
                updater.update()

    def test_scheduler_definition_is_hourly_interactive_no_timeout(self) -> None:
        updater = U.Updater(self.home)
        with patch.object(U, "powershell", return_value="ok") as ps:
            updater.register()
        command = ps.call_args.args[0]
        self.assertIn("New-TimeSpan -Hours 1", command)
        self.assertIn("-MultipleInstances IgnoreNew", command)
        self.assertIn("$s.AllowHardTerminate=$false", command)
        self.assertIn("-ExecutionTimeLimit (New-TimeSpan -Seconds 0)", command)
        self.assertIn("-LogonType Interactive -RunLevel Limited", command)
        self.assertIn("Task verification failed", command)
        self.assertEqual(ps.call_args.kwargs["U_TASK"], U.TASK)

    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_local_upstream_success_failure_drift_and_offline(self) -> None:
        source = self.base / "source"
        source.mkdir()
        scripts = source / "scripts"
        scripts.mkdir()
        tests = source / "tests"
        tests.mkdir()
        (scripts / "install.py").write_text(
            'import argparse, pathlib, shutil\n'
            'PUBLISH_PATHS = ["scripts"]\nSKILL_NAMES = ["0xsdlc-agent"]\n'
            'p=argparse.ArgumentParser();p.add_argument("--force",action="store_true");p.add_argument("--expect-managed-snapshot")\n'
            'for flag in ("agents-dir","codex-skills-dir","claude-skills-dir","cursor-skills-dir","portable-skills-dir"):\n'
            ' p.add_argument("--"+flag,type=pathlib.Path,required=True)\n'
            'a=p.parse_args(); target=a.agents_dir/"scripts";target.mkdir(parents=True,exist_ok=True)\n'
            'shutil.copytree(pathlib.Path(__file__).parent,target,dirs_exist_ok=True,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))\n'
            'for root in (a.claude_skills_dir,a.portable_skills_dir):\n'
            ' d=root/"0xsdlc-agent";d.mkdir(parents=True,exist_ok=True);(d/"SKILL.md").write_text("fixture")\n',
            encoding="utf-8")
        (scripts / "validate_harness.py").write_text("print('fixture validated')\n", encoding="utf-8")
        (tests / "test_smoke.py").write_text("import unittest\nclass T(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n", encoding="utf-8")
        def git(*args):
            return subprocess.run(["git", *args], cwd=source, capture_output=True, text=True, check=True).stdout.strip()
        def commit(message):
            git("add", ".")
            git("-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
                "-c", "commit.gpgSign=false", "commit", "--no-verify", "-m", message)
            return git("rev-parse", "HEAD")
        git("init", "-b", "main")
        first = commit("fixture")
        updater = U.Updater(self.home, source.as_uri(), process_probe=lambda: False)
        with patch.object(updater, "configured_roots", return_value=([], [])):
            custom = updater.roots[0] / "scripts" / "custom.txt"
            custom.parent.mkdir(parents=True)
            custom.write_text("preserve")
            self.assertEqual(updater.try_update(), 0)
            self.assertEqual(updater.read_state(), {})
            self.assertEqual(custom.read_text(), "preserve")
            custom.unlink()
            custom.parent.rmdir()
            crlf_source = self.base / "crlf"
            subprocess.run(["git", "-c", "core.autocrlf=true", "clone", str(source), str(crlf_source)],
                           capture_output=True, check=True)
            self.assertIn(b"\r\n", (crlf_source / "scripts" / "install.py").read_bytes())
            subprocess.run([sys.executable, "-B", str(crlf_source / "scripts" / "install.py"), "--force",
                            *map(str, U.installer_args(updater.roots))], cwd=crlf_source, check=True)
            self.assertEqual(updater.try_update(), 0)
            state = updater.read_state()
            self.assertEqual(state["commit"], first)
            self.assertEqual(U.install_fingerprint(updater.roots, state["managed"], allow_missing=True),
                             state["fingerprint"])
            installed = updater.roots[0] / "scripts" / "validate_harness.py"
            prior = installed.read_bytes()
            marker = updater.roots[0] / "sessions" / "keep.txt"
            marker.parent.mkdir(); marker.write_text("keep", encoding="utf-8")
            self.assertEqual(updater.try_update(), 0)
            (tests / "test_smoke.py").write_text("import unittest\nclass T(unittest.TestCase):\n def test_ok(self): self.fail('fixture')\n", encoding="utf-8")
            (scripts / "validate_harness.py").write_text("print('new fixture')\n", encoding="utf-8")
            commit("failure")
            self.assertEqual(updater.try_update(), 1)
            self.assertEqual(updater.read_state(), state)
            self.assertEqual(installed.read_bytes(), prior)
            (tests / "test_smoke.py").write_text("import unittest\nclass T(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n", encoding="utf-8")
            latest = commit("repair fixture")
            installed.write_text("local customization", encoding="utf-8")
            self.assertEqual(updater.try_update(), 0)
            self.assertEqual(updater.read_state(), state)
            self.assertEqual(installed.read_text(encoding="utf-8"), "local customization")
            # A later deliberate manual install of the recorded revision uses CRLF too.
            subprocess.run([sys.executable, "-B", str(crlf_source / "scripts" / "install.py"), "--force",
                            *map(str, U.installer_args(updater.roots))], cwd=crlf_source, check=True)
            self.assertEqual(updater.try_update(), 0)
            self.assertEqual(updater.read_state()["commit"], latest)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
            self.assertNotEqual(installed.read_bytes(), prior)
            with patch.object(updater, "fetch", side_effect=RuntimeError("offline fixture")):
                self.assertEqual(updater.try_update(), 1)
            self.assertEqual(updater.read_state()["commit"], latest)
            recovery = updater.roots[0] / ".0xsdlc-stage-interrupted"
            recovery.mkdir()
            (recovery / "backup").write_text("recoverable")
            self.assertEqual(updater.try_update(), 0)
            self.assertEqual(updater.read_state()["commit"], latest)
            self.assertEqual((recovery / "backup").read_text(), "recoverable")
            (recovery / "backup").unlink()
            recovery.rmdir()
            (updater.clone / "unexpected.txt").write_text("keep", encoding="utf-8")
            self.assertEqual(updater.try_update(), 0)
            self.assertTrue((updater.clone / "unexpected.txt").is_file())
            self.assertEqual(updater.read_state()["commit"], latest)


if __name__ == "__main__":
    unittest.main()
