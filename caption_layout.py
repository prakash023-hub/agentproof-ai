import csv
import hashlib
import json
import math
import sys
from pathlib import Path


def parse_layout(tsv_path):
    raw = tsv_path.read_bytes()
    rows = list(csv.DictReader(
        raw.decode("utf-8").splitlines(),
        delimiter="\t",
    ))

    pages = [row for row in rows if row["level"] == "1"]
    if len(pages) != 1:
        raise ValueError("Expected exactly one image page.")

    width = int(pages[0]["width"])
    height = int(pages[0]["height"])
    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive.")

    words = []
    for row in rows:
        if row["level"] != "5" or not row["text"].strip():
            continue

        left = int(row["left"])
        top = int(row["top"])
        word_width = int(row["width"])
        word_height = int(row["height"])
        confidence = float(row["conf"])

        if (
            left < 0
            or top < 0
            or word_width <= 0
            or word_height <= 0
            or left + word_width > width
            or top + word_height > height
        ):
            raise ValueError("Word bounding box falls outside the image.")

        if not math.isfinite(confidence) or not 0 <= confidence <= 100:
            raise ValueError("Invalid OCR confidence.")

        words.append({
            "text": row["text"].strip(),
            "left": left,
            "top": top,
            "width": word_width,
            "height": word_height,
            "ocr_confidence": confidence,
        })

    if not words:
        raise ValueError("No words were detected.")

    left = min(word["left"] for word in words)
    top = min(word["top"] for word in words)
    right = max(word["left"] + word["width"] for word in words)
    bottom = max(word["top"] + word["height"] for word in words)

    return {
        "schema_version": "1.0",
        "scope": "All detected words in one image",
        "tsv_sha256": hashlib.sha256(raw).hexdigest(),
        "review_status": "unreviewed",
        "image_width": width,
        "image_height": height,
        "detected_text": " ".join(word["text"] for word in words),
        "bounding_box": {
            "left": left,
            "top": top,
            "width": right - left,
            "height": bottom - top,
        },
        "bottom_margin_px": height - bottom,
        "words": words,
        "limitations": [
            "Word boxes measure detected glyphs, not font size.",
            "OCR confidence does not establish readability.",
            "This TSV alone does not verify the source video or timestamp.",
        ],
    }


def main():
    if len(sys.argv) != 3:
        raise ValueError(
            "Usage: python caption_layout.py INPUT.tsv OUTPUT.json"
        )

    output = Path(sys.argv[2])
    if output.suffix.lower() != ".json":
        raise ValueError("Output must end with .json.")

    report = parse_layout(Path(sys.argv[1]))

    with output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)

    print(f"Layout evidence saved: {output}")
    print(f"Detected text: {report['detected_text']}")
    print(f"Bounding box: {report['bounding_box']}")
    print(f"Bottom margin: {report['bottom_margin_px']} pixels")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Layout extraction failed: {error}")