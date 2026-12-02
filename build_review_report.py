import json
import sys
from pathlib import Path
from review_coverage import summarize_coverage
from caption_text import normalize_text
from case_validation import validate_case, validate_time


def build_report(transcript, case):
    validate_case(case)

    hashes = [
        transcript.get("source_sha256"),
        case.get("source_sha256"),
    ]
    for value in hashes:
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)
        ):
            raise ValueError("Missing or invalid source hash.")

    if hashes[0] != hashes[1]:
        raise ValueError("Evidence refers to different source videos.")

    segments = transcript.get("segments")
    if not isinstance(segments, list):
        raise ValueError("Transcript segments must be a list.")

    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError("Each segment must be an object.")
        if not isinstance(segment.get("text"), str):
            raise ValueError("Segment text must be a string.")
        validate_time(segment.get("start_sec"), "Speech start")
        validate_time(segment.get("end_sec"), "Speech end")
        if segment["end_sec"] <= segment["start_sec"]:
            raise ValueError("Speech must end after it starts.")

    expected = normalize_text(case["expected_text"])
    matches = [
        segment for segment in segments
        if normalize_text(segment["text"]) == expected
    ]

    findings = [{
        "id": "finding-001",
        "check": "speech_timing_review",
        "result": "needs_review",
        "description": "Automatic speech timing has not been validated.",
        "evidence": {
            "reported_review_status": transcript.get(
                "review_status", "unknown"
            ),
            "timing_method": transcript.get("timing_method", "unknown"),
        },
    }]

    comparison = None

    if len(matches) != 1:
        findings.append({
            "id": "finding-002",
            "check": "speech_phrase_match",
            "result": "needs_review",
            "description": "Expected exactly one matching speech segment.",
            "evidence": {"matching_segments": len(matches)},
        })
    else:
        speech = matches[0]
        start = speech["start_sec"]
        end = speech["end_sec"]
        caption_start = case["text_start"]
        caption_end = case["text_end"]

        if caption_start is None or caption_end is None:
            findings.append({
                "id": "finding-002",
                "check": "caption_timing",
                "result": "needs_review",
                "description": "Caption boundaries are unknown.",
                "evidence": {
                    "caption_start_sec": caption_start,
                    "caption_end_sec": caption_end,
                },
            })
        else:
            overlap = max(
                0.0,
                min(end, caption_end) - max(start, caption_start),
            )
            comparison = {
                "speech_start_sec": start,
                "speech_end_sec": end,
                "caption_start_sec": caption_start,
                "caption_end_sec": caption_end,
                "start_difference_sec": caption_start - start,
                "estimated_coverage_percent": overlap / (end - start) * 100,
            }
            findings.append({
                "id": "finding-002",
                "check": "caption_timing",
                "result": "needs_review",
                "description": (
                    "Caption does not cover the entire estimated speech interval."
                    if overlap < end - start
                    else "Caption covers the estimated speech interval; "
                         "speech timing still needs review."
                ),
                "evidence": comparison,
            })

    findings.append({
        "id": "finding-003",
        "check": "caption_wording",
        "result": (
            "match"
            if normalize_text(case["observed_text"]) == expected
            else "needs_review"
        ),
        "description": "Comparison of expected text with recorded OCR text.",
        "evidence": {
            "expected_text": case["expected_text"],
            "observed_text": case["observed_text"],
        },
    })

    return {
        "schema_version": "1.0",
        "scope": "Caption wording and estimated speech timing",
        "source_sha256": hashes[0],
        "source_binding": "recorded_hashes_match",
        "status": "needs_review",
        "comparison": comparison,
        "findings": findings,
        "caption_evidence": case,
        "speech_evidence": transcript,
    }


def main():
    if len(sys.argv) != 4:
        raise SystemExit(
            "Usage: python build_review_report.py "
            "TRANSCRIPT.json CASE.json OUTPUT.json"
        )

    output = Path(sys.argv[3])
    if output.suffix.lower() != ".json":
        raise ValueError("Output filename must end with .json.")

    transcript = json.loads(
        Path(sys.argv[1]).read_text(encoding="utf-8")
    )
    case = json.loads(
        Path(sys.argv[2]).read_text(encoding="utf-8")
    )
    report = build_report(transcript, case)

    report["assessment_coverage"] = summarize_coverage(report)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)

    print(f"Review report saved: {output}")
    print(f"Findings: {len(report['findings'])}")
    print("Status: needs_review")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Review report failed: {error}")