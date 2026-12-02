import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp

from evidence_integrity import check_plan_source
from caption_text import normalize_text
from repair_validation import validate_repair_plan
from scan_caption import get_duration

def main():
    project = Path(__file__).resolve().parent
    plan_path = (
        Path(sys.argv[1]).resolve()
        if len(sys.argv) > 1
        else project / "repair_plan_example.json"
    )
    plan = json.loads(plan_path.read_text(encoding="utf-8"))

    source = (plan_path.parent / plan["source_video"]).resolve()
    source_hash = check_plan_source(plan, source)
    duration = get_duration(str(source))
    validate_repair_plan(plan,duration)

    if len(plan["repairs"]) != 1:
        raise ValueError("This pipeline currently supports one repair.")

    runs = project / "runs"
    runs.mkdir(exist_ok=True)
    run_dir = Path(mkdtemp(prefix="preview-", dir=runs))

    # Keep a separate input, plan, output, and report for every run.
    shutil.copyfile(source, run_dir / "late_text_test.mp4")
    if check_plan_source(plan, run_dir / "late_text_test.mp4") != source_hash:
        raise ValueError("Source changed while preparing the run.")
    plan["source_video"] = "late_text_test.mp4"
    plan["source_sha256"] = source_hash

    saved_plan = run_dir / "plan.json"
    saved_plan.write_text(
        json.dumps(plan, indent=2),
        encoding="utf-8",
    )

    print(f"Run folder: {run_dir}", flush=True)

    subprocess.run(
        [
            sys.executable,
            str(project / "render_preview.py"),
            str(saved_plan),
            str(run_dir / "preview.mp4"),
        ],
        cwd=run_dir,
        check=True,
        timeout=360,
    )

    subprocess.run(
        [
          sys.executable,
          str(project / "verify_preview.py"),
          "preview.mp4",
          str(saved_plan),
        ],
        cwd=run_dir,
        check=True,
        timeout=900,
    )
    report = json.loads(
        (run_dir / "preview_verification.json").read_text(
            encoding="utf-8"
        )
    )
    if report.get("passed") is not True:
        raise ValueError("Verification did not confirm success.")

    print("PASS: preview rendered and demo checks passed.")
    print(f"Video: {run_dir / "preview.mp4"}")
    print(f"Evidence; {run_dir / "preview_verification.json"}")

if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            f"Pipeline stopped: a step exited with code { error.returncode}."
        )
    except subprocess.TimeoutExpired:
        raise SystemExit("Pipeline stopped: a step timed out.")
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"Pipeline stopped: {error}")

