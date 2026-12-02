import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from PIL import Image,ImageDraw,ImageFont

from evidence_integrity import check_plan_source
from repair_validation import validate_repair_plan
from scan_caption import get_duration

def render_preview(plan_path,output_path):
    plan_path = Path(plan_path).resolve()
    output_path = Path(output_path).resolve()

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    source = (plan_path.parent / plan["source_video"]).resolve()

    if not source.is_file():
        raise ValueError(f"Video not found: {source}")
    if output_path == source:
        raise ValueError("Preview must not replace the original video.")
    if output_path.exists():
        raise ValueError("Output already exists. Choose a new filename.")
    if output_path.suffix.lower() != ".mp4":
        raise ValueError("Preview filename must end with .mp4.")
    source_hash = check_plan_source(plan, source)
    duration = get_duration(str(source))
    validate_repair_plan(plan,duration)

    if len(plan["repairs"]) != 1:
        raise ValueError("This first renderer supports one repair per preview.")
    repair = plan["repairs"][0]

    probe = subprocess.run(
        [
           "ffprobe","-v","error",
           "-select_streams","v:0",
           "-show_entries","stream=width,height",
           "-of","json",str(source), 
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )

    stream = json.loads(probe.stdout)['streams'][0]
    width = stream["width"]
    height = stream["height"]

    band_height = max(60, height // 5)
    font_size = max(16, height // 14)

    caption = Image.new("RGB",(width,band_height),"black")
    draw = ImageDraw.Draw(caption)
    font = ImageFont.load_default(size=font_size)

    text = repair["text"]

    if "\n" in text or "\r" in text:
        raise ValueError("This preview supports a single caption line.")
    bounds = draw.textbbox((0,0), text, font=font)
    text_width = bounds[2] - bounds[0]
    text_height = bounds[3] - bounds[1]

    if text_width > width - 40 or text_height > band_height - 20:
        raise ValueError("Caption does not fit. Shorten it or revise the layout.")
    draw.text(
        (width / 2, band_height / 2),
        text,
        font=font,
        fill="white",
        anchor='mm'
    )
    start = repair["start_sec"]
    end = repair["end_sec"]

    with TemporaryDirectory(prefix="ccn-render-") as temp_dir:
        image_path = Path(temp_dir) / "caption.png"
        caption.save(image_path)

        subprocess.run(
            [
                "ffmpeg","-v","error","-nostdin","-n",
                "-i",str(source),
                "-loop","1","-i",str(image_path),
                "-filter_complex",
                (
                    "[0:v:0][1:v:0]overlay="
                    "x=0:y=H-h:"
                    f"enable='gte(t,{start})*lt(t,{end})'[v]"
                ),
                "-map","[v]",
                "-map", "0:a?",
                "-c:v", "libx264",
                "-crf", "18",
                "-pix_fmt", "yuv420p",
                "-c:a", "copy",
                "-t", str(duration),
                "-movflags", "+faststart",
                str(output_path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=300,
        )
    if check_plan_source(plan, source) != source_hash:
        output_path.unlink(missing_ok=True)
        raise ValueError("Source video changed during rendering.")
    print(f"Preview created: {output_path}")
    print("Original video preserved. Review and recheck are next.")

if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(
            "Usage: python3 render_preview.py PLAN.json PREVIEW.mp4"
        )
    try:
        render_preview(sys.argv[1], sys.argv[2])
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Media tool failed: {error.stderr.strip()}")
    except subprocess.TimeoutExpired:
        raise SystemExit("Media processing timed out.")
    except (OSError, ValueError, KeyError, IndexError) as error:
        raise SystemExit(f"Preview failed;{error}")