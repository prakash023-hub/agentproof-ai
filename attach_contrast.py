import json
import math
import sys
from pathlib import Path
from presentation_validation import validate_contrast
from review_coverage import summarize_coverage

def main():
    if len(sys.argv) != 4:
        raise ValueError(
            "Usage: python attach_contrast.py "
            "REVIEW.json CONTRAST.json OUTPUT.json"
        )

    review = json.loads(
        Path(sys.argv[1]).read_text(encoding="utf-8")
    )
    contrast = json.loads(
        Path(sys.argv[2]).read_text(encoding="utf-8")
    )
    output = Path(sys.argv[3])

    if output.suffix.lower() != ".json":
        raise ValueError("Output must end with .json.")
    if "contrast_evidence" in review:
        raise ValueError("Review already contains contrast evidence.")

    layout = review["layout_evidence"]

    for key in ("source_sha256", "frame_sha256"):
        value = contrast.get(key)
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)
        ):
            raise ValueError(f"Invalid {key}.")
        if value != layout.get(key):
            raise ValueError(f"Contrast and layout disagree on {key}.")

    if contrast["source_sha256"] != review["source_sha256"]:
        raise ValueError("Contrast and review source hashes differ.")

    if (
        contrast["requested_frame_time_sec"]
        != layout["requested_frame_time_sec"]
    ):
        raise ValueError("Contrast and layout frame times differ.")

    ratio = contrast["estimated_contrast_ratio"]
    if (
        isinstance(ratio, bool)
        or not isinstance(ratio, (int, float))
        or not math.isfinite(ratio)
        or not 1 <= ratio <= 21
    ):
        raise ValueError("Invalid contrast ratio.")

    validate_contrast(contrast, layout)
    finding_id = "contrast-001"
    if any(item["id"] == finding_id for item in review["findings"]):
        raise ValueError("Contrast finding ID already exists.")

    review["contrast_evidence"] = contrast
    review["findings"].append({
        "id": finding_id,
        "check": "caption_contrast",
        "result": "needs_review",
        "description": (
            "Single-frame heuristic contrast estimate. "
            "No readability or regulatory verdict assigned."
        ),
        "evidence": {
            "estimated_contrast_ratio": ratio,
            "method": contrast["method"],
            "frame_sha256": contrast["frame_sha256"],
            "requested_frame_time_sec": contrast["requested_frame_time_sec"],
        },
    })
    review["status"] = "needs_review"
    review["assessment_coverage"] = summarize_coverage(review)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(review, handle, indent=2, allow_nan=False)

    print(f"Review with contrast saved: {output}")
    print(f"Findings: {len(review['findings'])}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Contrast attachment failed: {error}")