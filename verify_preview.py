import hashlib
import re
import json
import math
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from evidence_integrity import check_plan_source, file_sha256
from repair_validation import validate_repair_plan
from caption_text import normalize_text
from PIL import Image, ImageChops, ImageStat

def run_tool(command):
    return subprocess.run(
        command,
        capture_output=True,
        check=True,
        timeout=120,
    )


def media_timing(video):
    result = run_tool([
        "ffprobe", "-v", "error",
        "-show_entries",
        "format=duration:stream=codec_type,start_time,duration",
        "-of", "json", str(video),
    ])
    data = json.loads(result.stdout)

    timing = {}
    for kind in ("video", "audio"):
        streams = [
            stream for stream in data["streams"]
            if stream["codec_type"] == kind
        ]
        if len(streams) != 1:
            raise ValueError(f"{video}: expected one {kind} stream.")

        stream = streams[0]
        timing[kind] = {
            key: float(stream[key])
            for key in ("start_time", "duration")
        }

        if not all(math.isfinite(v) for v in timing[kind].values()):
            raise ValueError(f"{video}: invalid timing metadata.")

    return timing


def audio_hash(video):
    result = run_tool([
        "ffmpeg", "-v", "error",
        "-i", str(video), "-map", "0:a:0",
        "-f", "s16le", "-acodec", "pcm_s16le", "-",
    ])

    if not result.stdout:
        raise ValueError(f"{video}: decoded audio is empty.")

    return hashlib.sha256(result.stdout).hexdigest()


def caption_matches(video, second, frame):
    run_tool([
        "ffmpeg", "-v", "error",
        "-ss", str(second), "-i", str(video),
        "-frames:v", "1", "-update", "1", str(frame),
    ])

    if not frame.is_file():
        raise ValueError(f"No frame produced at {second}s.")

    result = run_tool([
        "tesseract", str(frame), "stdout", "--psm", "7",
    ])
    return normalize_text(result.stdout.decode("utf-8"))

