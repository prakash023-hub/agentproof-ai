import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from evidence_integrity import check_plan_source


def file_hash(path):
    digest = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def main():
    if len(sys.argv) != 4:
        raise ValueError(
            "Usage: python3 record_approval.py PLAN.json PREVIEW.mp4 REVIEWER"
        )

    plan_path = Path(sys.argv[1]).resolve()
    preview_path = Path(sys.argv[2]).resolve()
    reviewer = sys.argv[3].strip()

    if not reviewer:
        raise ValueError("Reviewer name must not be empty.")

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    source = (plan_path.parent / plan["source_video"]).resolve()

    output = preview_path.with_suffix(".approval.json")

    if output.exists():
        raise ValueError("An approval record already exists for this filename.")

    files = {
        "source": source,
        "plan": plan_path,
        "preview": preview_path,
    }
    check_plan_source(plan, source)
    before = {name: file_hash(path) for name, path in files.items()}

    confirmation = input(
        "Have you reviewed this preview and approve this edit? Type APPROVE: "
    )

    if confirmation != "APPROVE":
        raise ValueError("Approval was not recorded.")

    verifier = Path(__file__).with_name("verify_preview.py")

    with TemporaryDirectory(prefix="ccn-approval-verify-") as folder:
        report_path = Path(folder) / "verification.json"
        subprocess.run(
            [sys.executable, str(verifier), str(preview_path), str(plan_path), str(report_path)],
            check=True, timeout=900,
        )
        report_bytes = report_path.read_bytes()
        report = json.loads(report_bytes)

    after = {name: file_hash(path) for name, path in files.items()}

    if before != after:
        raise ValueError("Files changed during approval. Review them again.")

    if report.get("passed") is not True:
        raise ValueError("Verification did not pass.")

    record = {
        "schema_version": "1.0",
        "decision": "approved",
        "scope": "Caption-overlay preview and current verification checks",
        "reviewer": reviewer,
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "files": {
            name: {"path": str(path), "sha256": after[name]}
            for name, path in files.items()
        },
        "verification_report_sha256": hashlib.sha256(report_bytes).hexdigest(),
        "verification_report_json": report_bytes.decode("utf-8"),
        "verification": report,
    }

    with output.open("x", encoding="utf-8") as file:
        json.dump(record, file, indent=2)

    print(f"Approval recorded: {output}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError:
        raise SystemExit("Approval stopped: verification failed.")
    except subprocess.TimeoutExpired:
        raise SystemExit("Approval stopped: verification timed out.")
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"Approval stopped: {error}")
