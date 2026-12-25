"""Completed native follow-up regressions and original reproduction."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "0xSDLC.py"


class CompletedFollowupReproduction(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.env = {**os.environ, "0XSDLC_AGENTS_HOME": str(self.base / "runtime")}
        self.env.pop("0XSDLC_SESSIONS_ROOT", None)

    def cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(CLI), *args], cwd=self.workspace, env=self.env,
                              capture_output=True, text=True, timeout=30)

    def success(self, *args: str) -> str:
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def completed_fixture(self, *extra: str) -> Path:
        self.success("autopilot", "change synthetic fixture", "--native", "--kind", "small", *extra)
        task = next((self.workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
        phases = {
            "audit": "status: ready",
            "plan": "status: ready",
            "implement": "status: ready",
            "test": "status: ready\ntest_outcome: pass\nenvironment_blockers: []",
            "review": "status: ready\ndecision: approve",
            "verify": "status: verified\ncriteria_outcome: pass\nacceptance_status: not-required\nenvironment_blockers: []",
        }
        if "--quality-control" in extra:
            phases["quality-control"] = "status: ready"
            phases["verify"] = phases.pop("verify")
        for phase, fields in phases.items():
            opened = json.loads(self.success("native", "open", task.name, phase))
            schema = "0.4" if phase in {"test", "verify"} else "0.2"
            if schema == "0.4":
                fields += "\nevidence_source: manual\nevidence_reason: Synthetic fixture observation"
                if phase == "verify":
                    fields += "\nacceptance_reason: Objective fixture"
            Path(opened["artifact"]).write_text(
                f'---\nschema_version: "{schema}"\ntask_id: "{task.name}"\nphase: {phase}\n{fields}\n---\n',
                encoding="utf-8",
            )
            self.success("native", "close", task.name, opened["attempt_id"], "--outcome", "succeeded")
        return task

    def test_completed_route_can_reopen_for_declared_verify_only_followup(self) -> None:
        task = self.completed_fixture()
        before = json.loads((task / "route.json").read_text(encoding="utf-8"))
        self.assertEqual(before["status"], "completed")
        # Positive baseline observation: current continuation entry points cannot reopen.
        cases = [
            ("native", "open", task.name, "verify"),
            ("resume", task.name, "--repair", "--resolve-review", "Synthetic defect decision"),
            ("resume", task.name, "--resolve-review", "Synthetic evidence decision"),
        ]
        for args in cases:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 2, result.stderr)
            print(f"Existing entry point refused: {' '.join(args[:2])}: {result.stderr.strip()}")
        self.assertEqual(json.loads((task / "route.json").read_text(encoding="utf-8")), before)
        reopened = self.cli("resume", task.name, "--follow-up", "verify",
                            "--finding", "F-001", "--reason", "Separate evidence now available",
                            "--decision-reference", "Synthetic decision A1")
        self.assertEqual(reopened.returncode, 0, reopened.stderr)
        after = json.loads((task / "route.json").read_text(encoding="utf-8"))
        self.assertNotEqual(after["status"], "completed")
        self.assertNotIn("verification", after)
        self.assertEqual(after["follow_ups"][0]["previous_completion"]["completed_at"], before["completed_at"])


    def route(self, task: Path) -> dict:
        return json.loads((task / "route.json").read_text(encoding="utf-8"))

    def finish(self, task: Path, phase: str, fields: str | None = None, opened: dict | None = None, version: str | None = None) -> Path:
        if fields is None:
            fields = {
                "test": "status: ready\ntest_outcome: pass\nenvironment_blockers: []",
                "review": "status: ready\ndecision: approve",
                "verify": "status: verified\ncriteria_outcome: pass\nacceptance_status: not-required\nenvironment_blockers: []",
            }.get(phase, "status: ready")
        opened = opened or json.loads(self.success("native", "open", task.name, phase))
        schema = version or ("0.4" if phase in {"test", "verify"} else "0.2")
        if schema == "0.4" and version is None:
            fields += "\nevidence_source: manual\nevidence_reason: Synthetic fixture observation"
            if phase == "verify" and "acceptance_status: not-required" in fields:
                fields += "\nacceptance_reason: Objective fixture"
        report = Path(opened["artifact"])
        report.write_text(f'---\nschema_version: "{schema}"\ntask_id: "{task.name}"\nphase: {phase}\n{fields}\n---\n',
                          encoding="utf-8")
        self.success("native", "close", task.name, opened["attempt_id"], "--outcome", "succeeded")
        return report

    def reopen(self, task: Path, kind: str = "repair", finding: str = "F-001") -> None:
        self.success("resume", task.name, "--follow-up", kind, "--finding", finding,
                     "--reason", "Synthetic same-scope follow-up", "--decision-reference", "Synthetic A1",
                     "--decision-actor", "human")

    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_verify_followups_reuse_fresh_test_check_without_rewriting_history(self) -> None:
        (self.workspace / ".gitignore").write_text(".agents/\n", encoding="utf-8")
        for args in (("init",), ("add", ".gitignore"),
                     ("-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
                      "-c", "commit.gpgSign=false", "commit", "--no-verify", "-m", "fixture")):
            result = subprocess.run(["git", *args], cwd=self.workspace, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.success("autopilot", "change synthetic fixture", "--native", "--kind", "small")
        task = next((self.workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
        for phase in ("audit", "plan", "implement"):
            self.finish(task, phase)
        opened = json.loads(self.success("native", "open", task.name, "test"))
        self.success("native", "check", task.name, opened["attempt_id"], "--", sys.executable, "-c", "pass")
        journal = next((task / "checks").glob("*.json"))
        cid = journal.stem
        journal_before = journal.read_bytes()
        self.finish(task, "test", f"status: ready\ntest_outcome: pass\nevidence_source: checks\ncheck_ids: [{cid}]", opened, "0.4")
        self.finish(task, "review")
        fields = f"status: verified\ncriteria_outcome: pass\nacceptance_status: not-required\nacceptance_reason: Objective fixture\nevidence_source: checks\ncheck_ids: [{cid}]"
        self.finish(task, "verify", fields, version="0.4")
        before = self.route(task)
        for n in range(2):
            self.reopen(task, "verify", f"E-00{n+1}")
            opened = json.loads(self.success("native", "open", task.name, "verify"))
            self.success("native", "interrupt", task.name, opened["attempt_id"])
            self.assertIn("verify: checks not closed (interrupted)", self.success("status"))
            self.finish(task, "verify", fields, version="0.4")
            self.assertIn("verify: no recorded checks; 1 cited (1 reused, 0 freshness unknown)", self.success("status"))
        after = self.route(task)
        previous = before["phase_states"]["verify"]["attempt_history"]
        self.assertEqual(after["phase_states"]["verify"]["attempt_history"][:len(previous)], previous)
        self.assertEqual(after["phase_states"]["test"]["attempt_history"], before["phase_states"]["test"]["attempt_history"])
        self.assertEqual(journal.read_bytes(), journal_before)

    def test_repair_followup_retests_reviews_qc_and_verifies_same_task(self) -> None:
        task = self.completed_fixture("--quality-control")
        before = self.route(task)
        prior_reports = {artifact: (task / artifact).read_bytes()
                         for state in before["phase_states"].values()
                         for attempt in state.get("attempt_history", []) for artifact in attempt["artifacts"]}
        self.reopen(task)
        reopened = self.route(task)
        self.assertEqual(reopened["current_phase"], "fix")
        self.assertNotIn("completed_at", reopened)
        self.assertNotIn("verification", reopened)
        self.assertEqual(reopened["active_repair"]["source_phase"], "verify")
        self.assertEqual(reopened["follow_ups"][0]["previous_completion"]["verification"], before["verification"])
        self.assertFalse(reopened["follow_ups"][0]["decision_provenance"]["identity_verified"])
        self.assertEqual(self.cli("native", "open", task.name, "verify").returncode, 2)
        self.assertIn("follow-up=1:repair (open)", self.success("status"))
        self.finish(task, "fix")
        self.finish(task, "test")
        self.finish(task, "review")
        self.assertEqual(self.cli("native", "open", task.name, "verify").returncode, 2)
        self.finish(task, "quality-control")
        verified = self.finish(task, "verify")
        after = self.route(task)
        self.assertEqual(after["status"], "completed")
        self.assertTrue(after["follow_ups"][0]["closed"])
        self.assertEqual(after["follow_ups"][0]["previous_completion"]["completed_at"], before["completed_at"])
        self.assertEqual(after["fix_attempts"], 1)
        self.assertNotIn("active_repair", after)
        self.assertNotEqual(verified.name, before["verification"]["artifact"])
        for name, data in prior_reports.items():
            self.assertEqual((task / name).read_bytes(), data)
        for phase, state in before["phase_states"].items():
            previous = state.get("attempt_history", [])
            self.assertEqual(after["phase_states"][phase].get("attempt_history", [])[:len(previous)], previous)

    def test_verify_only_recovery_and_second_followup_keep_original_snapshot(self) -> None:
        task = self.completed_fixture()
        first = self.route(task)
        self.reopen(task, "verify")
        self.assertEqual(self.cli("native", "open", task.name, "fix").returncode, 2)
        self.assertEqual(self.cli("native", "open", task.name, "test").returncode, 2)
        self.assertEqual(self.cli("resume", task.name, "--follow-up", "verify", "--finding", "F-OTHER",
                                  "--reason", "duplicate", "--decision-reference", "A2").returncode, 2)
        opened = json.loads(self.success("native", "open", task.name, "verify"))
        self.success("native", "interrupt", task.name, opened["attempt_id"])
        self.assertFalse(self.route(task)["follow_ups"][0]["closed"])
        self.finish(task, "verify")
        second = self.route(task)
        entry = second["follow_ups"][0]
        self.reopen(task, "verify", "E-002")
        third_open = self.route(task)
        self.assertEqual(third_open["follow_ups"][0], entry)
        self.assertEqual(third_open["follow_ups"][1]["previous_completion"]["verification"], second["verification"])
        self.assertEqual(third_open["follow_ups"][1]["previous_completion"]["completed_at"], second["completed_at"])
        self.finish(task, "verify")
        third = self.route(task)
        self.assertEqual(third["status"], "completed")
        self.assertTrue(all(entry["closed"] for entry in third["follow_ups"]))
        self.assertEqual(third["follow_ups"][0]["previous_completion"]["verification"], first["verification"])
        self.assertEqual(third.get("fix_attempts", 0), 0)
        self.assertEqual(third["phase_states"]["test"]["attempts"], first["phase_states"]["test"]["attempts"])
        reports = [a for attempt in third["phase_states"]["verify"]["attempt_history"] for a in attempt["artifacts"]]
        self.assertEqual(len(reports), len(set(reports)))

    def test_followup_failed_test_and_budget_exhaustion_are_not_verified(self) -> None:
        task = self.completed_fixture()
        self.reopen(task)
        for cycle in (1, 2):
            self.finish(task, "fix")
            self.finish(task, "test", 'status: ready\ntest_outcome: fail\nblocking_findings: ["F-001"]')
            route = self.route(task)
            self.assertEqual(route["status"], "needs-review")
            self.assertFalse(route["follow_ups"][0]["closed"])
            self.assertNotIn("verification", route)
            self.assertNotIn("active_repair", route)
            if cycle == 1:
                self.success("resume", task.name, "--repair", "--resolve-review", "Synthetic decision A2: repair F-001 within scope")
        denied = self.cli("resume", task.name, "--repair", "--resolve-review", "Synthetic A3: same-scope repair")
        self.assertEqual(denied.returncode, 2)
        self.assertIn("fix limit reached", denied.stderr)
        self.assertEqual(self.route(task)["fix_attempts"], 2)
        self.assertNotIn("completed_at", self.route(task))
        self.assertIn("follow-up=1:repair (open)", self.success("status"))

    def test_followup_environment_gate_still_requires_changed_evidence(self) -> None:
        task = self.completed_fixture()
        self.reopen(task)
        self.finish(task, "fix")
        self.finish(task, "test", 'status: blocked\ntest_outcome: needs-review\nenvironment_blockers: ["ENV-001"]')
        self.assertEqual(self.route(task)["active_repair"]["phase"], "test")
        self.assertEqual(self.cli("native", "open", task.name, "test").returncode, 2)
        self.success("resume", task.name, "--retry-environment", "Synthetic new capability evidence A1")
        self.finish(task, "test")
        self.finish(task, "review")
        self.finish(task, "verify")
        self.assertEqual(self.route(task)["status"], "completed")
        self.assertNotIn("environment_retry", self.route(task))

    def test_legacy_completed_without_verification_or_history_can_reopen(self) -> None:
        task = self.completed_fixture()
        legacy = self.route(task)
        legacy["schema_version"] = "0.5"
        legacy.pop("verification")
        state = legacy["phase_states"]["verify"]
        state.pop("attempt_history")
        state.pop("attempt_id")
        old_finished = state["finished_at"]
        (task / "route.json").write_text(json.dumps(legacy), encoding="utf-8")
        self.reopen(task)
        route = self.route(task)
        self.assertEqual(route["schema_version"], "0.6")
        snapshot = route["follow_ups"][0]["previous_completion"]
        self.assertIsNone(snapshot["verification"])
        self.assertIsNone(snapshot["verification_attempt_id"])
        self.assertEqual(snapshot["legacy_phase_results"]["verify"]["finished_at"], old_finished)
        self.assertIsNone(route["active_repair"]["source_attempt_id"])
        self.finish(task, "fix")
        self.finish(task, "test")
        self.finish(task, "review")
        report = self.finish(task, "verify")
        self.assertNotEqual(report.name, "verification.md")
        self.assertEqual(self.route(task)["status"], "completed")

    def test_missing_metadata_new_scope_and_parent_link(self) -> None:
        task = self.completed_fixture()
        original = (task / "route.json").read_bytes()
        for suffix in (
            ("--finding", "F-001", "--reason", "why"),
            ("--finding", "F-001", "--decision-reference", "A1"),
            ("--reason", "why", "--decision-reference", "A1"),
            ("--finding", "F-001", "--finding", "F-001", "--reason", "why", "--decision-reference", "A1"),
            ("--finding", "bad id", "--reason", "why", "--decision-reference", "A1"),
        ):
            self.assertEqual(self.cli("resume", task.name, "--follow-up", "repair", *suffix).returncode, 2)
            self.assertEqual((task / "route.json").read_bytes(), original)
        result = self.cli("resume", task.name, "--follow-up", "new-scope")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--parent-task", result.stderr)
        self.assertEqual((task / "route.json").read_bytes(), original)
        self.assertEqual(self.cli("autopilot", "new work", "--native", "--parent-task", "missing-task").returncode, 2)
        self.success("autopilot", "new work", "--native", "--parent-task", task.name)
        tasks = list(task.parent.iterdir())
        child = next(path for path in tasks if path != task)
        self.assertEqual(self.route(child)["parent_task_id"], task.name)
        self.assertIn("parent=" + task.name, self.success("status"))
        self.assertEqual((task / "route.json").read_bytes(), original)

    def test_refuses_read_only_standalone_retrospective_and_unsatisfied_approval(self) -> None:
        task = self.completed_fixture()
        original = self.route(task)
        variants = [
            {"mode": "diagnose"}, {"standalone_phase": True}, {"provenance": "retrospective"},
            {"execution": "adapter"}, {"classification": "high-risk"},
        ]
        for changes in variants:
            altered = {**original, **changes}
            if changes.get("mode") == "diagnose":
                altered["phases"] = ["audit", "test", "review", "verify"]
            text = json.dumps(altered)
            (task / "route.json").write_text(text, encoding="utf-8")
            result = self.cli("resume", task.name, "--follow-up", "verify", "--finding", "F-001",
                              "--reason", "Synthetic follow-up", "--decision-reference", "Synthetic A1")
            self.assertEqual(result.returncode, 2, changes)
            self.assertEqual((task / "route.json").read_text(encoding="utf-8"), text)
        (task / "route.json").write_text(json.dumps({**original, "fix_attempts": 4}), encoding="utf-8")
        before = (task / "route.json").read_bytes()
        result = self.cli("resume", task.name, "--follow-up", "repair", "--finding", "F-001",
                          "--reason", "Synthetic follow-up", "--decision-reference", "Synthetic A1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("fix limit reached", result.stderr)
        self.assertEqual((task / "route.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
