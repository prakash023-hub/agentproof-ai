import json
import hashlib
import math
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from audio_windows import extract_sound_windows
from caption_text import normalize_text
from PIL import Image

def run_tool(command, video_path, operation):
    tool = command[0]
    try:
        return subprocess.run(command, capture_output=True, text=True, check=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"{video_path}: {operation} timed out.")
    except FileNotFoundError:
        raise SystemExit(f"{video_path}: {tool} is required for {operation} but was not found.")
    except subprocess.CalledProcessError as error:
        lines = error.stderr.strip().splitlines()
        detail = lines[-1] if lines else f"exit status {error.returncode}"
        raise SystemExit(f"{video_path}: {tool} failed during {operation}. {detail}")


def read_caption(frame, video_path, timestamp):
    result = run_tool(
        ["tesseract", str(frame), "stdout", "--psm", "7"],
        video_path,
        f"OCR at {timestamp:g}s",
    )
    return result.stdout.strip()


def refine_boundary(video_path, frame_dir, anchor, expected, *, start):
    lower, upper = (anchor - 1, anchor) if start else (anchor, anchor + 1)
    prefix = "start" if start else "end"
    # Include the first displayed frame at or after the upper sample time.
    # Pass source frames through without duplicating them onto a fixed-rate grid.
    select = f"select='gte(t,{lower})*if(isnan(prev_selected_t),1,lt(prev_selected_t,{upper}))'"
    result = run_tool(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-i", video_path,
            "-map", "0:v:0", "-an", "-vf", f"{select},showinfo",
            "-fps_mode", "passthrough", str(frame_dir / f"{prefix}_%06d.png"),
        ],
        video_path,
        f"caption {prefix} refinement",
    )
    frames = sorted(frame_dir.glob(f"{prefix}_*.png"))
    time_base = re.search(r"config in time_base:\s*(\d+)/(\d+)", result.stderr)
    if time_base is None:
        return None
    numerator, denominator = map(int, time_base.groups())
    timestamps = [
        int(pts) * numerator / denominator
        for pts in re.findall(r"\bn:\s*\d+\s+pts:\s*(-?\d+)", result.stderr)
    ]
    if len(frames) != len(timestamps) or any(
        a >= b for a, b in zip(timestamps, timestamps[1:])
    ):
        return None

    candidates = list(zip(timestamps, frames))
    if start:
        candidates.reverse()
    if not candidates or candidates[0][0] < anchor or (
        not start and candidates[0][0] >= upper
    ):
        return None

    last_matching_time = None
    for timestamp, frame in candidates:
        observed = read_caption(frame, video_path, timestamp)
        if normalize_text(observed) != expected:
            if last_matching_time is None:
                return None
            return last_matching_time if start else timestamp
        last_matching_time = timestamp

    return None

def require_caption_continuity(video_path, start, end, expected):
    with TemporaryDirectory(prefix="ccn-continuity-") as folder:
        root = Path(folder)
        result = run_tool([
            "ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-i", video_path,
            "-map", "0:v:0", "-an", "-vf",
            f"select='gte(t,{start})*lt(t,{end})',showinfo",
            "-fps_mode", "passthrough", str(root / "%08d.png"),
        ], video_path, "caption continuity verification")
        frames = sorted(root.glob("*.png"))
        timestamps = re.findall(r"\bpts_time:([0-9.eE+-]+)", result.stderr)
        if not frames or len(frames) != len(timestamps):
            raise SystemExit(f"{video_path}: Caption continuity could not be established.")
        cache = {}
        for timestamp, frame in zip(timestamps, frames):
            with Image.open(frame) as image:
                rgb = image.convert("RGB")
                key = hashlib.sha256(rgb.tobytes()).hexdigest()
            if key not in cache:
                cache[key] = normalize_text(read_caption(frame, video_path, float(timestamp)))
            if cache[key] != expected:
                raise SystemExit(
                    f"{video_path}: Matching caption frames have a gap or uncertain OCR at {timestamp}s. "
                    "Continuous caption coverage cannot be established."
                )
        return len(frames)


def get_duration(video_path):
    result = run_tool(
        [
            "ffprobe","-v","error",
            "-show_entries","format=duration",
            "-of","default=noprint_wrappers=1:nokey=1",
            video_path,
        ],
        video_path,
        "reading video duration",
    )
    try:
        duration = float(result.stdout.strip())
    
    except ValueError:
        raise SystemExit(f"{video_path}:could not read video duration")

    if not math.isfinite(duration) or duration <=0:
        raise SystemExit(f"{video_path}: Video duration must be positive.")
    return duration
