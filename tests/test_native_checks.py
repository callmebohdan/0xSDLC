"""Native check journals capture execution instead of inferring it from phases."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "0xSDLC.py"
sys.path.insert(0, str(ROOT / "scripts"))
from sdlc_core.checks import worktree_fingerprint


class NativeCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.env = {**os.environ, "0XSDLC_AGENTS_HOME": str(self.base / "runtime")}
        self.env.pop("0XSDLC_SESSIONS_ROOT", None)
        prepared = self.run_cli("autopilot", "run synthetic checks", "--native", "--phase", "test")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        self.task = next((self.workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
        opened = self.run_cli("native", "open", self.task.name, "test")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        self.attempt = json.loads(opened.stdout)["attempt_id"]

    def run_cli(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(CLI), *argv], cwd=self.workspace,
                              env=self.env, capture_output=True, text=True, timeout=30)

    def run_check(self, *argv: str, options: tuple[str, ...] = ()) -> subprocess.CompletedProcess[str]:
        return self.run_cli("native", "check", *options, self.task.name, self.attempt, "--", *argv)

    def records(self) -> list[dict]:
        return [json.loads(path.read_text(encoding="utf-8")) for path in (self.task / "checks").glob("*.json")]

    def close_report(self, fields: str, version: str = "0.4") -> subprocess.CompletedProcess[str]:
        (self.task / "test-report.md").write_text(
            f'---\nschema_version: "{version}"\ntask_id: "{self.task.name}"\nphase: test\n{fields}\n---\n',
            encoding="utf-8")
        return self.run_cli("native", "close", self.task.name, self.attempt, "--outcome", "succeeded")

    def summary(self) -> dict:
        route = json.loads((self.task / "route.json").read_text(encoding="utf-8"))
        return route["phase_states"]["test"]["attempt_history"][-1]["check_summary"]

    def git_fixture(self) -> None:
        if not shutil.which("git"):
            self.skipTest("Git required")
        (self.workspace / "code.txt").write_text("original", encoding="utf-8")
        (self.workspace / ".gitignore").write_text(".agents/\n", encoding="utf-8")
        for args in (("init",), ("add", "code.txt", ".gitignore"),
                     ("-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
                      "-c", "commit.gpgSign=false", "commit", "--no-verify", "-m", "fixture")):
            result = subprocess.run(["git", *args], cwd=self.workspace, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_failed_then_passed_citation_and_timeout(self) -> None:
        self.git_fixture()
        self.assertEqual(self.run_check(sys.executable, "-c", "raise SystemExit(7)").returncode, 7)
        self.assertEqual(self.run_check(sys.executable, "-c", "import time; time.sleep(10)", options=("--timeout", "0.1")).returncode, 124)
        self.assertEqual(self.run_check(sys.executable, "-c", "pass").returncode, 0)
        records = {item["outcome"]: item for item in self.records()}
        for outcome in ("failed", "timed-out"):
            cid = records[outcome]["check_id"]
            result = self.close_report(f"status: ready\ntest_outcome: pass\nevidence_source: checks\ncheck_ids: [{cid}]")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("failed, unfinished, or stale", result.stderr)
        cid = records["succeeded"]["check_id"]
        result = self.close_report(f"status: ready\ntest_outcome: pass\nevidence_source: checks\ncheck_ids: [{cid}]")
        self.assertEqual(result.returncode, 0, result.stderr)
        counts = self.summary()
        self.assertEqual([counts[k] for k in ("recorded", "succeeded", "failed", "not_completed", "stale", "unknown")], [3, 1, 1, 1, 0, 0])
        status = self.run_cli("status").stdout
        self.assertIn("1 failed, 1 not completed", status)
        self.assertIn("1 cited", status)

    def test_stale_after_edit_and_unknown_or_foreign_citation(self) -> None:
        self.git_fixture()
        self.assertEqual(self.run_check(sys.executable, "-c", "pass").returncode, 0)
        journal = self.records()[0]
        cid = journal["check_id"]
        (self.workspace / "code.txt").write_text("edited", encoding="utf-8")
        for candidate in ("a" * 32, cid):
            result = self.close_report(f"status: ready\ntest_outcome: pass\nevidence_source: checks\ncheck_ids: [{candidate}]")
            self.assertEqual(result.returncode, 2, result.stderr)
        foreign_id = "b" * 32
        foreign = dict(journal, check_id=foreign_id, task_id="another-task", attempt_id="c" * 32)
        (self.task / "checks" / f"{foreign_id}.json").write_text(json.dumps(foreign), encoding="utf-8")
        result = self.close_report(f"status: ready\ntest_outcome: pass\nevidence_source: checks\ncheck_ids: [{foreign_id}]")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.run_check(sys.executable, "-c", "pass").returncode, 0)
        fresh = next(item for item in self.records() if item["check_id"] not in {cid, foreign_id})
        result = self.close_report(f"status: ready\ntest_outcome: pass\nevidence_source: checks\ncheck_ids: [{fresh['check_id']}]")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.summary()["stale"], 1)
        self.assertEqual(self.summary()["recorded"], 2)

    def test_unknown_fingerprint_needs_independent_evidence(self) -> None:
        self.assertEqual(self.run_check(sys.executable, "-c", "pass").returncode, 0)
        cid = self.records()[0]["check_id"]
        base = f"status: ready\ntest_outcome: pass\ncheck_ids: [{cid}]"
        result = self.close_report(base + "\nevidence_source: checks")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("unknown fingerprint", result.stderr)
        result = self.close_report(base + "\nevidence_source: manual")
        self.assertEqual(result.returncode, 2, result.stderr)
        result = self.close_report(base + "\nevidence_source: manual\nevidence_reason: Independent synthetic observation")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.summary()["unknown"], 1)
        self.assertEqual(self.summary()["citation_unknown"], 1)

    def test_interrupted_check_counts_at_close(self) -> None:
        self.assertEqual(self.run_check(sys.executable, "-c", "pass").returncode, 0)
        record = self.records()[0]
        record.update(outcome="running", exit_code=None, finished_at=None, fingerprint_end=None)
        path = self.task / "checks" / f"{record['check_id']}.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        result = self.close_report(f"status: ready\ntest_outcome: pass\nevidence_source: checks\ncheck_ids: [{record['check_id']}]")
        self.assertEqual(result.returncode, 2, result.stderr)
        result = self.close_report("status: ready\ntest_outcome: pass\nevidence_source: external\nevidence_reason: Synthetic external report")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.summary()["not_completed"], 1)
        self.assertEqual(json.loads(path.read_text())["outcome"], "interrupted")

    def test_actual_success_failure_and_repeated_attempts(self) -> None:
        subdir = self.workspace / "subdir"
        subdir.mkdir()
        command = [sys.executable, "-c", "import os; print(os.getcwd())"]
        success = self.run_check(*command, options=("--cwd", "subdir"))
        self.assertEqual(success.returncode, 0, success.stderr)
        self.assertEqual(Path(success.stdout.strip()), subdir)
        failure = self.run_check(sys.executable, "-c", "import sys; sys.exit(7)")
        self.assertEqual(failure.returncode, 7, failure.stderr)
        records = sorted(self.records(), key=lambda check: check["exit_code"])
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["argv"], command)
        self.assertEqual(records[0]["cwd"], str(subdir))
        self.assertEqual([check["outcome"] for check in records], ["succeeded", "failed"])
        self.assertEqual([check["exit_code"] for check in records], [0, 7])
        self.assertNotEqual(records[0]["check_id"], records[1]["check_id"])
        for check in records:
            self.assertEqual(check["attempt_id"], self.attempt)
            self.assertEqual(check["phase"], "test")
            self.assertIsInstance(check["duration_ms"], int)
            self.assertGreaterEqual(check["duration_ms"], 0)
            self.assertIsNotNone(check["started_at"])
            self.assertIsNotNone(check["finished_at"])
            self.assertIsNone(check["fingerprint_start"]["digest"])
            self.assertIsNotNone(check["fingerprint_start"]["reason"])

    def test_timeout_and_failed_start_are_not_exit_statuses(self) -> None:
        timed_out = self.run_check(sys.executable, "-c", "import time; time.sleep(10)", options=("--timeout", "0.1"))
        self.assertEqual(timed_out.returncode, 124, timed_out.stderr)
        missing = self.run_check(str(self.workspace / "not-an-executable-xyz"))
        self.assertEqual(missing.returncode, 127, missing.stderr)
        records = {check["outcome"]: check for check in self.records()}
        self.assertIsNone(records["timed-out"]["exit_code"])
        self.assertGreaterEqual(records["timed-out"]["duration_ms"], 0)
        self.assertEqual(records["timed-out"]["timeout_seconds"], 0.1)
        self.assertIsNone(records["not-started"]["exit_code"])
        self.assertIsNone(records["not-started"]["duration_ms"])

    def test_redaction_preserves_command_execution_without_raw_output(self) -> None:
        synthetic = "synthetic-argument-to-redact"
        result = self.run_check(sys.executable, "-c", "import sys; print(sys.argv[1])", synthetic,
                                options=("--redact-arg", "3"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(synthetic, result.stdout)
        record = self.records()[0]
        self.assertEqual(record["argv"][3], "<redacted>")
        self.assertEqual(record["redacted_argv_indexes"], [3])
        self.assertNotIn(synthetic, json.dumps(record))
        self.assertEqual(len(list((self.task / "checks").iterdir())), 1)

    def test_invalid_attempt_and_options_do_not_launch_checks(self) -> None:
        args = (sys.executable, "-c", "raise SystemExit(99)")
        cases = (
            ("native", "check", self.task.name, "wrong-attempt", "--", *args),
            ("native", "check", "--cwd", "..", self.task.name, self.attempt, "--", *args),
            ("native", "check", "--timeout", "nan", self.task.name, self.attempt, "--", *args),
            ("native", "check", "--redact-arg", "5", self.task.name, self.attempt, "--", *args),
        )
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(self.run_cli(*case).returncode, 2)
        self.assertFalse(self.records())

    def test_interruption_recovers_orphan_without_inventing_result(self) -> None:
        directory = self.task / "checks"
        directory.mkdir()
        path = directory / "orphan.json"
        path.write_text(json.dumps({
            "attempt_id": self.attempt, "outcome": "running", "exit_code": None,
            "finished_at": None, "duration_ms": None,
        }), encoding="utf-8")
        result = self.run_cli("native", "interrupt", self.task.name, self.attempt)
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(record["outcome"], "interrupted")
        self.assertEqual(record["provenance"], "retrospective")
        self.assertIsNone(record["finished_at"])
        self.assertIsNone(record["exit_code"])
        self.assertIsNone(record["duration_ms"])
        self.assertIsNotNone(record["recovered_at"])
        self.assertEqual(self.run_check(sys.executable, "-c", "raise SystemExit(99)").returncode, 2)

    @unittest.skipUnless(shutil.which("git"), "Git is required for fingerprint cases")
    def test_fingerprint_distinguishes_dirty_content_and_excludes_ignored_files(self) -> None:
        def git(*args: str) -> None:
            result = subprocess.run(["git", *args], cwd=self.workspace, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)

        code = self.workspace / "code.txt"
        code.write_text("original", encoding="utf-8")
        (self.workspace / ".gitignore").write_text(".agents/\nignored.txt\n", encoding="utf-8")
        git("init")
        git("add", "code.txt", ".gitignore")
        git("-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
            "-c", "commit.gpgSign=false", "commit", "--no-verify", "-m", "fixture")
        first = worktree_fingerprint(self.workspace, self.task)
        self.assertIsNotNone(first["digest"])
        self.assertIsNotNone(first["commit"])
        (self.workspace / "ignored.txt").write_text("ignored", encoding="utf-8")
        self.assertEqual(first, worktree_fingerprint(self.workspace, self.task))
        code.write_text("modified", encoding="utf-8")
        dirty = worktree_fingerprint(self.workspace, self.task)
        self.assertEqual(first["commit"], dirty["commit"])
        self.assertNotEqual(first["digest"], dirty["digest"])
        (self.workspace / "untracked.txt").write_text("new", encoding="utf-8")
        untracked = worktree_fingerprint(self.workspace, self.task)
        self.assertNotEqual(dirty["digest"], untracked["digest"])
        result = self.run_check(sys.executable, "-c", "from pathlib import Path; Path('code.txt').write_text('changed by check')")
        self.assertEqual(result.returncode, 0, result.stderr)
        record = self.records()[0]
        self.assertEqual(record["fingerprint_start"], untracked)
        self.assertEqual(record["fingerprint_start"]["commit"], record["fingerprint_end"]["commit"])
        self.assertNotEqual(record["fingerprint_start"]["digest"], record["fingerprint_end"]["digest"])
        with patch("sdlc_core.checks.MAX_FINGERPRINT_BYTES", 1):
            unavailable = worktree_fingerprint(self.workspace, self.task)
        self.assertIsNone(unavailable["digest"])
        self.assertIn("limit", unavailable["reason"])


if __name__ == "__main__":
    unittest.main()
