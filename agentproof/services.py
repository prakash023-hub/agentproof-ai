import hashlib
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
from sqlalchemy import delete, select
from agentproof.config import ROOT
from agentproof.db import AuditEvent, Finding, Job
from evidence_integrity import file_sha256
from self_audit import audit_report


def write_json(path, data):
    path = Path(path)
    path.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")


def safe_path(storage, path):
    result = Path(path).resolve()
    if not result.is_relative_to(storage.resolve()):
        raise ValueError("Artifact path is outside storage.")
    return result


def verify_source(video, settings):
    path = safe_path(settings.storage, video.path)
    if file_sha256(path) != video.sha256:
        raise ValueError("Stored source video changed; processing stopped.")
    return path


def command(script, args, cwd, python=sys.executable, stdin=None, timeout=900):
    allowed = {"scan_caption.py", "transcribe_video.py", "extract_caption_layout.py", "caption_contrast.py",
               "attach_layout.py", "attach_contrast.py", "propose_repair.py", "render_preview.py", "verify_preview.py", "record_approval.py", "export_approved.py"}
    if script not in allowed:
        raise ValueError("Tool is not allowlisted.")
    result = subprocess.run([python, str(ROOT / script), *map(str, args)], cwd=cwd,
                            input=stdin, capture_output=True, text=True, timeout=timeout)
    log = Path(cwd) / f"{script}.log"
    log.write_text(result.stdout + "\n" + result.stderr, encoding="utf-8")
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-1600:]
        raise ValueError(f"{script} failed: {detail}")
    return result


def save_review(session, video, report):
    audit = audit_report(report)
    if audit["decision"] != "ready_for_human_review":
        raise ValueError("Evidence audit failed: " + "; ".join(audit["problems"]))
    if report["source_sha256"] != video.sha256:
        raise ValueError("Review refers to a different source video.")
    video.report = report
    session.execute(delete(Finding).where(Finding.video_id == video.id))
    for finding in report["findings"]:
        session.add(Finding(video_id=video.id, finding_key=finding["id"], data=finding))
    session.add(AuditEvent(video_id=video.id, action="review_recorded", data={"findings": len(report["findings"]), "audit": audit}))


def queue(session, video_id, kind, payload):
    job = Job(id=str(uuid4()), video_id=video_id, kind=kind, status="queued", payload=payload)
    session.add(job)
    session.add(AuditEvent(video_id=video_id, action="job_queued", data={"job_id": job.id, "kind": kind}))
    return job


def active_job(session, video_id, kinds=None):
    query = select(Job).where(Job.video_id == video_id, Job.status.in_(["queued", "running"]))
    if kinds:
        query = query.where(Job.kind.in_(kinds))
    return session.scalar(query.limit(1))
