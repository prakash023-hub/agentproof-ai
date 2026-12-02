import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from caption_layout import parse_layout
from case_validation import validate_time
from scan_caption import file_sha256, get_duration


def main():
    if len(sys.argv) != 4:
        raise ValueError(
            "Usage: python extract_caption_layout.py "
            "VIDEO SECOND OUTPUT.json"
        )

    video = Path(sys.argv[1]).resolve()
    second = float(sys.argv[2])
    output = Path(sys.argv[3]).resolve()

    validate_time(second, "Frame time")

    if output.suffix.lower() != ".json":
        raise ValueError("Output must end with .json.")
    if output.exists():
        raise ValueError("Output already exists.")

    source_hash = file_sha256(video)
    if second >= get_duration(str(video)):
        raise ValueError("Frame time must be inside the video.")

    with TemporaryDirectory(prefix="ccn-layout-") as folder:
        frame = Path(folder) / "frame.png"
        tsv = Path(folder) / "layout.tsv"

        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin",
                "-ss", str(second), "-i", str(video),
                "-map", "0:v:0", "-frames:v", "1",
                "-update", "1", str(frame),
            ],
            capture_output=True,
            check=True,
            timeout=120,
        )

        result = subprocess.run(
            ["tesseract", str(frame), "stdout", "--psm", "6", "tsv"],
            capture_output=True,
            check=True,
            timeout=60,
        )

        tsv.write_bytes(result.stdout)
        report = parse_layout(tsv)
        report["source_video"] = str(video)
        report["source_sha256"] = source_hash
        report["requested_frame_time_sec"] = second
        report["frame_sha256"] = hashlib.sha256(
            frame.read_bytes()
        ).hexdigest()

    if file_sha256(video) != source_hash:
        raise ValueError("Source video changed during extraction.")

    with output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)

    print(f"Source-bound layout evidence saved: {output}")
    print(f"Detected text: {report['detected_text']}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            error.stderr.decode("utf-8", errors="replace").strip()
        )
    except subprocess.TimeoutExpired:
        raise SystemExit("Layout extraction timed out.")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Layout extraction failed: {error}")