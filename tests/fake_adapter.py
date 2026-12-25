"""Deterministic adapter used only by 0xSDLC end-to-end tests."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prompt-file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--output-artifact", required=True)
    parser.add_argument("--telemetry-file", type=Path, required=True)
    args = parser.parse_args()
    prompt = args.prompt_file.read_text(encoding="utf-8")
    task_id = re.search(r"Task ID: `([^`]+)`", prompt).group(1)
    phase = re.search(r"Phase: `([^`]+)`", prompt).group(1)
    mode = os.environ.get("0XSDLC_FAKE_MODE", "complete")
    if (mode == "crash" and phase == "audit") or (mode == "repair-crash" and phase == "fix"):
        print("simulated provider process crash", file=sys.stderr)
        return 17
    output = args.output_dir / args.output_artifact
    if mode == "invalid" and phase == "audit":
        output.write_text("invalid artifact without front matter\n", encoding="utf-8")
        return 0
    status = "verified" if phase == "verify" and mode != "unverified" else "ready"
    if mode == "blocked" and phase == "audit":
        status = "blocked"
    if mode == "needs-review" and phase == "audit":
        status = "needs-review"
    metadata = ["---", 'schema_version: "0.2"', f'task_id: "{task_id}"', f'phase: "{phase}"', f'status: "{status}"']
    if phase == "verify":
        metadata[1] = 'schema_version: "0.4"'
        metadata.extend(['evidence_source: "manual"', 'evidence_reason: "Synthetic adapter fixture evaluation"'])
        criteria, acceptance = "pass", "not-required"
        if mode in {"reference-ui-mismatch", "reference-ui-false-success"}:
            criteria, acceptance = "fail", "pending"
        elif mode == "acceptance-pending":
            acceptance = "pending"
        elif mode == "accepted":
            acceptance = "accepted"
        if mode == "verify-environment-blocked":
            criteria = "blocked"
            metadata[4] = 'status: "blocked"'
        if mode in {"reference-ui-mismatch", "acceptance-pending"}:
            metadata[4] = 'status: "needs-review"'
        metadata.extend([f'criteria_outcome: "{criteria}"', f'acceptance_status: "{acceptance}"'])
        metadata.append('environment_blockers: ["ENV-VERIFY"]' if mode == "verify-environment-blocked" else "environment_blockers: []")
        if acceptance == "not-required":
            metadata.append('acceptance_reason: "Objective synthetic fixture"')
        if acceptance == "accepted":
            metadata.append('acceptance_evidence: "Synthetic evaluator response A1 accepts this fixture revision"')
        if criteria == "fail":
            metadata.append('blocking_findings: ["UI-001"]')
    if phase == "review":
        first_review = args.output_artifact == "review.md"
        decision = "fix" if mode in {"fix-loop", "repair-crash"} and first_review else "needs-review" if mode == "review-needs-review" and first_review else "approve"
        metadata.extend([f'decision: "{decision}"', 'blocking_findings: ["F-001"]' if decision == "fix" else "blocking_findings: []"])
    if phase == "test":
        metadata[1] = 'schema_version: "0.4"'
        metadata.extend(['evidence_source: "external"', 'evidence_reason: "Synthetic adapter fixture tests"'])
        failed = mode == "test-failure" and args.output_artifact == "test-report.md"
        if mode == "test-environment-blocked":
            metadata[4] = 'status: "blocked"'
            metadata.extend(['test_outcome: "needs-review"', 'environment_blockers: ["ENV-TEST"]'])
        else:
            metadata.append(f'test_outcome: "{"fail" if failed else "pass"}"')
            metadata.append("environment_blockers: []")
        if failed:
            metadata.append('blocking_findings: ["T-001"]')
    if phase == "synthesis" and "review" in args.prompt_file.name:
        metadata.extend(['decision: "approve"', "blocking_findings: []"])
    if mode == "route-upgrade" and phase == "audit":
        metadata.extend(["route_add: [\"design\", \"approval\"]", 'route_reason: "audit found cross-boundary impact"'])
    metadata.extend(["---", "", f"# Fake {phase} artifact", "", "Deterministic evidence for harness testing."])
    if phase == "verify" and mode in {"reference-ui-mismatch", "reference-ui-false-success"}:
        metadata.extend([
            "", "## Reference comparison",
            "Synthetic fixture UI-001 has mismatched layout, mobile order, typography and action hierarchy.",
            "Element checks pass but do not prove reference fidelity. Rendered comparison was not run by this adapter.",
            "AC-REFERENCE fails. Repair the differences and compare both viewports before verification.",
        ])
    output.write_text("\n".join(metadata) + "\n", encoding="utf-8")
    if mode != "no-usage":
        usage = {"call_id": os.environ["0XSDLC_CALL_ID"], "input_tokens": 10, "output_tokens": 5, "cost_usd": 0.001}
        if mode == "partial-usage":
            usage = {"call_id": usage["call_id"], "output_tokens": 0, "inference_ms": 0, "cache_read_tokens": 0}
        if mode == "stale-usage":
            usage["call_id"] = "stale-call-id"
        args.telemetry_file.write_text(json.dumps(usage), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
