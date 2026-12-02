import json
import math
import sys
from pathlib import Path
from caption_text import normalize_text
from case_validation import validate_case

def main():
    if len(sys.argv) != 3:
        raise SystemExit(
            "Usage: python compare_speech_caption.py"
            "TRANSCRIPT.json CASE.json"
        )
    transcript = json.loads(
        Path(sys.argv[1]).read_text(encoding="utf-8")
    )
    case = json.loads(
        Path(sys.argv[2]).read_text(encoding="utf-8")
    )
    validate_case(case)
    transcript_hash = transcript.get("source_sha256")
    case_hash = case.get("source_sha256")

    for value in (transcript_hash, case_hash):
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(char not in "0123456789abcdef" for char in value)
        ):
            raise ValueError(
                "Missing or invalid source hash. Regenerate the evidence."
            )

    if transcript_hash != case_hash:
        raise ValueError(
            "Transcript and caption evidence refer to different source videos."
        )

    print("Source hashes match between transcript and caption evidence.")

    expected = normalize_text(case["expected_text"])
    matches = [
        segment
        for segment in transcript["segments"]
        if normalize_text(segment["text"]) == expected
    ]

    if len(matches) != 1:
        raise ValueError(
            "Expected exactly one matching speech segment;"
            "review missing or repeated occurrences."
        )
    speech = matches[0]
    start = speech["start_sec"]
    end = speech["end_sec"]

    for value in (start, end):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError("Invalid speech timestamp.")

    if end <= start:
        raise ValueError("Speech must end after it starts.")

    caption_start = case["text_start"]
    caption_end = case["text_end"]

    print(f"Estimated speech: {start:.3f}s to {end:.3f}s")

    if caption_start is None or caption_end is None:
        print("Caption timing is unknown. Needs review.")
        return

    overlap = max(
        0.0,
        min(end, caption_end) - max(start, caption_start),
    )
    coverage = overlap / (end - start) * 100

    print(f"Caption: {caption_start:.3f}s to {caption_end:.3f}s")
    print(f"Caption start minus speech start: {caption_start - start:.3f}s")
    print(f"Estimated speech coverage: {coverage:.1f}%")
    print("Needs review: speech timestamps are unreviewed.")
    


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Comparison failed: {error}")