"""Observed runtime/contract and declared decision provenance."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "0xSDLC.py"
sys.path.insert(0, str(ROOT / "scripts"))
from sdlc_core.provenance import runtime_identity, declared_decision


class ProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.runtime = self.base / "runtime"
        self.env = {**os.environ, "0XSDLC_AGENTS_HOME": str(self.runtime)}
        self.env.pop("0XSDLC_SESSIONS_ROOT", None)

    def cli(self, *args: str, expected: int = 0) -> subprocess.CompletedProcess[str]:
        result = subprocess.run([sys.executable, str(CLI), *args], cwd=self.workspace, env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result

    def latest(self) -> Path:
        return max((self.workspace / ".agents" / "0xSDLC" / "sessions").iterdir(), key=lambda p: p.stat().st_mtime_ns)

    def read_route(self, task: Path) -> dict:
        return json.loads((task / "route.json").read_text(encoding="utf-8"))

    def test_native_prompt_records_actual_changed_installed_contract(self) -> None:
        relative = "0xSDLC-verify/verification.md"
        contract = self.runtime / relative
        contract.parent.mkdir(parents=True)
        contract.write_text("Synthetic installed contract A\n", encoding="utf-8")
        self.cli("autopilot", "verify fixture", "--native", "--phase", "verify")
        task = self.latest()
        created = self.read_route(task)
        observed = created["runtime_identity"]
        self.assertRegex(observed["sha256"], "^[0-9a-f]{64}$")
        self.assertGreater(observed["file_count"], 2)
        prepared = created["prepared_prompt_provenance"]
        self.assertEqual(prepared["sha256"], hashlib.sha256((task / prepared["path"]).read_bytes()).hexdigest())
        first = next(item for item in prepared["contracts"] if item["path"] == relative)
        self.assertEqual(first["source"], "installed")
        self.assertEqual(first["text_sha256"], hashlib.sha256(b"Synthetic installed contract A\n").hexdigest())
        contract.write_text("Synthetic installed contract B\n", encoding="utf-8")
        opened = json.loads(self.cli("native", "open", task.name, "verify").stdout)
        route = self.read_route(task)
        attempt = route["phase_states"]["verify"]["attempt_history"][-1]
        self.assertEqual(route["runtime_identity"], observed)
        self.assertEqual(route["prepared_prompt_provenance"], prepared)
        self.assertEqual(attempt["runtime_identity"]["sha256"], observed["sha256"])
        prompt = attempt["prompt_provenance"]
        self.assertEqual(prompt["sha256"], hashlib.sha256(Path(opened["prompt"]).read_bytes()).hexdigest())
        second = next(item for item in prompt["contracts"] if item["path"] == relative)
        self.assertEqual(second["text_sha256"], hashlib.sha256(b"Synthetic installed contract B\n").hexdigest())
        self.assertNotEqual(first["text_sha256"], second["text_sha256"])
        self.assertIn("runner-fallback", {item["source"] for item in prompt["contracts"]})
        report = f'---\nschema_version: "0.4"\ntask_id: "{task.name}"\nphase: verify\nstatus: verified\ncriteria_outcome: pass\nacceptance_status: accepted\nacceptance_evidence: "Synthetic decision A1"\nevidence_source: manual\nevidence_reason: Synthetic independent observation\n---\n'
        Path(opened["artifact"]).write_text(report, encoding="utf-8")
        self.cli("native", "close", task.name, opened["attempt_id"], "--outcome", "succeeded")
        route = self.read_route(task)
        self.assertFalse(route["verification"]["acceptance_provenance"]["identity_verified"])
        self.assertEqual(route["phase_states"]["verify"]["attempt_history"][0]["runtime_identity_end"]["sha256"], observed["sha256"])

    def test_older_route_and_event_not_retroactively_claimed(self) -> None:
        self.cli("autopilot", "verify fixture", "--native", "--phase", "verify")
        task = self.latest()
        route = self.read_route(task)
        for key in ("runtime_identity", "prepared_prompt_provenance"):
            del route[key]
        legacy = {"event": "human-review-resolved", "at": "2020-01-01T00:00:00Z", "reason": "legacy declaration"}
        route["events"].append(legacy)
        (task / "route.json").write_text(json.dumps(route), encoding="utf-8")
        self.cli("native", "open", task.name, "verify")
        after = self.read_route(task)
        self.assertNotIn("runtime_identity", after)
        self.assertEqual(next(event for event in after["events"] if event["event"] == "human-review-resolved"), legacy)
        self.assertIn("runtime_identity", after["phase_states"]["verify"]["attempt_history"][0])

    def test_runner_identity_unknown_on_unavailable_source(self) -> None:
        with patch("sdlc_core.provenance.HARNESS_ROOT", self.workspace):
            identity = runtime_identity()
        self.assertIsNone(identity["sha256"])
        self.assertIsNone(identity["file_count"])
        self.assertIsNotNone(identity["reason"])

    def test_declared_actor_and_reference_cannot_authenticate_human(self) -> None:
        decision = declared_decision("--approve", "human", "Reference A1")
        self.assertEqual(decision["source"], "cli-declared")
        self.assertFalse(decision["identity_verified"])
        self.assertFalse(decision["reference_verified"])
        self.assertEqual(declared_decision("--approve")["claimed_actor"], "unknown")
        self.cli("init", "--decision-actor", "human", expected=2)

    def test_bootstrap_creation_and_adoption_identity(self) -> None:
        self.cli("init")
        task = self.latest()
        created = self.read_route(task)
        self.assertRegex(created["runtime_identity"]["sha256"], "^[0-9a-f]{64}$")
        self.assertNotIn("prepared_prompt_provenance", created)
        self.cli("init", "--adopt", task.name, "--approve", "Reviewed fixture", "--decision-actor", "agent",
                 "--decision-reference", "Synthetic source A1")
        route = self.read_route(task)
        decision = route["phase_states"]["approval"]["decision_provenance"]
        self.assertEqual(decision["claimed_actor"], "agent")
        self.assertFalse(decision["identity_verified"])
        self.assertEqual(route["runtime_identity"], created["runtime_identity"])
        self.assertTrue(any(event["event"] == "bootstrap-adopted" and event["runtime_identity"]["sha256"] for event in route["events"]))


if __name__ == "__main__":
    unittest.main()
