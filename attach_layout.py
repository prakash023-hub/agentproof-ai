import json
import sys
from pathlib import Path
from caption_text import normalize_text
from case_validation import validate_time
from presentation_validation import validate_layout
from review_coverage import summarize_coverage

def main():
    if len(sys.argv) != 4:
        raise ValueError(
            "Usage: python attach_layout.py "
            "REVIEW.json LAYOUT.json OUTPUT.json"
        )

    review = json.loads(
        Path(sys.argv[1]).read_text(encoding="utf-8")
    )
    layout = json.loads(
        Path(sys.argv[2]).read_text(encoding="utf-8")
    )
    output = Path(sys.argv[3])

    if output.suffix.lower() != ".json":
        raise ValueError("Output must end with .json.")

    source_hash = review.get("source_sha256")
    if (
        not isinstance(source_hash, str)
        or len(source_hash) != 64
        or any(c not in "0123456789abcdef" for c in source_hash)
    ):
        raise ValueError("Review source hash is missing or invalid.")

    if source_hash != layout.get("source_sha256"):
        raise ValueError("Layout and review refer to different source videos.")

    second = layout["requested_frame_time_sec"]
    validate_time(second, "Requested frame time")

    case = review["caption_evidence"]
    start = case["text_start"]
    end = case["text_end"]

    if start is None or end is None or not start <= second < end:
        raise ValueError("Requested frame time is outside the caption interval.")

    if normalize_text(layout["detected_text"]) != normalize_text(
        case["expected_text"]
    ):
        raise ValueError("Layout text does not match the expected caption.")

    if "layout_evidence" in review:
        raise ValueError("This review already contains layout evidence.")

    validate_layout(layout, case)
    review["layout_evidence"] = layout
    review["findings"].append({
        "id": "layout-001",
        "check": "caption_layout",
        "result": "needs_review",
        "description": (
            "Single-frame text geometry collected. "
            "Readability and contrast have not been assessed."
        ),
        "evidence": {
            "requested_frame_time_sec": second,
            "bounding_box": layout["bounding_box"],
            "bottom_margin_px": layout["bottom_margin_px"],
            "frame_sha256": layout["frame_sha256"],
        },
    })
    review["status"] = "needs_review"
    review["assessment_coverage"] = summarize_coverage(review)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(review, handle, indent=2, allow_nan=False)

    print(f"Review with layout saved: {output}")
    print(f"Findings: {len(review['findings'])}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Layout attachment failed: {error}")