def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
def main():
    output_path = Path(
        sys.argv[3]
        if len(sys.argv) > 3
        else "video_case.json"
    )
    video_path = sys.argv[1] if len(sys.argv) > 1 else "late_text_test.mp4"

    if output_path.suffix.lower() != ".json":
        raise SystemExit("Output filename must end with .json.")
    if output_path.resolve() == Path(video_path).resolve():
        raise SystemExit("Input video and output report must be different files.")
    output_path.unlink(missing_ok = True)
    try:
        source_hash = file_sha256(video_path)
    except FileNotFoundError:
        source_hash = None
    audio_result = run_tool(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-i", video_path, "-vn",
            "-af", "silencedetect=noise=-40dB:d=0.15", "-f", "null", "-",
        ],
        video_path,
        "audio analysis",
    )
    events = re.findall(
        r"silence_(start|end):\s*(\d+(?:\.\d+)?)",
        audio_result.stderr,
    )

    expected = (
        sys.argv[2]
        if len(sys.argv)>2
        else "may cause dizziness"
    )
    if not normalize_text(expected):
        raise SystemExit("Expected caption text must not be empty.")
    expected_normalized = normalize_text(expected)
    duration = get_duration(video_path)
    sample_seconds = range(math.ceil(duration))
    print(f"Scanning the full {duration:.3f}-second video.")

    matches = {}
    with TemporaryDirectory(prefix="ccn-check-") as frame_dir:
        for second in sample_seconds:
            frame = str(Path(frame_dir) / f"frame_{second}.png")
            run_tool(
                [
                    "ffmpeg", "-v", "error", "-ss", str(second), "-i", video_path,
                    "-map", "0:v:0", "-frames:v", "1", "-update", "1", frame,
                ],
                video_path,
                f"frame extraction at {second}s",
            )
            if not Path(frame).is_file():
                raise SystemExit(f"{video_path}: FFmpeg produced no frame at {second}s.")

            observed = read_caption(frame, video_path, second)
            if normalize_text(observed) == expected_normalized:
                matches[second] = observed
            print(f"{second}s:{'Match' if second in matches else 'no match'}")

        sound_windows = extract_sound_windows(events,duration)
        print(f"Detected sound windows:{sound_windows}")

        if not sound_windows:
            raise SystemExit(
                f'{video_path}: No complete sound windows were detected.'
            )
        narration_start = sound_windows[0][0]
        narration_end = sound_windows[-1][1]
        print(f"Detected narration: {narration_start:.3f}s to {narration_end:.3f}s")

        if not matches:
            raise SystemExit(f"{video_path}: No matching caption found in the sampled frames.")
        first_match = min(matches)
        last_match = max(matches)
        if len(matches) != last_match - first_match + 1:
            raise SystemExit(f"{video_path}: Matching caption samples have a gap.")
        if first_match == sample_seconds[0] or last_match == sample_seconds[-1]:
            raise SystemExit(f"{video_path}: A caption boundary falls outside the sampled window.")

        caption_start = refine_boundary(
            video_path, Path(frame_dir), first_match, expected_normalized, start=True,
        )
        caption_end = refine_boundary(
            video_path, Path(frame_dir), last_match, expected_normalized, start=False,
        )

    if caption_start is None or caption_end is None or caption_end <= caption_start:
        caption_start = caption_end = None
        print("Caption timing could not be established from the decoded frames.")
    else:
        print(f"Estimated caption window:{caption_start:g}s to {caption_end:g}s")
    continuity_frames = 0
    if caption_start is not None:
        continuity_frames = require_caption_continuity(
            video_path, caption_start, caption_end, expected_normalized
        )
    if file_sha256(video_path) != source_hash:
        raise SystemExit("Source video changed during scanning.")

    case = {
        "source_video": str(Path(video_path).resolve()),
        "source_sha256": source_hash,
        "caption_continuity": {
            "method": "OCR on every decoded frame between established boundaries",
            "checked_frames": continuity_frames,
            "status": "checked" if continuity_frames else "not_established",
        },
        "narration_windows": sound_windows,
        "narration_start": sound_windows[0][0],
        "narration_end": sound_windows[-1][1],
        "text_start": caption_start,
        "text_end": caption_end,
        "expected_text": expected,
        "observed_text": matches[first_match],
    }
    output_path.write_text(
        json.dumps(case, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
