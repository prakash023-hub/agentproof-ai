import json
import sys
from pathlib import Path

from build_review_report import build_report
from evidence_integrity import validate_sha256
from presentation_validation import validate_layout, validate_contrast
from review_coverage import summarize_coverage


def audit_report(report):
    problems = []
    try:
        if not isinstance(report, dict):
            raise ValueError("Review must be an object.")
        validate_sha256(report.get("source_sha256"))
        case = report["caption_evidence"]
        speech = report["speech_evidence"]
        if not isinstance(case, dict) or not isinstance(speech, dict):
            raise ValueError("Speech and caption evidence must be objects.")
        baseline = build_report(speech, case)
        if report["source_sha256"] != baseline["source_sha256"]:
            raise ValueError("Report and evidence source hashes differ.")
        if report.get("source_binding") != baseline["source_binding"]:
            problems.append("Source-binding description differs from evidence.")
        if report.get("comparison") != baseline["comparison"]:
            problems.append("Comparison disagrees with recalculated speech/caption timing.")
        findings = report.get("findings")
        if not isinstance(findings, list) or not findings:
            raise ValueError("Findings must be a non-empty list.")
        by_check = {}
        ids = set()
        for finding in findings:
            if not isinstance(finding, dict):
                raise ValueError("Each finding must be an object.")
            identity = finding.get("id")
            check = finding.get("check")
            if not isinstance(identity, str) or not identity.strip() or identity in ids:
                raise ValueError("Missing or duplicate finding ID.")
            if not isinstance(check, str) or not check.strip() or check in by_check:
                raise ValueError("Missing or duplicate finding check.")
            if not isinstance(finding.get("evidence"), dict):
                raise ValueError("Finding has no structured evidence.")
            ids.add(identity)
            by_check[check] = finding
        expected_findings = baseline["findings"][:]
        layout = report.get("layout_evidence")
        contrast = report.get("contrast_evidence")
        if "layout_evidence" in report:
            validate_layout(layout, case)
            expected_findings.append({
                "check": "caption_layout", "result": "needs_review",
                "evidence": {k: layout[k] for k in (
                    "requested_frame_time_sec", "bounding_box", "bottom_margin_px", "frame_sha256")},
            })
        if "contrast_evidence" in report:
            if not isinstance(layout, dict):
                raise ValueError("Contrast requires layout evidence.")
            validate_contrast(contrast, layout)
            expected_findings.append({
                "check": "caption_contrast", "result": "needs_review",
                "evidence": {k: contrast[k] for k in (
                    "estimated_contrast_ratio", "method", "frame_sha256", "requested_frame_time_sec")},
            })
        for expected in expected_findings:
            actual = by_check.get(expected["check"])
            if actual is None or actual.get("result") != expected["result"] or actual["evidence"] != expected["evidence"]:
                problems.append(f"Finding disagrees with recorded evidence: {expected['check']}.")
        if set(by_check) != {f["check"] for f in expected_findings}:
            problems.append("Unexpected or missing findings.")
        if report.get("assessment_coverage") != summarize_coverage(report):
            problems.append("Assessment summary is missing or stale.")
        if report.get("status") != "needs_review":
            problems.append("Human-review status was not retained.")
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
        problems.append(f"Invalid recorded evidence: {error}")
    return {
        "scope": "Recorded-evidence validation and recalculated timing consistency",
        "decision": "hold" if problems else "ready_for_human_review",
        "problems": problems,
        "limitations": [
            "Does not establish transcript accuracy or regulatory compliance.",
            "Does not rehash the current source video or remeasure the image.",
            "Does not authorize rendering or approval.",
        ],
    }


def main():
    if len(sys.argv) != 2:
        raise ValueError("Usage: python self_audit.py REVIEW.json")
    result = audit_report(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    print(json.dumps(result, indent=2))
    return 1 if result["decision"] == "hold" else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Self-audit failed: {error}")
