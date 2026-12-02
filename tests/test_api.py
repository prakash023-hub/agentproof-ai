import json
import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from agentproof.api import create_app
from agentproof.config import Settings
from agentproof.db import Database, Base, Job, Plan, Approval, Verification, AgentRun
from agentproof.worker import process_one

ROOT=Path(__file__).resolve().parents[1]
TOKEN='test-token-with-at-least-24-characters'


@pytest.fixture
def system(tmp_path):
    # TEST_DATABASE_URL enables the same tests against an actual PostgreSQL instance.
    url=os.environ.get('TEST_DATABASE_URL',f'sqlite:///{tmp_path}/test.db')
    db=Database(url)
    if os.environ.get('TEST_DATABASE_URL'):
        Base.metadata.drop_all(db.engine)
    settings=Settings(url,tmp_path/'storage',TOKEN,os.sys.executable)
    with TestClient(create_app(settings,db)) as client:
        client.headers['Authorization']='Bearer '+TOKEN
        yield client,db,settings
    if os.environ.get('TEST_DATABASE_URL'):
        Base.metadata.drop_all(db.engine)
    db.engine.dispose()


def upload(client):
    r=client.post('/api/videos',files={'file':('late.mp4',(ROOT/'fixtures/late_text_test.mp4').read_bytes(),'video/mp4')})
    assert r.status_code==201,r.text
    return r.json()['id']


def imported(client):
    id=upload(client)
    report=json.loads((ROOT/'fixtures/review.json').read_text())
    r=client.post(f'/api/videos/{id}/review',json={'report':report})
    assert r.status_code==200,r.text
    return id


def test_auth_and_upload_validation(system):
    client,db,settings=system
    assert client.get('/api/videos',headers={'Authorization':'Bearer wrong'}).status_code==401
    assert client.get('/api/health').status_code==200
    assert client.post('/api/videos',files={'file':('x.txt',b'bad')}).status_code==422
    assert client.post('/api/videos',files={'file':('x.mp4',b'bad')}).status_code==422
    id=upload(client)
    assert client.get(f'/api/videos/{id}/media').status_code==200


def test_mismatched_review_and_invalid_timing(system):
    client,db,settings=system;id=upload(client)
    r=json.loads((ROOT/'fixtures/review.json').read_text());r['source_sha256']='0'*64
    assert client.post(f'/api/videos/{id}/review',json={'report':r}).status_code==422
    assert client.post(f'/api/videos/{id}/plans',json={'start_sec':12,'end_sec':14}).status_code==409
    r=json.loads((ROOT/'fixtures/review.json').read_text())
    assert client.post(f'/api/videos/{id}/review',json={'report':r}).status_code==200
    assert client.post(f'/api/videos/{id}/plans',json={'start_sec':14,'end_sec':12}).status_code==422
    assert client.post(f'/api/videos/{id}/plans',json={'start_sec':12,'end_sec':99}).status_code==422


def test_agent_job_persists_and_wrong_source_fails(system):
    client,db,settings=system;id=imported(client)
    r=client.post(f'/api/videos/{id}/agent',json={'mode':'deterministic'})
    assert r.status_code==202
    assert process_one(db,settings)
    detail=client.get(f'/api/videos/{id}').json()
    assert detail['jobs'][0]['status']=='completed' and detail['agent']['status']=='needs_review'
    assert len(detail['findings'])==5
    assert client.post(f'/api/videos/{id}/agent',json={'mode':'gemini'}).status_code==422
    assert len(client.get(f'/api/videos/{id}/events').json())>=4


@pytest.mark.media
def test_full_review_repair_approval_export(system):
    client,db,settings=system;id=imported(client)
    r=client.post(f'/api/videos/{id}/plans',json={'start_sec':12,'end_sec':14})
    assert r.status_code==201,r.text
    plan_id=r.json()['id']
    approve={'reviewer':'AUTOMATED API TEST ONLY','confirmation':'APPROVE','reviewed_preview':True}
    assert client.post(f'/api/plans/{plan_id}/approve',json=approve).status_code==409
    r=client.post(f'/api/plans/{plan_id}/render');assert r.status_code==202
    assert client.post(f'/api/plans/{plan_id}/render').status_code==409
    assert process_one(db,settings)
    detail=client.get(f'/api/videos/{id}').json()
    assert detail['plans'][0]['status']=='verified',detail['jobs']
    assert client.get(f'/api/plans/{plan_id}/verification').json()['passed'] is True
    assert client.get(f'/api/plans/{plan_id}/bundle').status_code==409
    assert client.post(f'/api/plans/{plan_id}/approve',json={**approve,'reviewed_preview':False}).status_code==422
    assert client.post(f'/api/plans/{plan_id}/approve',json=approve).status_code==202
    assert process_one(db,settings)
    detail=client.get(f'/api/videos/{id}').json()
    assert detail['plans'][0]['status']=='approved',detail['jobs']
    bundle=client.get(f'/api/plans/{plan_id}/bundle')
    assert bundle.status_code==200 and bundle.content[:2]==b'PK'
    import io,zipfile,hashlib
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as z:
        approval=json.loads(z.read('approval.json'))
        assert hashlib.sha256(z.read('verification.json')).hexdigest()==approval['verification_report_sha256']
        assert len(z.namelist())==8
    with db.session() as s:
        assert s.scalar(select(Approval).where(Approval.plan_id==plan_id))
        assert s.scalar(select(Verification).where(Verification.plan_id==plan_id))


def test_stored_source_change_stops_worker(system):
    client,db,settings=system;id=imported(client)
    client.post(f'/api/videos/{id}/agent',json={'mode':'deterministic'})
    source=next((settings.storage/'videos'/id).glob('source.*'));source.write_bytes(b'changed')
    assert process_one(db,settings)
    detail=client.get(f'/api/videos/{id}').json()
    assert detail['jobs'][0]['status']=='failed' and 'changed' in detail['jobs'][0]['error']
    assert client.get(f'/api/videos/{id}/media').status_code==409


def test_changed_review_invalidates_agent_and_unrendered_plan(system):
    client,db,settings=system;id=imported(client)
    client.post(f'/api/videos/{id}/agent',json={'mode':'deterministic'});process_one(db,settings)
    plan=client.post(f'/api/videos/{id}/plans',json={'start_sec':12,'end_sec':14}).json()
    changed=json.loads((ROOT/'fixtures/review.json').read_text());changed['scope']='New review snapshot'
    assert client.post(f'/api/videos/{id}/review',json={'report':changed}).status_code==200
    detail=client.get(f'/api/videos/{id}').json()
    assert detail['agent'] is None and detail['plans'][0]['current_review_matches'] is False
    assert client.post(f"/api/plans/{plan['id']}/render").status_code==409
