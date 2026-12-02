"""Validate recorded presentation evidence; this does not judge readability."""
from case_validation import validate_time
from caption_text import normalize_text
from evidence_integrity import validate_sha256


def validate_layout(layout, case):
    if not isinstance(layout, dict):
        raise ValueError("Layout evidence must be an object.")
    for key in ("source_sha256", "frame_sha256"):
        validate_sha256(layout.get(key), key)
    if layout["source_sha256"] != case.get("source_sha256"):
        raise ValueError("Layout source hash differs.")
    width, height = layout["image_width"], layout["image_height"]
    if any(isinstance(x, bool) or not isinstance(x, int) or x <= 0 for x in (width, height)):
        raise ValueError("Invalid layout image dimensions.")
    box = layout["bounding_box"]
    values = [box[k] for k in ("left", "top", "width", "height")]
    if any(isinstance(x, bool) or not isinstance(x, int) for x in values):
        raise ValueError("Layout box coordinates must be integers.")
    left, top, w, h = values
    if left < 0 or top < 0 or w <= 0 or h <= 0 or left+w > width or top+h > height:
        raise ValueError("Layout box falls outside the image.")
    if layout["bottom_margin_px"] != height - top - h:
        raise ValueError("Layout bottom margin disagrees with its box.")
    second = layout["requested_frame_time_sec"]
    validate_time(second, "Requested frame time")
    if case["text_start"] is None or case["text_end"] is None or not case["text_start"] <= second < case["text_end"]:
        raise ValueError("Layout time is outside the caption interval.")
    if not isinstance(layout.get("detected_text"), str) or normalize_text(layout["detected_text"]) != normalize_text(case["expected_text"]):
        raise ValueError("Layout text differs from the expected caption.")


def validate_contrast(contrast, layout):
    if not isinstance(contrast, dict):
        raise ValueError("Contrast evidence must be an object.")
    for key in ("source_sha256", "frame_sha256"):
        validate_sha256(contrast.get(key), key)
        if contrast[key] != layout.get(key):
            raise ValueError(f"Contrast and layout disagree on {key}.")
    validate_time(contrast.get("requested_frame_time_sec"), "Contrast frame time")
    if contrast["requested_frame_time_sec"] != layout["requested_frame_time_sec"]:
        raise ValueError("Contrast and layout frame times differ.")
    ratio = contrast.get("estimated_contrast_ratio")
    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not 1 <= ratio <= 21:
        raise ValueError("Invalid contrast ratio.")
    if not isinstance(contrast.get("method"), str) or not contrast["method"].strip():
        raise ValueError("Contrast method is missing.")
