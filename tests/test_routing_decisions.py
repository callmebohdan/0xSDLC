"""Route from declared effects, keeping wording hints limited and inspectable."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from sdlc_core.routing import classify, infer_mode, needs_design, route_for
from sdlc_core.routing_decisions import RISK_SIGNALS, resolve_routing


def proposal(**changes) -> dict:
    return {
        "classification": "standard", "mode": "change", "design": False,
        "reason": "Update the existing local screen.", "risk_signals": [], **changes,
    }


class RoutingDecisionTests(unittest.TestCase):
    def test_recorded_fallback_regressions(self) -> None:
        cases = json.loads((ROOT / "tests/scenarios/routing-cases.json").read_text(encoding="utf-8"))
        for case in cases:
            with self.subTest(request=case["request"]):
                self.assertEqual(classify(case["request"]), case["classification"])
                self.assertEqual(infer_mode(case["request"]), case["mode"])

    def test_negated_list_stops_at_hard_boundaries_and_ambiguous_joins(self) -> None:
        cases = (
            ("Update the layout. Do not deploy, add dependencies, nor change the database.", "standard"),
            ("Онови екран. Не змінюй базу даних, автентифікацію чи розгортання.", "standard"),
            ("Do not deploy, add docs or change styles; migrate the database.", "high-risk"),
            ("Do not deploy, add docs or change styles\nMigrate the database.", "high-risk"),
            ("Do not deploy, add docs or change styles! Migrate the database.", "high-risk"),
            ("Do not deploy, add docs or change styles? Migrate the database.", "high-risk"),
            ("Do not deploy, add docs or change styles, however migrate the database.", "high-risk"),
            ("Do not deploy, add docs or change styles, migrate the database.", "high-risk"),
            ("Do not deploy or change styles, migrate the database or commit.", "high-risk"),
            ("Do not deploy, add docs or change styles and migrate the database.", "high-risk"),
            ("Do not deploy, then migrate the database or commit.", "high-risk"),
            ("Do not deploy, migrate the database or.", "high-risk"),
            ("Do not deploy, migrate the database or commit or.", "high-risk"),
            ("Do not deploy, please migrate the database or commit.", "high-risk"),
            ("Do not deploy, migrate the database or else the build fails.", "high-risk"),
            ("Не змінюй базу даних, автентифікацію чи розгортання, але зміни базу даних.", "high-risk"),
            ("Не змінюй базу даних, автентифікацію чи розгортання, проте зміни базу даних.", "high-risk"),
        )
        for request, expected in cases:
            with self.subTest(request=request):
                self.assertEqual(classify(request), expected)
        # An explicit decision remains primary even if the fallback sees a
        # negated list.
        selected = resolve_routing(cases[0][0], decision=proposal(risk_signals=["production"]))
        self.assertEqual(selected["classification"], "high-risk")
        self.assertEqual(selected["source"], "decision-file")

    def test_design_hints_respect_exclusions_and_non_english_terms(self) -> None:
        self.assertFalse(needs_design("Update colors without architecture changes", "standard"))
        self.assertTrue(needs_design("Зміни архітектуру сервісу", "standard"))

    def test_decision_is_independent_of_request_language(self) -> None:
        for request in ("Update preferences", "Онови налаштування", "設定画面を更新する"):
            with self.subTest(request=request):
                selected = resolve_routing(request, decision=proposal())
                self.assertEqual(selected["source"], "decision-file")
                self.assertEqual(selected["classification"], "standard")
                self.assertEqual(selected["mode"], "change")

    def test_every_declared_sensitive_effect_requires_design_and_approval(self) -> None:
        for signal in RISK_SIGNALS:
            with self.subTest(signal=signal):
                selected = resolve_routing("Scoped change", decision=proposal(classification="small", risk_signals=[signal]))
                self.assertEqual(selected["classification"], "high-risk")
                self.assertTrue(selected["design"])
                phases = route_for(selected["classification"], selected["design"], True, selected["mode"])
                self.assertLess(phases.index("design"), phases.index("plan"))
                self.assertLess(phases.index("approval"), phases.index("implement"))

    def test_read_only_decisions_preserve_boundary(self) -> None:
        for mode in ("assessment", "diagnose"):
            with self.subTest(mode=mode):
                selected = resolve_routing("Read the migration plan", decision=proposal(mode=mode))
                phases = route_for(selected["classification"], selected["design"], False, mode)
                self.assertFalse({"implement", "fix", "approval"}.intersection(phases))
                with self.assertRaisesRegex(ValueError, "read-only"):
                    resolve_routing("Read the plan", decision=proposal(mode=mode, risk_signals=["database-schema"]))

    def test_invalid_decisions_fail_cleanly(self) -> None:
        bad = [[], {}, proposal(mode="auto"), proposal(classification=[]), proposal(design="false"),
               proposal(reason="  "), proposal(risk_signals="production"), proposal(risk_signals=[{}]),
               proposal(risk_signals=["unknown"]), proposal(extra="ignored")]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_routing("Update preferences", decision=value)

    def test_cli_selectors_cannot_silently_override_a_decision_file(self) -> None:
        for flags in ({"kind": "small"}, {"mode": "change"}, {"design": False}):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                resolve_routing("Update preferences", decision=proposal(), **flags)

    def test_legacy_flags_and_fallback_record_their_source(self) -> None:
        self.assertEqual(resolve_routing("Fix label")["source"], "heuristic")
        selected = resolve_routing("Add reporting", kind="standard", mode="assessment", design=False)
        self.assertEqual(selected["source"], "cli")
        self.assertEqual(selected["mode"], "assessment")
        self.assertFalse(selected["design"])


if __name__ == "__main__":
    unittest.main()
