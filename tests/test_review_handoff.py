"""Native review handoff and timing evidence."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "0xSDLC.py"
sys.path.insert(0, str(ROOT / "scripts"))
from sdlc_core.native import close_phase, open_phase
from sdlc_core.prompts import prompt_for
from sdlc_core.runner import finish_attempt, start_attempt


class ReviewHandoffTests(unittest.TestCase):
    def test_fresh_packet_and_subsecond_warning(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            result = subprocess.run(
                [sys.executable, str(CLI), "autopilot", "Review fixture", "--native", "--phase", "review"],
                cwd=workspace, capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            task = next((workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
            route_path = task / "route.json"
            route = json.loads(route_path.read_text(encoding="utf-8"))
            (task / "implementer-transcript.txt").write_text("PRIVATE_IMPLEMENTER_CONTEXT", encoding="utf-8")
            attempt_id, artifact, prompt = open_phase(task, route, "review")
            packet = (task / prompt).read_text(encoding="utf-8")
            for expected in ("Fresh review handoff", "brief.md", "spec.md", "test evidence", "current workspace diff"):
                self.assertIn(expected, packet)
            self.assertNotIn("PRIVATE_IMPLEMENTER_CONTEXT", packet)
            (task / artifact).write_text(
                f'---\nschema_version: "0.2"\ntask_id: "{task.name}"\nphase: "review"\nstatus: "ready"\ndecision: "approve"\n---\n\n# Fixture review\n',
                encoding="utf-8",
            )
            stderr = io.StringIO()
            with patch("sdlc_core.telemetry.elapsed_ms", return_value=0), contextlib.redirect_stderr(stderr):
                close_phase(task, route, attempt_id, "succeeded")
            saved = json.loads(route_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "completed")
            self.assertEqual(saved["phase_states"]["review"]["status"], "succeeded")
            warnings = [event for event in saved["events"] if event["event"] == "review-duration-warning"]
            self.assertEqual([event["duration_ms"] for event in warnings], [0])
            self.assertIn("review recorded under one second", stderr.getvalue())

    def test_repair_review_handoff_names_latest_test_report(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            result = subprocess.run(
                [sys.executable, str(CLI), "autopilot", "Retest review fixture", "--native", "--phase", "review"],
                cwd=workspace, capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            task = next((workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
            route_path = task / "route.json"
            route = json.loads(route_path.read_text(encoding="utf-8"))
            route["phase_states"]["test"] = {"status": "succeeded", "last_artifact": "test-report-attempt-retest.md"}
            route_path.write_text(json.dumps(route), encoding="utf-8")
            packet = prompt_for(task, workspace, "review", "native")
            self.assertIn("latest test report `test-report-attempt-retest.md`", packet)
            self.assertNotIn("Read `brief.md`, `spec.md`, `test-report.md`", packet)

    def test_adapter_review_records_subsecond_warning(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            result = subprocess.run(
                [sys.executable, str(CLI), "autopilot", "Adapter review fixture", "--native", "--phase", "review"],
                cwd=workspace, capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            task = next((workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
            route_path = task / "route.json"
            route = json.loads(route_path.read_text(encoding="utf-8"))
            route["execution"] = "adapter"
            start_attempt(task, workspace, route, "review")
            stderr = io.StringIO()
            with patch("sdlc_core.telemetry.elapsed_ms", return_value=0), contextlib.redirect_stderr(stderr):
                finish_attempt(task, workspace, route, "review", "succeeded")
            saved = json.loads(route_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["phase_states"]["review"]["status"], "succeeded")
            warnings = [event for event in saved["events"] if event["event"] == "review-duration-warning"]
            self.assertEqual([event["duration_ms"] for event in warnings], [0])
            self.assertIn("review recorded under one second", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
