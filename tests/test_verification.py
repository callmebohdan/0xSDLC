"""Verification must preserve criterion failures and explicit acceptance gaps."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sdlc_core.artifacts import record_verification, validate_artifact


class VerificationTests(unittest.TestCase):
    def validate(self, fields: str, version: str = "0.3") -> dict[str, str]:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "verification.md"
            path.write_text(
                f'---\nschema_version: "{version}"\ntask_id: synthetic\nphase: verify\n{fields}\n---\n',
                encoding="utf-8",
            )
            return validate_artifact(path, "synthetic", "verify")

    def test_schema_0_4_declared_evidence_and_acceptance_reason(self) -> None:
        base = "status: verified\ncriteria_outcome: pass\nacceptance_status: not-required"
        for fields in ("", "\nevidence_source: manual", "\nevidence_source: manual\nevidence_reason: Synthetic browser review",
                       "\nevidence_source: absent\nevidence_reason: No evidence\nacceptance_reason: Objective fixture"):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.validate(base + fields, "0.4")
        metadata = self.validate(base + "\nevidence_source: manual\nevidence_reason: Synthetic browser review\nacceptance_reason: Objective fixture", "0.4")
        route = {}
        record_verification(route, metadata, "verification.md")
        self.assertEqual(route["verification"]["acceptance_reason"], "Objective fixture")
        self.assertEqual(self.validate("status: needs-review\ncriteria_outcome: needs-review\nacceptance_status: pending\nevidence_source: absent\nevidence_reason: Review unavailable", "0.4")["status"], "needs-review")
        self.assertEqual(self.validate(base, "0.3")["status"], "verified")

    def test_verified_requires_passing_criteria_and_satisfied_acceptance(self) -> None:
        for criteria in ("pass", "fail", "blocked", "needs-review"):
            for acceptance in ("not-required", "pending", "accepted", "rejected"):
                with self.subTest(criteria=criteria, acceptance=acceptance):
                    fields = (
                        f"status: verified\ncriteria_outcome: {criteria}\nacceptance_status: {acceptance}\n"
                        'acceptance_evidence: "Synthetic user response A1 for this revision"'
                    )
                    if criteria == "pass" and acceptance in {"not-required", "accepted"}:
                        self.assertEqual(self.validate(fields)["status"], "verified")
                    else:
                        with self.assertRaisesRegex(ValueError, "passing criteria and satisfied acceptance"):
                            self.validate(fields)

    def test_acceptance_decision_needs_explicit_evidence(self) -> None:
        for decision in ("accepted", "rejected"):
            for evidence in ('', 'acceptance_evidence: "   "', 'acceptance_evidence: null'):
                with self.subTest(decision=decision, evidence=evidence):
                    with self.assertRaisesRegex(ValueError, "acceptance_evidence"):
                        self.validate(f"status: needs-review\ncriteria_outcome: pass\nacceptance_status: {decision}\n{evidence}")

    def test_schema_0_3_requires_both_decisions(self) -> None:
        for fields in ("status: verified", "status: needs-review\ncriteria_outcome: pass", "status: needs-review\ncriteria_outcome: unknown\nacceptance_status: pending"):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.validate(fields)

    def test_failed_or_missing_reference_evidence_can_be_reported_honestly(self) -> None:
        for status, criteria in (("needs-review", "fail"), ("blocked", "blocked"), ("needs-review", "needs-review")):
            with self.subTest(status=status, criteria=criteria):
                metadata = self.validate(f"status: {status}\ncriteria_outcome: {criteria}\nacceptance_status: pending")
                self.assertEqual(metadata["criteria_outcome"], criteria)

    def test_environment_blocker_metadata_requires_nonpassing_status_and_stable_ids(self) -> None:
        for fields in (
            'status: verified\ncriteria_outcome: pass\nacceptance_status: not-required\nenvironment_blockers: ["ENV-001"]',
            'status: needs-review\ncriteria_outcome: pass\nacceptance_status: pending\nenvironment_blockers: ["ENV-001"]',
            'status: blocked\ncriteria_outcome: blocked\nacceptance_status: not-required\nenvironment_blockers: ["ENV-001", "ENV-001"]',
            'status: blocked\ncriteria_outcome: blocked\nacceptance_status: not-required\nenvironment_blockers: ENV-001',
            'status: blocked\ncriteria_outcome: blocked\nacceptance_status: not-required\nenvironment_blockers: ["invalid id"]',
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.validate(fields)
        fields = 'status: blocked\ncriteria_outcome: blocked\nacceptance_status: not-required\nenvironment_blockers: ["ENV-001"]'
        self.assertEqual(self.validate(fields)["environment_blockers"], '["ENV-001"]')

    def test_legacy_reports_do_not_imply_user_acceptance(self) -> None:
        for version in ("0.1", "0.2"):
            with self.subTest(version=version):
                metadata = self.validate("status: verified", version)
                route = {}
                record_verification(route, metadata, "verification.md")
                self.assertIsNone(route["verification"]["criteria_outcome"])
                self.assertIsNone(route["verification"]["acceptance_status"])
                self.assertIsNone(route["verification"]["acceptance_evidence"])

    def test_legacy_report_cannot_contradict_explicit_acceptance_fields(self) -> None:
        with self.assertRaises(ValueError):
            self.validate("status: verified\ncriteria_outcome: pass\nacceptance_status: pending", "0.2")

    def test_new_test_artifacts_still_require_test_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test-report.md"
            for version in ("0.2", "0.3"):
                path.write_text(f"---\nschema_version: {version}\ntask_id: synthetic\nphase: test\nstatus: ready\n---\n", encoding="utf-8")
                with self.subTest(version=version), self.assertRaisesRegex(ValueError, "test_outcome"):
                    validate_artifact(path, "synthetic", "test")


if __name__ == "__main__":
    unittest.main()
