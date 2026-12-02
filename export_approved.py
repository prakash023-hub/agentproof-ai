import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from record_approval import file_hash


def main():
    if len(sys.argv) not in (3, 4):
        raise ValueError(
            "Usage: python export_approved.py "
            "APPROVAL.json OUTPUT.zip [REVIEW.json]"
        )

    approval_path = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()

    if output.suffix.lower() != ".zip":
        raise ValueError("Output must end with .zip.")
    if output.exists():
        raise ValueError("Output already exists. Choose a new filename.")

    approval_bytes = approval_path.read_bytes()
    record = json.loads(approval_bytes)

    if record.get("decision") != "approved":
        raise ValueError("The record does not contain an approval.")
    if record["verification"].get("passed") is not True:
        raise ValueError("The recorded verification did not pass.")

    verification_text = record.get("verification_report_json")
    if verification_text is None:
        # Previous verifier used precisely this serialization.
        verification_text = json.dumps(record["verification"], indent=2)
    if not isinstance(verification_text, str):
        raise ValueError("Invalid recorded verification bytes.")
    verification_bytes = verification_text.encode("utf-8")
    if hashlib.sha256(verification_bytes).hexdigest() != record.get("verification_report_sha256"):
        raise ValueError("Verification report does not match its recorded hash.")
    if json.loads(verification_bytes) != record["verification"]:
        raise ValueError("Embedded verification disagrees with recorded bytes.")

    names = {
        "source": "original.mp4",
        "plan": "repair_plan.json",
        "preview": "reviewed_preview.mp4",
    }

    with TemporaryDirectory(prefix="ccn-export-") as folder:
        staged = Path(folder)

        for name, archive_name in names.items():
            evidence = record["files"][name]
            source = Path(evidence["path"])
            target = staged / archive_name

            with source.open("rb") as reader, target.open("wb") as writer:
                while chunk := reader.read(1024 * 1024):
                    writer.write(chunk)

            if file_hash(target) != evidence["sha256"]:
                raise ValueError(
                    f"{name} differs from its approved version."
                )

        plan = json.loads(
            (staged / "repair_plan.json").read_text(encoding="utf-8")
        )
        extra_files = {}

        if len(sys.argv) == 4:
            review_bytes = Path(sys.argv[3]).read_bytes()
            review_hash = hashlib.sha256(review_bytes).hexdigest()

            if review_hash != plan.get("review_report_sha256"):
                raise ValueError(
                    "Review report does not match the approved plan."
                )

            review = json.loads(review_bytes)
            approved_source_hash = record["files"]["source"]["sha256"]

            for evidence in [
                review,
                review["caption_evidence"],
                review["speech_evidence"],
            ]:
                if evidence.get("source_sha256") != approved_source_hash:
                    raise ValueError(
                        "Review evidence does not match the approved source."
                    )

            extra_files["review_report.json"] = review_bytes
            extra_files["transcript_snapshot.json"] = json.dumps(
                review["speech_evidence"],
                indent=2,
                allow_nan=False,
            ).encode("utf-8")
            extra_files["caption_snapshot.json"] = json.dumps(
                review["caption_evidence"],
                indent=2,
                allow_nan=False,
            ).encode("utf-8")

        elif plan.get("review_report_sha256"):
            raise ValueError(
                "This plan references a review report. "
                "Supply REVIEW.json as the final argument."
            )

        with ZipFile(output, "x", compression=ZIP_DEFLATED) as archive:
            for archive_name in names.values():
                archive.write(staged / archive_name, archive_name)

            archive.writestr("approval.json", approval_bytes)
            archive.writestr(
                "verification.json",
                verification_bytes,
            )

            for archive_name, content in extra_files.items():
                archive.writestr(archive_name, content)

    print(f"Approved preview bundle exported: {output}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Export stopped: {error}")