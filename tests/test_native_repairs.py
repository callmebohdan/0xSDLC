"""Native in-session repair continuation, scope and budget regressions."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "0xSDLC.py"
sys.path.insert(0, str(ROOT / "scripts"))
from sdlc_core.repair import reserve_repair


class NativeRepairTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.env = {**os.environ, "0XSDLC_AGENTS_HOME": str(self.base / "runtime")}
        self.env.pop("0XSDLC_SESSIONS_ROOT", None)

    def cli(self, *args: str, expected: int = 0) -> subprocess.CompletedProcess[str]:
        result = subprocess.run([sys.executable, str(CLI), *args], cwd=self.workspace, env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, expected, f"{args} {result.stderr} {result.stdout}")
        return result

    def prepare(self, *extra: str) -> None:
        self.cli("autopilot", "change synthetic fixture", "--native", *extra)
        tasks = (self.workspace / ".agents" / "0xSDLC" / "sessions").iterdir()
        self.task = max(tasks, key=lambda path: path.stat().st_mtime_ns)

    def route(self) -> dict:
        return json.loads((self.task / "route.json").read_text(encoding="utf-8"))

    def open(self, phase: str) -> dict:
        return json.loads(self.cli("native", "open", self.task.name, phase).stdout)

    def finish(self, phase: str, fields: str = "status: ready", outcome: str = "succeeded",
               opened: dict | None = None) -> tuple[dict, str]:
        opened = opened or self.open(phase)
        schema = "0.4" if phase in {"test", "verify"} else "0.2"
        if schema == "0.4":
            fields += "\nevidence_source: manual\nevidence_reason: Synthetic fixture observation"
            if phase == "verify" and "acceptance_status: not-required" in fields:
                fields += "\nacceptance_reason: Objective fixture"
        report = f'---\nschema_version: "{schema}"\ntask_id: "{self.task.name}"\nphase: {phase}\n{fields}\n---\n'
        Path(opened["artifact"]).write_text(report, encoding="utf-8")
        self.cli("native", "close", self.task.name, opened["attempt_id"], "--outcome", outcome)
        return opened, report

    def implement(self) -> None:
        self.prepare("--kind", "small")
        for phase in ("audit", "plan", "implement"):
            self.finish(phase)

    def finish_test_pass(self) -> tuple[dict, str]:
        return self.finish("test", 'status: ready\ntest_outcome: pass\nenvironment_blockers: []')

    def finish_test_failure(self, finding: str = "T-001") -> tuple[dict, str]:
        return self.finish("test", f'status: ready\ntest_outcome: fail\nblocking_findings: ["{finding}"]')

    def review_pass(self) -> None:
        self.finish("review", "status: ready\ndecision: approve")

    def verify(self) -> None:
        self.finish("verify", 'status: verified\ncriteria_outcome: pass\nacceptance_status: not-required\nenvironment_blockers: []')

    def repair(self, resolution: str = "Synthetic decision A1: repair the recorded finding within approved fixture scope") -> None:
        self.cli("resume", self.task.name, "--repair", "--resolve-review", resolution, "--decision-actor", "human", "--decision-reference", "Synthetic decision A1")

    def test_review_repair_interrupt_retest_and_review_preserve_same_route(self) -> None:
        self.implement()
        first_test, test_report = self.finish_test_pass()
        first_review, review_report = self.finish("review", 'status: ready\ndecision: fix\nblocking_findings: ["R-001"]')
        self.assertEqual(self.route()["status"], "needs-review")
        self.cli("native", "open", self.task.name, "fix", expected=2)
        self.cli("resume", self.task.name, "--repair", expected=2)
        self.cli("resume", self.task.name, "--repair", "--resolve-review", "yes", expected=2)
        self.repair()
        route = self.route()
        self.assertEqual(route["active_repair"]["phase"], "fix")
        self.assertEqual(route["active_repair"]["source_attempt_id"], first_review["attempt_id"])
        self.assertEqual(route["active_repair"]["findings"], ["R-001"])
        self.assertFalse(route["active_repair"]["identity_verified"])
        provenance = route["active_repair"]["decision_provenance"]
        self.assertEqual(provenance["claimed_actor"], "human")
        self.assertEqual(provenance["reference"], "Synthetic decision A1")
        self.assertFalse(provenance["identity_verified"])
        self.assertFalse(provenance["reference_verified"])
        self.assertEqual(route["phase_states"]["test"]["status"], "pending")
        self.assertIn("repair=1:fix", self.cli("status").stdout)
        self.cli("native", "open", self.task.name, "review", expected=2)
        interrupted = self.open("fix")
        self.cli("native", "interrupt", self.task.name, interrupted["attempt_id"])
        self.assertEqual(self.route()["active_repair"]["number"], 1)
        self.finish("fix")
        self.cli("native", "open", self.task.name, "review", expected=2)
        self.finish_test_pass()
        self.review_pass()
        self.assertNotIn("active_repair", self.route())
        self.assertNotEqual(self.route()["status"], "completed")
        self.verify()
        route = self.route()
        self.assertEqual(route["status"], "completed")
        self.assertEqual(route["fix_attempts"], 1)
        self.assertEqual(route["finding_attempts"], {"R-001": 1})
        self.assertEqual(route["phase_states"]["fix"]["attempts"], 2)
        self.assertEqual(route["phase_states"]["fix"]["attempt_history"][0]["outcome"], "interrupted")
        self.assertEqual(route["completed_phases"], ["audit", "plan", "implement", "test", "review", "verify"])
        self.assertEqual(Path(first_test["artifact"]).read_text(encoding="utf-8"), test_report)
        self.assertEqual(Path(first_review["artifact"]).read_text(encoding="utf-8"), review_report)
        self.assertEqual(route["phase_states"]["test"]["attempts"], 2)
        self.assertEqual(route["phase_states"]["review"]["attempts"], 2)

    def test_repeated_test_product_finding_stops_after_two_cycles(self) -> None:
        self.implement()
        first, first_report = self.finish_test_failure()
        for number in (1, 2):
            self.repair(f"Synthetic decision A{number}: address T-001 within fixture scope")
            self.finish("fix")
            self.finish_test_failure()
            route = self.route()
            self.assertEqual(route["status"], "needs-review")
            self.assertNotIn("active_repair", route)
            self.assertEqual(route["fix_attempts"], number)
        result = self.cli("resume", self.task.name, "--repair", "--resolve-review", "Synthetic A3 retry scope T-001", expected=2)
        self.assertIn("fix limit reached", result.stderr)
        route = self.route()
        self.assertEqual(route["fix_attempts"], 2)
        self.assertEqual(route["finding_attempts"]["T-001"], 2)
        self.assertEqual(route["status"], "needs-review")
        self.assertNotIn("active_repair", route)
        self.assertEqual(Path(first["artifact"]).read_text(encoding="utf-8"), first_report)
        self.cli("native", "open", self.task.name, "verify", expected=2)
        # Human-directed evidence reassessment is still allowed, but it does not
        # reset the repair budget or admit a fix phase outside a reservation.
        self.cli("resume", self.task.name, "--resolve-review", "Synthetic decision A4: reconsider criterion without editing")
        self.assertEqual(self.route()["fix_attempts"], 2)
        self.cli("native", "open", self.task.name, "fix", expected=2)

    def test_environment_blocker_inside_repair_cannot_be_bypassed(self) -> None:
        self.implement()
        self.finish_test_failure()
        self.repair()
        self.finish("fix")
        self.finish("test", 'status: blocked\ntest_outcome: needs-review\nenvironment_blockers: ["ENV-001"]', outcome="blocked")
        route = self.route()
        self.assertEqual(route["active_repair"]["phase"], "test")
        self.assertEqual(route["environment_retry"]["blockers"], ["ENV-001"])
        self.cli("native", "open", self.task.name, "test", expected=2)
        self.cli("resume", self.task.name, "--repair", "--resolve-review", "Synthetic scope", expected=2)
        self.cli("resume", self.task.name, "--retry-environment", "Capability probe A2 now passes")
        self.finish_test_pass()
        self.review_pass()
        self.verify()
        self.assertEqual(self.route()["status"], "completed")
        self.assertEqual(self.route()["fix_attempts"], 1)
        self.assertNotIn("environment_retry", self.route())

    def test_read_only_and_standalone_routes_do_not_admit_repair(self) -> None:
        self.prepare("--mode", "diagnose")
        self.finish("audit")
        self.finish_test_failure()
        self.cli("resume", self.task.name, "--repair", "--resolve-review", "Synthetic decision A1: fix fixture", expected=2)
        self.assertNotIn("fix", self.route()["phase_states"])
        self.prepare("--phase", "test")
        self.finish_test_failure()
        self.cli("resume", self.task.name, "--repair", "--resolve-review", "Synthetic decision A1: fix fixture", expected=2)
        self.assertNotIn("fix", self.route()["phase_states"])

    def test_high_risk_route_cannot_bypass_original_approval(self) -> None:
        self.prepare("--kind", "high-risk")
        for phase in ("specify", "audit", "design", "plan"):
            self.finish(phase)
        self.assertEqual(self.route()["status"], "needs-approval")
        self.cli("resume", self.task.name, "--repair", "--resolve-review", "Synthetic decision: fix fixture", expected=2)
        self.cli("native", "open", self.task.name, "implement", expected=2)
        self.cli("resume", self.task.name, "--approve", "Synthetic decision A1: approve fixture scope")
        self.finish("implement")
        self.finish_test_failure()
        self.repair("Synthetic decision A2: repair T-001 within A1 approved fixture scope")
        self.assertEqual(self.route()["phase_states"]["approval"]["status"], "succeeded")
        self.assertEqual(self.route()["active_repair"]["phase"], "fix")

    def test_shared_overall_repair_budget_capped_at_four(self) -> None:
        route = {"phase_states": {}, "events": []}
        for number in range(4):
            self.assertTrue(reserve_repair(route, "test", [f"F-{number}"]))
            del route["active_repair"]
        self.assertFalse(reserve_repair(route, "review", ["NEW-FINDING"]))
        self.assertEqual(route["fix_attempts"], 4)
        self.assertEqual(route["status"], "needs-review")
        self.assertNotIn("active_repair", route)
        self.assertIn("fix limit reached", route["blocked_reason"])


if __name__ == "__main__":
    unittest.main()
