import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from PIL import Image


def luminance(rgb):
    linear = []
    for channel in rgb:
        value = channel / 255
        linear.append(
            value / 12.92
            if value <= 0.04045
            else ((value + 0.055) / 1.055) ** 2.4
        )
    return (
        0.2126 * linear[0]
        + 0.7152 * linear[1]
        + 0.0722 * linear[2]
    )


def main():
    if len(sys.argv) != 4:
        raise ValueError(
            "Usage: python caption_contrast.py "
            "FRAME.png LAYOUT.json OUTPUT.json"
        )

    frame_path = Path(sys.argv[1])
    layout = json.loads(
        Path(sys.argv[2]).read_text(encoding="utf-8")
    )
    output = Path(sys.argv[3])

    if output.suffix.lower() != ".json":
        raise ValueError("Output must end with .json.")

    frame_bytes = frame_path.read_bytes()
    frame_hash = hashlib.sha256(frame_bytes).hexdigest()
    if frame_hash != layout["frame_sha256"]:
        raise ValueError("Frame does not match the layout evidence.")

    with Image.open(frame_path) as image:
        image = image.convert("RGB")
        if image.size != (
            layout["image_width"], layout["image_height"]
        ):
            raise ValueError("Image dimensions do not match.")

        box = layout["bounding_box"]
        left, top = box["left"], box["top"]
        crop = image.crop((
            left, top,
            left + box["width"],
            top + box["height"],
        ))
        pixels = list(crop.get_flattened_data())

        background, _ = Counter(pixels).most_common(1)[0]
    tolerance = 8

    background_pixels = [
        pixel
        for pixel in pixels
        if max(
            abs(channel - reference)
            for channel, reference in zip(pixel, background)
        ) <= tolerance
    ]
    background_fraction = len(background_pixels) / len(pixels)

    if background_fraction < 0.50:
        raise ValueError(
            "No dominant background color. Manual contrast review required."
        )

    values = sorted(luminance(pixel) for pixel in pixels)
    light_estimate = values[int(0.95 * (len(values) - 1))]
    background_luminance = luminance(background)

    if light_estimate <= background_luminance:
        raise ValueError(
            "Light-text assumption not supported. Manual review required."
        )

    ratio = (light_estimate + 0.05) / (background_luminance + 0.05)

    report = {
        "schema_version": "1.0",
        "source_sha256": layout["source_sha256"],
        "frame_sha256": frame_hash,
        "requested_frame_time_sec": layout["requested_frame_time_sec"],
        "method": "Modal-color neighborhood and 95th-percentile crop luminance",
        "background_channel_tolerance": tolerance,
        "assumption": "Light text on a uniform dark background",
        "background_rgb": list(background),
        "dominant_background_fraction": background_fraction,
        "estimated_contrast_ratio": ratio,
        "review_status": "unreviewed",
        "limitations": [
            "Heuristic estimate for this controlled single frame.",
            "Foreground pixels are not independently segmented.",
            "Not validated for dark text or complex backgrounds.",
            "No regulatory compliance verdict is assigned.",
        ],
    }

    with output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)

    print(f"Contrast evidence saved: {output}")
    print(f"Estimated contrast ratio: {ratio:.2f}:1")
    print("Human review required.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Contrast measurement failed: {error}")