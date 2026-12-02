import hashlib
import json
import sys
from pathlib import Path

from repair_validation import validate_repair_plan
from scan_caption import get_duration
from self_audit import audit_report


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    if len(sys.argv) != 5:
        raise SystemExit(
            "Usage: python propose_repair.py "
            "REVIEW.json START_SECONDS END_SECONDS OUTPUT.json"
        )

    review_path = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[4]).resolve()

    if output.suffix.lower() != ".json":
        raise ValueError("Output filename must end with .json.")
    if output.exists():
        raise ValueError("Output already exists. Choose a new filename.")

    review_bytes = review_path.read_bytes()
    review = json.loads(review_bytes)
    audit = audit_report(review)
    if audit["decision"] != "ready_for_human_review":
        raise ValueError("Review failed self-audit: " + "; ".join(audit["problems"]))
    case = review["caption_evidence"]
    source = Path(case["source_video"]).resolve()

    source_hash = file_sha256(source)
    if not (
        source_hash
        == case["source_sha256"]
        == review["source_sha256"]
        == review["speech_evidence"]["source_sha256"]
    ):
        raise ValueError("Source video or evidence hashes do not match.")

    findings = [
        item for item in review["findings"]
        if item["check"] == "caption_timing"
        and item["result"] == "needs_review"
    ]
    if len(findings) != 1:
        raise ValueError("Expected one caption-timing review finding.")

    plan = {
        "schema_version": "1.0",
        "source_video": str(source),
        "source_sha256": source_hash,
        "status": "proposed",
        "review_report_sha256": hashlib.sha256(review_bytes).hexdigest(),
        "timing_basis": "Explicit CLI input; not validated speech timing",
        "requires_human_review": True,
        "limitations": [
            "Speech timestamps remain unreviewed.",
            "Overlay adds text; it does not remove the existing caption.",
            "Rendering this plan does not establish regulatory compliance.",
        ],
        "findings": findings,
        "repairs": [{
            "id": "repair-001",
            "finding_id": findings[0]["id"],
            "operation": "add_caption_overlay",
            "start_sec": float(sys.argv[2]),
            "end_sec": float(sys.argv[3]),
            "text": case["expected_text"],
            "placement": "bottom",
            "style": "white_on_black",
        }],
    }

    validate_repair_plan(plan, get_duration(str(source)))

    with output.open("x", encoding="utf-8") as handle:
        json.dump(plan, handle, indent=2, allow_nan=False)

    print(f"Proposed repair saved: {output}")
    print("Timing supplied explicitly. Human review is required.")
    print("No video was changed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Proposal failed: {error}")