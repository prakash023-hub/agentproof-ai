"""Actual scan/layout/contrast orchestration; ASR boundary uses recorded fixture output."""
import copy
import json
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from agentproof.api import create_app
from agentproof.config import Settings
from agentproof.db import Database
from agentproof.worker import process_one
import agentproof.worker as worker
ROOT=Path(__file__).resolve().parents[1]


def test_analysis_pipeline_with_recorded_asr(tmp_path,monkeypatch):
    url=f'sqlite:///{tmp_path}/analysis.db';db=Database(url)
    settings=Settings(url,tmp_path/'storage','recorded-asr-test-token-24-characters',sys.executable)
    original=worker.command
    def boundary(script,args,cwd,**kwargs):
        if script=='transcribe_video.py':
            speech=json.loads((ROOT/'late_text_test.transcript.json').read_text())
            speech['source_video']=str(args[0])
            Path(args[0]).with_suffix('.transcript.json').write_text(json.dumps(speech))
            return None
        return original(script,args,cwd,**kwargs)
    monkeypatch.setattr(worker,'command',boundary)
    with TestClient(create_app(settings,db)) as client:
        client.headers['Authorization']='Bearer '+settings.token
        video=client.post('/api/videos',files={'file':('fixture.mp4',(ROOT/'fixtures/late_text_test.mp4').read_bytes(),'video/mp4')}).json()['id']
        response=client.post(f'/api/videos/{video}/analyze',json={'expected_text':'May cause dizziness'})
        assert response.status_code==202
        assert process_one(db,settings)
        detail=client.get(f'/api/videos/{video}').json()
        assert detail['jobs'][0]['status']=='completed',detail['jobs']
        assert detail['report']['comparison']['estimated_coverage_percent']==0
        assert detail['report']['layout_evidence']['detected_text']=='May cause dizziness'
        assert 'contrast_evidence' in detail['report'], detail['jobs']
        assert 1<=detail['report']['contrast_evidence']['estimated_contrast_ratio']<=21
        assert detail['report']['assessment_coverage']['speech_timing_accuracy']=='not_validated'
