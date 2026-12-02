"""Recover interrupted jobs only after the operator has stopped the worker."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select
from agentproof.config import Settings
from agentproof.db import Database, Job, Plan, Approval, AuditEvent, now
settings=Settings.load();db=Database(settings.database_url)
with db.session() as s:
    jobs=s.scalars(select(Job).where(Job.status=='running')).all()
    if not jobs:raise SystemExit('No interrupted running jobs to recover.')
    for job in jobs:print(job.id,job.kind,job.started_at)
if input('Stop the worker first. Type WORKER STOPPED to mark these jobs failed: ')!='WORKER STOPPED':
    raise SystemExit('No jobs changed.')
with db.session() as s:
    jobs=s.scalars(select(Job).where(Job.status=='running').with_for_update()).all()
    for job in jobs:
        job.status='failed';job.error='Interrupted worker; recovered by local operator.';job.finished_at=now()
        if job.payload.get('plan_id'):
            plan=s.get(Plan,job.payload['plan_id'])
            if plan:
                approval=s.scalar(select(Approval).where(Approval.plan_id==plan.id))
                plan.status='approval_recorded_export_failed' if approval else 'render_failed' if job.kind=='render' else 'approval_failed'
        s.add(AuditEvent(video_id=job.video_id,action='interrupted_job_recovered',data={'job_id':job.id}))
print('Recovered jobs retained as failed records. Restart the worker. Retry analysis/agent jobs in the UI; create a new plan for failed rendering.')
