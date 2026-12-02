import json
from pathlib import Path
from fastapi.testclient import TestClient
from agentproof.api import create_app
from agentproof.config import Settings
from agentproof.db import Database, Video, Plan, Job, Approval
from agentproof.services import save_review
from evidence_integrity import file_sha256
ROOT=Path(__file__).resolve().parents[1]


def test_export_retry_preserves_recorded_approval(tmp_path):
    db=Database(f'sqlite:///{tmp_path}/recovery.db')
    settings=Settings(f'sqlite:///{tmp_path}/recovery.db',tmp_path/'storage','long-test-token-with-24-characters','python')
    with TestClient(create_app(settings,db)) as client:
        client.headers['Authorization']='Bearer '+settings.token
        source=ROOT/'fixtures/late_text_test.mp4'
        with db.session() as session:
            video=Video(id='video',filename='fixture.mp4',path=str(source),sha256=file_sha256(source),duration=25)
            session.add(video);session.flush()
            folder=settings.storage/'plans'/'plan';folder.mkdir(parents=True)
            (folder/'preview.approval.json').write_text('{"decision":"approved"}')
            plan=Plan(id='plan',video_id='video',status='approval_recorded_export_failed',data={},review_snapshot={},directory=str(folder))
            session.add(plan);session.flush();session.add(Approval(plan_id='plan',reviewer='TEST ONLY',data={'decision':'approved'}))
        assert client.get('/api/plans/plan/approval').status_code==200
        assert client.get('/api/plans/plan/bundle').status_code==409
        response=client.post('/api/plans/plan/export')
        assert response.status_code==202
        assert client.post('/api/plans/plan/export').status_code==409
        with db.session() as s:
            assert s.get(Plan,'plan').status=='export_queued'
            assert s.get(Job,response.json()['job_id']).kind=='export'
