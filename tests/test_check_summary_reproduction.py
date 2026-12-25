"""Reproduce missing native close-time evidence coverage on synthetic routes."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts" / "0xSDLC.py"


class NativeCheckSummaryReproduction(unittest.TestCase):
    def test_completed_native_session_shows_no_recorded_checks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            workspace = base / "workspace"
            workspace.mkdir()
            env = {**os.environ, "0XSDLC_AGENTS_HOME": str(base / "runtime")}
            env.pop("0XSDLC_SESSIONS_ROOT", None)

            def run(*args: str) -> str:
                result = subprocess.run([sys.executable, str(CLI), *args], cwd=workspace,
                                        env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout

            run("autopilot", "change synthetic fixture", "--native", "--kind", "small")
            task = next((workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
            phases = {
                "audit": "status: ready",
                "plan": "status: ready",
                "implement": "status: ready",
                "test": "status: ready\ntest_outcome: pass",
                "review": "status: ready\ndecision: approve",
                "verify": "status: verified\ncriteria_outcome: pass\nacceptance_status: not-required",
            }
            for phase, fields in phases.items():
                opened = json.loads(run("native", "open", task.name, phase))
                version = "0.4" if phase in {"test", "verify"} else "0.3"
                if version == "0.4":
                    fields += "\nevidence_source: manual\nevidence_reason: Synthetic independent observation"
                    if phase == "verify":
                        fields += "\nacceptance_reason: Objective fixture"
                Path(opened["artifact"]).write_text(
                    f'---\nschema_version: "{version}"\ntask_id: "{task.name}"\nphase: {phase}\n{fields}\n---\n',
                    encoding="utf-8",
                )
                run("native", "close", task.name, opened["attempt_id"], "--outcome", "succeeded")
            self.assertFalse(list((task / "checks").glob("*.json")))
            route = json.loads((task / "route.json").read_text(encoding="utf-8"))
            self.assertEqual(route["status"], "completed")  # explicit manual evidence remains permitted
            status = run("status")
            for phase in ("test", "verify"):
                with self.subTest(phase=phase):
                    attempt = route["phase_states"][phase]["attempt_history"][-1]
                    self.assertIn("check_summary", attempt)
                    self.assertEqual(attempt["check_summary"]["recorded"], 0)
                    self.assertIn(f"{phase}: no recorded checks", status)


if __name__ == "__main__":
    unittest.main()
