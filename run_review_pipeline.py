import json
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp


def main():
    if len(sys.argv) != 5:
        raise ValueError(
            "Usage: python run_review_pipeline.py"
            "TRANSCRIPT.json CASE.json LAYOUT.json CONTRAST.json"
        )

    project = Path(__file__).resolve().parent

    # Read every input before creating the run folder
    inputs = [
        Path(argument).resolve().read_bytes()
        for argument in sys.argv[1:]
    ]

    runs = project / "runs"
    runs.mkdir(exist_ok=True)
    run = Path(mkdtemp(prefix="review-",dir=runs))
    print(f"Run folder: {run}", flush=True)

    names = [
        "transcript.json",
        "caption_case.json",
        "layout.json",
        "contrast.json",
    ]

    for name, content in zip(names, inputs):
        (run / name).write_bytes(content)
    stages = [
        (
            "build_review_report.py",
            "transcript.json",
            "caption_case.json",
            "review_base.json",
        ),
        (
            "attach_layout.py",
            "review_base.json",
            "layout.json",
            "review_layout.json",
        ),
        (
            "attach_contrast.py",
            "review_layout.json",
            "contrast.json",
            "review_final.json",
        ),
    ]

    for stage in stages:
        result = subprocess.run(
            [
                sys.executable,
                str(project / stage[0]),
                *stage[1:],
            ],
            cwd=run,
            capture_output=True,
            text=True,
            timeout=60,
        )

        (run / f"{stage[0]}.log").write_text(
            result.stdout + "\n" + result.stderr,
            encoding="utf-8",
        )

        if result.returncode != 0:
            raise ValueError(
                f"{stage[0]} failed. "
                f"{result.stderr.strip() or result.stdout.strip()}"
            )
        print(result.stdout.strip(),flush=True)

    final_path = run / "review_final.json"
    report = json.loads(final_path.read_text(encoding="utf-8"))

    if report ["status"] != "needs_review":
        raise ValueError("Unexpected final review status.")

    print("PASS: review evidence pipeline completed.")
    print(f"Final report: {final_path}")
    print("No video was changed.Human review remains required.")

if __name__ == "__main__":
    try:
        main()
    except subprocess.TimeoutExpired:
        raise SystemExit("Review pipeline timed out.")
    except (OSError, ValueError,KeyError,TypeError) as error:
        raise SystemExit(f"Review pipeline stopped: {error}")