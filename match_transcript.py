import json
import sys
from pathlib import Path

from caption_text import normalize_text

def main():
    if len(sys.argv) != 3:
        raise SystemExit(
            'Usage: python match_transcript.py TRANSCRIPT.json. "PHRASE"'
        )
    expected = normalize_text(sys.argv[2])
    if not expected:
        raise SystemExit("Expected phrase must not be empty.")

    report = json.loads(
        Path(sys.argv[1]).read_text(encoding="utf-8")
    )
    matches =[
        segment
        for segment in report["segments"]
        if normalize_text(segment["text"]) == expected
    ]
    if not matches:
        raise SystemExit("Expected phrase not found in transcrip.")
    for segment in matches:
        print(
            f"Phrase found: {segment["start_sec"]:.3f}s"
            f"to {segment["end_sec"]:.3f}s"
        )
        print("Wording matched. Timing remains unreviewed.")


if __name__ == "__main__":
    main()