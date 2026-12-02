import hashlib
import json
import secrets
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from agentproof.config import ROOT, Settings
from agentproof.agent import review_digest
from agentproof.db import Database, Video, Job, Plan, Finding, Verification, Approval, AgentRun, AuditEvent
from agentproof.schemas import AnalysisRequest, AgentRequest, PlanRequest, ApprovalRequest, ReviewRequest
from agentproof.services import active_job, command, queue, safe_path, save_review, verify_source, write_json
from evidence_integrity import file_sha256
from repair_validation import validate_repair_plan
from scan_caption import get_duration
from verify_preview import media_timing


def create_app(settings=None, database=None):
    config = settings or Settings.load()
    db = database or Database(config.database_url)

    @asynccontextmanager
    async def lifespan(app):
        config.storage.mkdir(parents=True, exist_ok=True)
        db.initialize()
        yield
        db.engine.dispose()

    app = FastAPI(title="AgentProof AI", version="1.0.0", lifespan=lifespan)
    app.state.db = db
    app.state.settings = config

    def authorize(authorization: str | None = Header(default=None)):
        supplied = authorization.removeprefix("Bearer ") if authorization else ""
        if not authorization or not authorization.startswith("Bearer ") or not secrets.compare_digest(supplied.encode("utf-8"), config.token.encode("utf-8")):
            raise HTTPException(401, "Enter the local APP_TOKEN to connect.")

    def video_for(session, video_id, lock=False):
        query = select(Video).where(Video.id == video_id)
        if lock:
            query = query.with_for_update()
        video = session.scalar(query)
        if video is None:
            raise HTTPException(404, "Video not found.")
        return video

    def plan_for(session, plan_id, lock=False):
        query = select(Plan).where(Plan.id == plan_id)
        if lock:
            query = query.with_for_update()
        plan = session.scalar(query)
        if plan is None:
            raise HTTPException(404, "Plan not found.")
        return plan

    def brief_video(v):
        return {"id": v.id, "filename": v.filename, "sha256": v.sha256,
                "duration": v.duration, "created_at": v.created_at, "has_review": v.report is not None}

    @app.get("/api/health")
    def health():
        return {"status": "ok", "scope": "Reviewer support; no regulatory certification"}

    @app.get("/api/videos", dependencies=[Depends(authorize)])
    def videos():
        with db.session() as session:
            return [brief_video(v) for v in session.scalars(select(Video).order_by(Video.created_at.desc()))]

    @app.post("/api/videos", status_code=201, dependencies=[Depends(authorize)])
    def upload(file: UploadFile = File(...)):
        name = Path((file.filename or "upload").replace("\\", "/")).name[:240]
        suffix = Path(name).suffix.lower()
        if suffix not in {".mp4", ".mov", ".mkv"}:
            raise HTTPException(422, "Upload an MP4, MOV or MKV video.")
        identity = str(uuid4())
        folder = config.storage / "videos" / identity
        folder.mkdir(parents=True)
        source = folder / ("source" + suffix)
        try:
            total = 0
            with source.open("xb") as handle:
                while chunk := file.file.read(1024 * 1024):
                    total += len(chunk)
                    if total > config.max_upload_bytes:
                        raise HTTPException(413, "Video exceeds the 25 MB upload limit.")
                    handle.write(chunk)
            if not total:
                raise ValueError("Uploaded video is empty.")
            duration = get_duration(str(source))
            if duration > config.max_duration:
                raise ValueError("This release supports videos up to 180 seconds.")
            media_timing(source)  # Require one video and one audio stream.
            with db.session() as session:
                v = Video(id=identity, filename=name, path=str(source), sha256=file_sha256(source), duration=duration)
                session.add(v)
                session.flush()
                session.add(AuditEvent(video_id=v.id, action="upload", data={"sha256": v.sha256, "bytes": total}))
                result = brief_video(v)
            return result
        except HTTPException:
            shutil.rmtree(folder)
            raise
        except (Exception, SystemExit) as error:
            shutil.rmtree(folder)
            raise HTTPException(422, "Video could not be validated. Require one video and one audio stream, up to 180 seconds.") from error
        finally:
            file.file.close()

    @app.get("/api/videos/{video_id}", dependencies=[Depends(authorize)])
    def detail(video_id: str):
        with db.session() as session:
            v = video_for(session, video_id)
            plans = session.scalars(select(Plan).where(Plan.video_id == v.id).order_by(Plan.created_at.desc())).all()
            jobs = session.scalars(select(Job).where(Job.video_id == v.id).order_by(Job.created_at.desc())).all()
            agent = session.scalar(select(AgentRun).where(AgentRun.video_id == v.id).order_by(AgentRun.created_at.desc()))
            return {**brief_video(v), "report": v.report,
                    "findings": [f.data for f in session.scalars(select(Finding).where(Finding.video_id == v.id))],
                    "jobs": [{"id": j.id, "kind": j.kind, "status": j.status, "error": j.error, "result": j.result} for j in jobs],
                    "plans": [{"id": p.id, "status": p.status, "data": p.data, "current_review_matches": bool(v.report and p.data.get("origin_review_sha256") == review_digest(v.report))} for p in plans],
                    "agent": agent.data if agent and v.report and agent.data.get("review_sha256") == review_digest(v.report) else None}

    @app.get("/api/videos/{video_id}/media", dependencies=[Depends(authorize)])
    def source_media(video_id: str):
        with db.session() as session:
            video = video_for(session, video_id)
            try:
                path = verify_source(video, config)
            except ValueError as error:
                raise HTTPException(409, str(error))
            return FileResponse(path)

    @app.post("/api/videos/{video_id}/review", dependencies=[Depends(authorize)])
    def import_review(video_id: str, body: ReviewRequest):
        try:
            encoded = json.dumps(body.report, allow_nan=False)
        except ValueError as error:
            raise HTTPException(422, "Review contains a non-finite number.") from error
        if len(encoded) > 2 * 1024 * 1024:
            raise HTTPException(413, "Review exceeds 2 MB.")
        with db.session() as session:
            video = video_for(session, video_id, True)
            if active_job(session, video_id):
                raise HTTPException(409, "Wait for the active job before replacing evidence.")
            try:
                verify_source(video, config)
                save_review(session, video, body.report)
            except (ValueError, OSError) as error:
                raise HTTPException(422, str(error))
            return {"status": "needs_review", "findings": len(body.report["findings"])}

    @app.post("/api/videos/{video_id}/analyze", status_code=202, dependencies=[Depends(authorize)])
    def analyze(video_id: str, body: AnalysisRequest):
        if not body.expected_text.strip():
            raise HTTPException(422, "Expected text must not be blank.")
        with db.session() as session:
            video_for(session, video_id, True)
            if active_job(session, video_id):
                raise HTTPException(409, "A job is already active for this video.")
            job = queue(session, video_id, "analysis", body.model_dump())
            return {"job_id": job.id, "status": job.status}

    @app.post("/api/videos/{video_id}/agent", status_code=202, dependencies=[Depends(authorize)])
    def agent(video_id: str, body: AgentRequest):
        if body.mode == "gemini" and not body.send_evidence_to_model:
            raise HTTPException(422, "Confirm that evidence may be sent to Gemini.")
        with db.session() as session:
            video = video_for(session, video_id, True)
            if video.report is None:
                raise HTTPException(409, "Analyze the video or import its reviewed evidence first.")
            if active_job(session, video_id):
                raise HTTPException(409, "Wait for the active job.")
            job = queue(session, video_id, "agent", body.model_dump())
            return {"job_id": job.id}

    @app.post("/api/videos/{video_id}/plans", status_code=201, dependencies=[Depends(authorize)])
    def propose(video_id: str, body: PlanRequest):
        with db.session() as session:
            video = video_for(session, video_id, True)
            if video.report is None or active_job(session, video_id):
                raise HTTPException(409, "A completed review is required and no job may be active.")
            folder = config.storage / "plans" / str(uuid4())
            folder.mkdir(parents=True)
            try:
                verify_source(video, config)
                report = json.loads(json.dumps(video.report))
                report["caption_evidence"]["source_video"] = str(Path(video.path).resolve())
                report_path = folder / "review.json"
                write_json(report_path, report)
                command("propose_repair.py", [report_path, body.start_sec, body.end_sec, folder / "plan.json"], folder, timeout=60)
                data = json.loads((folder / "plan.json").read_text())
                data["origin_review_sha256"] = review_digest(video.report)
                write_json(folder / "plan.json", data)
                validate_repair_plan(data, video.duration)
                plan = Plan(id=folder.name, video_id=video.id, data=data, review_snapshot=report, directory=str(folder))
                session.add(plan)
                session.add(AuditEvent(video_id=video.id, action="plan_proposed", data={"plan_id": plan.id, "timing_basis": data["timing_basis"]}))
                return {"id": plan.id, "status": plan.status or "proposed", "data": data}
            except (ValueError, OSError) as error:
                shutil.rmtree(folder)
                raise HTTPException(422, str(error))

    @app.post("/api/plans/{plan_id}/render", status_code=202, dependencies=[Depends(authorize)])
    def render(plan_id: str):
        with db.session() as session:
            plan = plan_for(session, plan_id, True)
            if plan.status != "proposed":
                raise HTTPException(409, "This plan cannot be rendered in its current state.")
            video = video_for(session, plan.video_id)
            if not video.report or plan.data.get("origin_review_sha256") != review_digest(video.report):
                raise HTTPException(409, "Review evidence changed. Prepare a new plan from the current review.")
            plan.status = "render_queued"
            job = queue(session, plan.video_id, "render", {"plan_id": plan.id})
            return {"job_id": job.id}

    @app.post("/api/plans/{plan_id}/approve", status_code=202, dependencies=[Depends(authorize)])
    def approve(plan_id: str, body: ApprovalRequest):
        if not body.reviewer.strip():
            raise HTTPException(422, "Reviewer name is required.")
        with db.session() as session:
            plan = plan_for(session, plan_id, True)
            if plan.status != "verified":
                raise HTTPException(409, "Only a verified preview can be submitted for approval.")
            video = video_for(session, plan.video_id)
            if not video.report or plan.data.get("origin_review_sha256") != review_digest(video.report):
                raise HTTPException(409, "Review evidence changed. Prepare a new plan from the current review.")
            plan.status = "approval_queued"
            job = queue(session, plan.video_id, "approval", {"plan_id": plan.id, **body.model_dump()})
            return {"job_id": job.id}

    @app.post("/api/plans/{plan_id}/export", status_code=202, dependencies=[Depends(authorize)])
    def retry_export(plan_id: str):
        with db.session() as session:
            plan = plan_for(session, plan_id, True)
            if plan.status != "approval_recorded_export_failed":
                raise HTTPException(409, "Only a recorded approval with failed export supports this action.")
            plan.status = "export_queued"
            job = queue(session, plan.video_id, "export", {"plan_id": plan.id})
            return {"job_id": job.id}

    @app.get("/api/plans/{plan_id}/{artifact}", dependencies=[Depends(authorize)])
    def artifact(plan_id: str, artifact: str):
        if artifact not in {"preview", "verification", "bundle", "approval"}:
            raise HTTPException(404, "Artifact not found.")
        with db.session() as session:
            plan = plan_for(session, plan_id)
            mapping = {"preview": "preview.mp4", "verification": "verification.json", "bundle": "approved_bundle.zip", "approval": "preview.approval.json"}
            if artifact == "bundle" and plan.status != "approved":
                raise HTTPException(409, "Approval and successful export are required.")
            if artifact == "approval" and session.scalar(select(Approval).where(Approval.plan_id == plan.id)) is None:
                raise HTTPException(409, "Approval has not been recorded.")
            path = safe_path(config.storage, Path(plan.directory) / mapping[artifact])
            if not path.is_file():
                raise HTTPException(404, "Artifact is not ready.")
            return FileResponse(path, filename=path.name if artifact != "preview" else None)

    @app.get("/api/videos/{video_id}/events", dependencies=[Depends(authorize)])
    def events(video_id: str):
        with db.session() as session:
            video_for(session, video_id)
            return [{"id": e.id, "action": e.action, "data": e.data, "created_at": e.created_at}
                    for e in session.scalars(select(AuditEvent).where(AuditEvent.video_id == video_id).order_by(AuditEvent.created_at))]

    @app.get("/api/jobs/{job_id}", dependencies=[Depends(authorize)])
    def job(job_id: str):
        with db.session() as session:
            item = session.get(Job, job_id)
            if item is None:
                raise HTTPException(404, "Job not found.")
            return {"id": item.id, "kind": item.kind, "status": item.status, "result": item.result, "error": item.error}

    @app.post("/api/jobs/{job_id}/retry", status_code=202, dependencies=[Depends(authorize)])
    def retry(job_id: str):
        with db.session() as session:
            item = session.scalar(select(Job).where(Job.id == job_id).with_for_update())
            if item is None:
                raise HTTPException(404, "Job not found.")
            video_for(session, item.video_id, True)
            if item.status != "failed" or item.kind not in {"analysis", "agent"}:
                raise HTTPException(409, "Only failed analysis/agent jobs support retry; propose a fresh plan for media retries.")
            if active_job(session, item.video_id):
                raise HTTPException(409, "An active job already exists.")
            new = queue(session, item.video_id, item.kind, item.payload)
            return {"job_id": new.id}

    frontend = ROOT / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="web")
    return app
