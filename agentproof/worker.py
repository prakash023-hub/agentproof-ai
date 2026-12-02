"""Durable PostgreSQL job worker. One job is executed outside its claim transaction."""
import json
import time
from pathlib import Path
from sqlalchemy import select
from agentproof.agent import run_agent
from agentproof.config import ROOT, Settings
from agentproof.db import Database, Job, Video, Plan, Verification, Approval, AgentRun, AuditEvent, now
from agentproof.services import command, safe_path, save_review, verify_source, write_json
from build_review_report import build_report
from review_coverage import summarize_coverage


def process_one(db, settings):
    with db.session() as session:
        job = session.scalar(select(Job).where(Job.status == "queued").order_by(Job.created_at).with_for_update(skip_locked=True).limit(1))
        if job is None:
            return False
        job.status = "running"
        job.started_at = now()
        job_id = job.id
    try:
        with db.session() as session:
            job = session.get(Job, job_id)
            video = session.get(Video, job.video_id)
            source = verify_source(video, settings)
            payload = job.payload
            kind = job.kind
            video_id = video.id
            report = video.report
        workspace = settings.storage / "jobs" / job_id
        workspace.mkdir(parents=True, exist_ok=False)
        result = {}
        if kind == "analysis":
            # Every job has private names. The original upload is never overwritten.
            case_path = workspace / "case.json"
            command("scan_caption.py", [source, payload["expected_text"], case_path], workspace)
            local_video = workspace / ("input" + source.suffix)
            import shutil
            shutil.copy2(source, local_video)
            command("transcribe_video.py", [local_video], workspace, python=settings.asr_python)
            speech = json.loads(local_video.with_suffix(".transcript.json").read_text())
            case = json.loads(case_path.read_text())
            report = build_report(speech, case)
            report["assessment_coverage"] = summarize_coverage(report)
            base = workspace / "review_base.json"
            write_json(base, report)
            layout_file = workspace / "layout.json"
            if case["text_start"] is not None:
                second = (case["text_start"] + case["text_end"]) / 2
                command("extract_caption_layout.py", [source, second, layout_file], workspace)
                command("attach_layout.py", [base, layout_file, workspace / "review_layout.json"], workspace)
                report = json.loads((workspace / "review_layout.json").read_text())
                # Extract the identical requested frame again; its hash must match layout.
                import subprocess
                frame = workspace / "frame.png"
                subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(second), "-i", str(source),
                                "-map", "0:v:0", "-frames:v", "1", "-update", "1", str(frame)],
                               check=True, capture_output=True, timeout=120)
                try:
                    command("caption_contrast.py", [frame, layout_file, workspace / "contrast.json"], workspace)
                    command("attach_contrast.py", [workspace / "review_layout.json", workspace / "contrast.json", workspace / "review_final.json"], workspace)
                    report = json.loads((workspace / "review_final.json").read_text())
                except ValueError as error:
                    # Complex backgrounds are explicitly unassessed; never synthesize a contrast verdict.
                    result["contrast_note"] = str(error)
            with db.session() as session:
                video = session.get(Video, video_id)
                verify_source(video, settings)
                save_review(session, video, report)
            result.update({"status": "needs_review", "findings": len(report["findings"])})
        elif kind == "agent":
            if report is None:
                raise ValueError("No review evidence is available.")
            result = run_agent(report, payload["mode"], payload["send_evidence_to_model"])
            with db.session() as session:
                session.add(AgentRun(video_id=video_id, data=result))
        elif kind in {"render", "approval", "export"}:
            with db.session() as session:
                plan = session.get(Plan, payload["plan_id"])
                folder = safe_path(settings.storage, plan.directory)
            if kind == "render":
                # A failed render is never retried onto an existing file. Propose a fresh plan.
                command("render_preview.py", [folder / "plan.json", folder / "preview.mp4"], workspace)
                try:
                    command("verify_preview.py", [folder / "preview.mp4", folder / "plan.json", folder / "verification.json"], workspace)
                finally:
                    if (folder / "verification.json").exists():
                        verification = json.loads((folder / "verification.json").read_text())
                        with db.session() as session:
                            session.add(Verification(plan_id=plan.id, data=verification))
                with db.session() as session:
                    session.get(Plan, plan.id).status = "verified"
                result = {"plan_id": plan.id, "status": "verified"}
            elif kind == "approval":
                command("record_approval.py", [folder / "plan.json", folder / "preview.mp4", payload["reviewer"].strip()], workspace, stdin="APPROVE\n")
                approval_path = folder / "preview.approval.json"
                approval = json.loads(approval_path.read_text())
                with db.session() as session:
                    session.add(Approval(plan_id=plan.id, reviewer=payload["reviewer"].strip(), data=approval))
                    session.add(AuditEvent(video_id=video_id, action="reviewer_approved", data={"plan_id": plan.id, "reviewer": payload["reviewer"].strip(), "scope": approval["scope"]}))
                command("export_approved.py", [approval_path, folder / "approved_bundle.zip", folder / "review.json"], workspace)
                with db.session() as session:
                    session.get(Plan, plan.id).status = "approved"
                result = {"plan_id": plan.id, "status": "approved", "export": "ready"}
            elif kind == "export":
                command("export_approved.py", [folder / "preview.approval.json", workspace / "approved_bundle.zip", folder / "review.json"], workspace)
                import os
                os.replace(workspace / "approved_bundle.zip", folder / "approved_bundle.zip")
                with db.session() as session:
                    session.get(Plan, plan.id).status = "approved"
                result = {"plan_id": plan.id, "status": "approved", "export": "ready"}
        else:
            raise ValueError("Unsupported job kind.")
        with db.session() as session:
            item = session.get(Job, job_id)
            item.status, item.result, item.finished_at = "completed", result, now()
            session.add(AuditEvent(video_id=video_id, action="job_completed", data={"job_id": job_id, "kind": kind}))
    except Exception as error:
        with db.session() as session:
            item = session.get(Job, job_id)
            item.status = "failed"
            item.error = str(error)[:2000]
            item.finished_at = now()
            if item.payload.get("plan_id") and item.kind in {"render", "approval", "export"}:
                plan = session.get(Plan, item.payload["plan_id"])
                if plan is not None:
                    recorded = session.scalar(select(Approval).where(Approval.plan_id == plan.id))
                    plan.status = ("render_failed" if item.kind == "render" else
                                   "approval_recorded_export_failed" if recorded else "approval_failed")
            session.add(AuditEvent(video_id=item.video_id, action="job_failed", data={"job_id": job_id, "error": item.error}))
    return True


def main():
    settings = Settings.load()
    db = Database(settings.database_url)
    db.initialize()
    settings.storage.mkdir(parents=True, exist_ok=True)
    print("AgentProof worker ready. Press Ctrl+C to stop.", flush=True)
    try:
        while True:
            if not process_one(db, settings):
                time.sleep(1)
    except KeyboardInterrupt:
        print("Worker stopped; queued jobs remain in the database.")
    finally:
        db.engine.dispose()


if __name__ == "__main__":
    main()
