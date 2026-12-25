"""Validate declared task effects before constructing a deterministic route."""

from __future__ import annotations

from typing import Any

from .config import BASE_PHASES
from .routing import classify, infer_mode, needs_design


RISK_SIGNALS = {
    "database-schema", "authentication", "authorization", "security", "secrets",
    "production", "public-api", "payment", "deletion", "external-write",
    "dependencies", "ci-release",
}
DECISION_FIELDS = {"classification", "mode", "design", "reason", "risk_signals"}


def resolve_routing(
    request: str, *, kind: str | None = None, mode: str = "auto",
    design: bool | None = None, decision: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if decision is None:
        selected = kind or classify(request)
        return {
            "source": "cli" if kind is not None or mode != "auto" or design is not None else "heuristic",
            "classification": selected,
            "mode": infer_mode(request, mode),
            "design": selected == "high-risk" or (needs_design(request, selected) if design is None else design),
            "reason": "Explicit CLI selections with fallback hints for unspecified fields."
            if kind is not None or mode != "auto" or design is not None
            else "Preliminary wording hints. Audit must confirm scope, intent and sensitive effects before implementation.",
            "risk_signals": [],
        }
    if kind is not None or mode != "auto" or design is not None:
        raise ValueError("use --routing-decision or --kind/--mode/design flags, without combining them")
    if not isinstance(decision, dict) or set(decision) != DECISION_FIELDS:
        raise ValueError("routing decision requires exactly classification, mode, design, reason and risk_signals")
    selected, intent = decision["classification"], decision["mode"]
    if not isinstance(selected, str) or selected not in BASE_PHASES:
        raise ValueError("invalid routing decision classification")
    if not isinstance(intent, str) or intent not in {"change", "diagnose", "assessment"}:
        raise ValueError("invalid routing decision mode")
    if not isinstance(decision["design"], bool):
        raise ValueError("routing decision design must be boolean")
    if not isinstance(decision["reason"], str) or not decision["reason"].strip():
        raise ValueError("routing decision requires a nonempty reason based on planned work")
    signals = decision["risk_signals"]
    if not isinstance(signals, list) or any(not isinstance(s, str) or s not in RISK_SIGNALS for s in signals):
        raise ValueError(f"routing decision risk_signals must be a list drawn from {', '.join(sorted(RISK_SIGNALS))}")
    if intent != "change" and signals:
        raise ValueError("read-only routing decisions cannot declare planned sensitive changes")
    result = {**decision, "source": "decision-file", "risk_signals": list(dict.fromkeys(signals))}
    result["reason"] = decision["reason"].strip()
    if signals:
        result["classification"] = "high-risk"
    if result["classification"] == "high-risk":
        result["design"] = True
    if selected != result["classification"] or decision["design"] != result["design"]:
        result["adjustment"] = "Declared sensitive effects or high-risk classification require design and approval in change mode."
    return result