def check_outside_frames(original,preview,start,end,duration, expected=None, caption_results=None):
    results=[]
    with TemporaryDirectory(prefix="ccn-preserve-") as folder:
        root = Path(folder)
        decoded = []
        ocr_cache = {}

        for label,video in [
            ("original",original),
            ("preview",preview),
        ]:
            frame_dir = root / label
            frame_dir.mkdir()
            output = run_tool([
                "ffmpeg","-hide_banner","-nostats","-nostdin",
                "-i", str(video),
                "-map","0:v:0","-an",
                "-vf", "showinfo",
                "-fps_mode","passthrough",
                str(frame_dir / "%08d.png"),
            ])
            frames = sorted(frame_dir.glob("*.png"))
            log = output.stderr.decode("utf-8",errors="replace")

            timestamps = [
                float(value)
                for value in re.findall(
                    r"\bpts_time:([0-9.eE+-]+)", log
                )
            ]
            if not frames or len(frames) != len(timestamps):
                raise ValueError(
                    f"{label}: frames and timestamps could not be matches."
                )
            decoded.append(list(zip(timestamps,frames)))
        original_frames,preview_frames = decoded

        if len(original_frames) != len(preview_frames):
            raise ValueError("Original and preview frame counts differ.")
        for original_item,preview_item in zip(
            original_frames,preview_frames
        ):
            second,original_path = original_item
            preview_second,preview_path = preview_item
            if abs(second - preview_second) > 0.001:
                raise ValueError("Original and preview frame timing differs.")
            with Image.open(original_path) as image:
                before = image.convert("RGB")
            with Image.open(preview_path) as image:
                after = image.convert("RGB")

            if before.size != after.size:
                raise ValueError("Original and preview dimensions differ.")

            region = "full_frame"

            if start <= second < end:
                width,height = before.size
                band_height = max(60,height // 5)
                protected_height = height - band_height

                if protected_height <= 0:
                    raise ValueError("No protected region above caption.")
                if expected is not None:
                    band = after.crop((0, protected_height, width, height))
                    key = hashlib.sha256(band.tobytes()).hexdigest()
                    if key not in ocr_cache:
                        image_path = root / "caption_band.png"
                        band.save(image_path)
                        result = run_tool(["tesseract", str(image_path), "stdout", "--psm", "7"])
                        ocr_cache[key] = normalize_text(result.stdout.decode("utf-8"))
                    observed = ocr_cache[key]
                    caption_results.append({
                        "second": second, "expected_match": True,
                        "observed_text": observed, "passed": observed == expected,
                    })
                box = (0,0,width,protected_height)
                before = before.crop(box)
                after = after.crop(box)
                region = "above_caption_band"
            difference = ImageChops.difference(before,after)
            mean_error = sum(ImageStat.Stat(difference).mean) / 3

            results.append({
                "second": second,
                "region": region,
                "mean_absolute_pixel_error": mean_error,
                "threshold": 2.0,
                "passed": mean_error <= 2.0,
            })
    return results
def main():
    preview = Path(
        sys.argv[1] if len(sys.argv) > 1 else "repair_preview_v3.mp4").resolve(
    )

    plan_path = Path(
        sys.argv[2] if len(sys.argv) > 2 else "repair_plan_example.json").resolve(
    )
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    original = (plan_path.parent / plan["source_video"]).resolve()
    report_path = Path(sys.argv[3] if len(sys.argv) > 3 else "preview_verification.json").resolve()
    if report_path in (preview, plan_path, original):
        raise ValueError("Report must not overwrite an input.")
    report_path.unlink(missing_ok=True)

    source_hash = check_plan_source(plan, original)
    preview_hash = file_sha256(preview)
    plan_hash = file_sha256(plan_path)
    original_timing = media_timing(original)
    preview_timing = media_timing(preview)

    timing_matches = all(
        abs(original_timing[kind][key] - preview_timing[kind][key])
        <= 0.001
        for kind in ("video", "audio")
        for key in ("start_time", "duration")
    )

    original_audio = audio_hash(original)
    preview_audio = audio_hash(preview)

    duration = original_timing["video"]["duration"]
    validate_repair_plan(plan,duration)
    if len(plan["repairs"]) != 1:
        raise ValueError("This verifier currently supports one repair.")
    repair = plan["repairs"][0]
    start = repair["start_sec"]
    end = repair["end_sec"]
    expected = normalize_text(repair["text"])
    frame_results = []
    preservation_results = check_outside_frames(
        original, preview, start, end, duration, expected, frame_results
    )
    if (check_plan_source(plan, original) != source_hash
            or file_sha256(preview) != preview_hash
            or file_sha256(plan_path) != plan_hash):
        raise ValueError("Input files changed during verification.")
    passed = (
        bool(frame_results)
        and timing_matches
        and original_audio == preview_audio
        and all(item["passed"] for item in frame_results)
        and all(item["passed"] for item in preservation_results)
    )

    report = {
        "scope": "Controlled caption-overlay demo",
        "caption_verification": "OCR on every decoded frame in the repair interval",
        "source_sha256": source_hash,
        "preview_sha256": preview_hash,
        "plan_sha256": plan_hash,
        "original": str(original),
        "preview": str(preview),
        "timing_matches": timing_matches,
        "original_timing": original_timing,
        "preview_timing": preview_timing,
        "audio_samples_identical": original_audio == preview_audio,
        "original_audio_sha256": original_audio,
        "preview_audio_sha256": preview_audio,
        "frame_checks": frame_results,
        "passed": passed,
        "outside_frame_checks":preservation_results,
    }

    report_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )

    print(f"Report saved: {report_path}")
    print("PASS: all preview checks passed." if passed else
          "FAIL: inspect the verification report.")

    return 0 if passed else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            f"Verification tool failed: "
            f"{error.stderr.decode('utf-8', errors='replace').strip()}"
        )
    except subprocess.TimeoutExpired:
        raise SystemExit("Verification timed out.")
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"Verification failed: {error}")