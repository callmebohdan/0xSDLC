"""Native artifact policy must follow original route schema, not migrated projection."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts" / "0xSDLC.py"


class NativeArtifactSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name).resolve()
        self.env = {**os.environ, "0XSDLC_AGENTS_HOME": str(self.workspace / "runtime")}
        self.env.pop("0XSDLC_SESSIONS_ROOT", None)

    def run_cli(self, *args: str, code: int = 0) -> subprocess.CompletedProcess[str]:
        result = subprocess.run([sys.executable, str(CLI), *args], cwd=self.workspace,
                                env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def prepare(self, phase: str | None) -> Path:
        tasks = self.workspace / ".agents" / "0xSDLC" / "sessions"
        before = set(tasks.iterdir()) if tasks.exists() else set()
        options = ("--phase", phase) if phase else ("--kind", "small")
        self.run_cli("autopilot", "synthetic fixture", "--native", *options)
        return next(iter(set(tasks.iterdir()) - before))

    def open_phase(self, task: Path, phase: str) -> dict:
        return json.loads(self.run_cli("native", "open", task.name, phase).stdout)

    def write_report(self, task: Path, opened: dict, phase: str, version: str | None) -> Path:
        fields = ("status: ready\ntest_outcome: pass" if phase == "test" else
                  "status: verified\ncriteria_outcome: pass\nacceptance_status: not-required")
        if version == "0.4":
            fields += "\nevidence_source: manual\nevidence_reason: Synthetic independent observation"
            if phase == "verify":
                fields += "\nacceptance_reason: Objective fixture"
        header = f'schema_version: "{version}"\n' if version else ""
        report = Path(opened["artifact"])
        report.write_text(f"---\n{header}task_id: {task.name}\nphase: {phase}\n{fields}\n---\n",
                          encoding="utf-8")
        return report

    def close(self, task: Path, opened: dict, code: int = 0) -> subprocess.CompletedProcess[str]:
        return self.run_cli("native", "close", task.name, opened["attempt_id"], "--outcome", "succeeded", code=code)

    def test_new_native_test_and_verify_reject_older_artifact_schemas(self) -> None:
        for phase in ("test", "verify"):
            with self.subTest(phase=phase):
                task = self.prepare(phase)
                opened = self.open_phase(task, phase)
                before = (task / "route.json").read_bytes()
                for version in (None, "0.1", "0.2", "0.3"):
                    self.write_report(task, opened, phase, version)
                    result = self.close(task, opened, code=2)
                    self.assertIn("artifact schema 0.4", result.stderr)
                    self.assertEqual((task / "route.json").read_bytes(), before)
                self.write_report(task, opened, phase, "0.4")
                self.close(task, opened)
                self.assertEqual(json.loads((task / "route.json").read_text())["status"], "completed")

    def test_migrated_native_route_can_close_legacy_report_after_reload(self) -> None:
        for source, version in (("0.2", "0.1"), ("0.3", "0.2"), ("0.4", "0.3"), ("0.5", "0.3")):
            for phase in ("test", "verify"):
                with self.subTest(phase=phase, source=source):
                    task = self.prepare(phase)
                    route_path = task / "route.json"
                    route = json.loads(route_path.read_text(encoding="utf-8"))
                    route["schema_version"] = source
                    route_path.write_text(json.dumps(route), encoding="utf-8")
                    opened = self.open_phase(task, phase)
                    migrated = json.loads(route_path.read_text(encoding="utf-8"))
                    self.assertEqual(migrated["schema_version"], "0.6")
                    self.assertTrue(any(event["event"] == "route-migrated" and
                                        event["reason"] == f"route schema migrated from {source} to 0.6" for event in migrated["events"]))
                    report = self.write_report(task, opened, phase, version)
                    before = report.read_bytes()
                    self.close(task, opened)
                    self.assertEqual(report.read_bytes(), before)
                    self.assertEqual(json.loads(route_path.read_text(encoding="utf-8"))["status"], "completed")

    def test_normalization_is_not_legacy_schema_provenance(self) -> None:
        task = self.prepare("test")
        route_path = task / "route.json"
        route = json.loads(route_path.read_text(encoding="utf-8"))
        del route["routing"]["maintainability_review"]
        route_path.write_text(json.dumps(route), encoding="utf-8")
        opened = self.open_phase(task, "test")
        normalized = json.loads(route_path.read_text(encoding="utf-8"))
        self.assertTrue(any(event["event"] == "route-normalized" for event in normalized["events"]))
        self.write_report(task, opened, "test", "0.3")
        self.assertIn("artifact schema 0.4", self.close(task, opened, code=2).stderr)

    def test_followup_keeps_original_schema_policy(self) -> None:
        for source in ("0.5", "0.6"):
            with self.subTest(source=source):
                task = self.prepare(None)
                route_path = task / "route.json"
                if source == "0.5":
                    route = json.loads(route_path.read_text(encoding="utf-8"))
                    route["schema_version"] = source
                    route_path.write_text(json.dumps(route), encoding="utf-8")
                for phase in ("audit", "plan", "implement", "test", "review", "verify"):
                    opened = self.open_phase(task, phase)
                    if phase in {"test", "verify"}:
                        self.write_report(task, opened, phase, "0.3" if source == "0.5" else "0.4")
                    else:
                        fields = "status: ready" + ("\ndecision: approve" if phase == "review" else "")
                        Path(opened["artifact"]).write_text(
                            f'---\nschema_version: "0.2"\ntask_id: {task.name}\nphase: {phase}\n{fields}\n---\n',
                            encoding="utf-8")
                    self.close(task, opened)
                original = (task / "verification.md").read_bytes()
                self.run_cli("resume", task.name, "--follow-up", "verify", "--finding", "F-001",
                             "--reason", "Synthetic evidence follow-up", "--decision-reference", "Synthetic A1")
                opened = self.open_phase(task, "verify")
                report = self.write_report(task, opened, "verify", "0.3")
                if source == "0.6":
                    self.assertIn("artifact schema 0.4", self.close(task, opened, code=2).stderr)
                    report = self.write_report(task, opened, "verify", "0.4")
                self.close(task, opened)
                self.assertNotEqual(report.name, "verification.md")
                self.assertEqual(original, (task / "verification.md").read_bytes())
                self.assertEqual(json.loads(route_path.read_text(encoding="utf-8"))["status"], "completed")


if __name__ == "__main__":
    unittest.main()
