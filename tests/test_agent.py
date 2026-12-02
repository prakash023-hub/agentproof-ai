import copy
import json
from pathlib import Path
import pytest
from agentproof.agent import run_agent, validate_advice, generate_json
from agentproof.schemas import Advice, Decision, Judge
import httpx

ROOT=Path(__file__).resolve().parents[1]


def report():
    return json.loads((ROOT/'fixtures/review.json').read_text())


def test_deterministic_agent_links_all_findings():
    r=report();result=run_agent(r)
    assert result['mode']=='deterministic' and result['status']=='needs_review'
    assert {d['finding_id'] for d in result['decisions']}=={f['id'] for f in r['findings']}
    assert sum(d['action']=='propose_caption_overlay' for d in result['decisions'])==1
    assert result['judge'] is None


def test_bad_evidence_holds_before_model():
    r=report();r['comparison']['estimated_coverage_percent']=100
    def forbidden(*args):raise AssertionError('Model must not be called')
    assert run_agent(r,'gemini',True,forbidden)['status']=='hold'


def test_gemini_requires_consent():
    with pytest.raises(ValueError,match='permission'):run_agent(report(),'gemini')


def test_unknown_finding_and_unsupported_action_rejected():
    r=report();advice=Advice.model_validate({'decisions':run_agent(r)['decisions']})
    advice.decisions[0].finding_id='invented'
    with pytest.raises(ValueError,match='exactly once'):validate_advice(advice,r)
    advice=Advice.model_validate({'decisions':run_agent(r)['decisions']})
    advice.decisions[0].action='propose_caption_overlay'
    with pytest.raises(ValueError,match='unsupported'):validate_advice(advice,r)


def test_gemini_judge_can_hold():
    r=report()
    def generator(schema,*args):
        return Advice.model_validate({'decisions':run_agent(r)['decisions']}) if schema is Advice else Judge(decision='hold',issues=['Review required'])
    result=run_agent(r,'gemini',True,generator)
    assert result['status']=='hold' and result['judge']['issues']==['Review required']
    assert [e['tool'] for e in result['trace']]==['self_audit','gemini_planner','validate_proposals','gemini_judge']


def test_gemini_http_adapter_and_blocked_output(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEY','test-key')
    monkeypatch.setenv('GEMINI_MODEL','configured-model')
    def transport(request):
        assert request.headers['x-goog-api-key']=='test-key'
        data=json.loads(request.content);assert data['generationConfig']['responseMimeType']=='application/json'
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"decision":"needs_review","issues":[]}'}]}}]})
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        assert generate_json(Judge,'test',{},client).decision=='needs_review'
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'candidates':[]}))) as client:
        with pytest.raises(ValueError,match='complete'):generate_json(Judge,'test',{},client)
