import hashlib
from pathlib import Path


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_sha256(value, name="Source hash"):
    if (not isinstance(value, str) or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)):
        raise ValueError(f"{name} must be a lowercase SHA-256 hash.")


def check_plan_source(plan, source):
    actual = file_sha256(source)
    recorded = plan.get("source_sha256")
    if recorded is None:
        if plan.get("review_report_sha256"):
            raise ValueError("A review-bound plan requires source_sha256.")
    else:
        validate_sha256(recorded)
        if actual != recorded:
            raise ValueError("Source video does not match the repair plan hash.")
    return actual
