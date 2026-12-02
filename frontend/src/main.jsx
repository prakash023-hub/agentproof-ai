import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { request, json, canApprove } from './api';
import './style.css';

function Media({ path, token, label }) {
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let cancelled = false, objectUrl;
    setUrl(''); setError('');
    request(path, token).then(r => r.blob()).then(blob => {
      objectUrl = URL.createObjectURL(blob);
      if (!cancelled) setUrl(objectUrl); else URL.revokeObjectURL(objectUrl);
    }).catch(e => { if (!cancelled) setError(e.message); });
    return () => { cancelled = true; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [path, token]);
  return <figure><figcaption>{label}</figcaption>{error ? <p className="error">{error}</p> : url ? <video controls preload="metadata" src={url} aria-label={label} /> : <p>Loading video…</p>}</figure>;
}

function App() {
  const [token, setToken] = useState(sessionStorage.getItem('agentproof-token') || '');
  const [connected, setConnected] = useState(false);
  const [videos, setVideos] = useState([]), [id, setId] = useState(''), [detail, setDetail] = useState(null);
  const [error, setError] = useState(''), [notice, setNotice] = useState(''), [busy, setBusy] = useState(false);
  const [expected, setExpected] = useState('May cause dizziness');
  const [start, setStart] = useState('12'), [end, setEnd] = useState('14');
  const [mode, setMode] = useState('deterministic'), [consent, setConsent] = useState(false);
  const [reviewer, setReviewer] = useState(''), [reviewed, setReviewed] = useState(false), [confirmation, setConfirmation] = useState('');
  const [events, setEvents] = useState([]);
  const file = useRef(), reviewFile = useRef();
  const selectedVideo = useRef(id);
  selectedVideo.current = id;
  const active = detail?.jobs.some(j => ['queued', 'running'].includes(j.status));
  const plan = detail?.plans[0];
  const refresh = useCallback(async () => {
    if (!connected) return;
    const list = await json('/videos', token); setVideos(list);
    if (id) {
      const next = await json(`/videos/${id}`, token);
      if (selectedVideo.current !== id) return;
      setDetail(next);
      const nextEvents = await json(`/videos/${id}/events`, token);
      if (selectedVideo.current === id) setEvents(nextEvents);
    }
  }, [connected, id, token]);
  useEffect(() => { refresh().catch(e => setError(e.message)); }, [refresh]);
  useEffect(() => {
    if (!active) return;
    const interval = setInterval(() => refresh().catch(e => setError(e.message)), 2000);
    return () => clearInterval(interval);
  }, [active, refresh]);
  useEffect(() => { setReviewed(false); setConfirmation(''); }, [plan?.id]);
  const act = async (task, message) => {
    setBusy(true); setError(''); setNotice('');
    try { await task(); setNotice(message); await refresh(); }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  };
  const connect = async e => {
    e.preventDefault(); setError('');
    try { const list = await json('/videos', token); sessionStorage.setItem('agentproof-token', token); setVideos(list); setConnected(true); }
    catch (e) { setError(e.message); }
  };
  const download = async (path, name) => {
    const response = await request(path, token), url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = name; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return <div className="app"><header><div className="brand"><span className="mark">AP</span><div>AGENTPROOF <span>AI</span><small>PHARMACEUTICAL VIDEO REVIEW & REPAIR</small></div></div><span className="scope">Reviewer support · Local workspace</span></header>
    <main><section className="intro"><p className="eyebrow">EVIDENCE BEFORE ACTION</p><h1>A clearer review.<br/><span>A repair you can verify.</span></h1><p>Find caption timing problems, prepare a focused edit, and keep the evidence behind every decision.</p></section>
      {!connected ? <form onSubmit={connect} className="panel connect"><h2>Connect to your workspace</h2><p>Paste APP_TOKEN from your local .env file. It stays in this browser tab’s session.</p><label>Workspace token<input type="password" value={token} onChange={e => setToken(e.target.value)} autoComplete="off" required /></label><button>Connect</button></form> : <div className="workspace"><aside className="panel sidebar"><div className="section-title"><h2>Video library</h2><button className="quiet" onClick={() => refresh().catch(e => setError(e.message))}>Refresh</button></div><p className="muted">MP4, MOV or MKV · 25 MB · 3 minutes</p><input type="file" accept=".mp4,.mov,.mkv" ref={file} aria-label="Choose video"/><button disabled={busy} onClick={() => act(async () => {
        if (!file.current.files[0]) throw new Error('Choose a video first.');
        const form = new FormData(); form.append('file', file.current.files[0]);
        const item = await (await request('/videos', token, {method:'POST', body:form})).json(); setId(item.id); setDetail(null);
      }, 'Video uploaded. Start analysis or import its saved evidence.')}>Upload video</button>
        <nav aria-label="Uploaded videos">{videos.map(v => <button key={v.id} className={`video-item ${id === v.id ? 'selected' : ''}`} onClick={() => {setId(v.id);setDetail(null);}}><strong>{v.filename}</strong><small>{v.duration.toFixed(1)}s · {v.has_review ? 'Evidence recorded' : 'Ready to analyze'}</small></button>)}</nav><button className="quiet" onClick={() => {sessionStorage.removeItem('agentproof-token');setConnected(false);setDetail(null);setToken('');}}>Disconnect</button></aside>
      <div className="content">{!detail ? <section className="panel empty"><h2>{id ? 'Loading video…' : 'Your next review starts here'}</h2><p>Select a video, or upload one to begin.</p><ol><li>Collect evidence</li><li>Review the findings</li><li>Preview and verify a repair</li><li>Approve and export</li></ol></section> : <>
        <section className="panel"><div className="section-title"><div><p className="eyebrow">CURRENT ASSET</p><h2>{detail.filename}</h2></div><span className="badge">{active ? 'Job in progress' : detail.report ? 'Needs human review' : 'Awaiting analysis'}</span></div><p className="hash">SHA-256 {detail.sha256}</p><Media path={`/videos/${id}/media`} token={token} label="Original video" />
          <label>Expected risk caption<input value={expected} maxLength={500} onChange={e => setExpected(e.target.value)}/></label><button disabled={busy || active || !expected.trim()} onClick={() => act(() => json(`/videos/${id}/analyze`, token, {expected_text: expected}), 'Analysis queued. The worker will scan, transcribe and collect presentation evidence.')}>Analyze video</button>
          <details><summary>Use existing source-bound evidence</summary><p>Import the final review JSON produced by your tested local pipeline. It must match this video’s hash and pass self-audit.</p><input ref={reviewFile} type="file" accept=".json" aria-label="Choose review JSON"/><button className="secondary" disabled={busy || active} onClick={() => act(async () => { const selected=reviewFile.current.files[0];if (!selected) throw new Error('Choose a review JSON file.');await json(`/videos/${id}/review`, token, {report: JSON.parse(await selected.text())}); }, 'Evidence imported and validated.')}>Import evidence</button></details>
        </section>
        {detail.report && <><section className="panel"><p className="eyebrow">01 / REVIEW EVIDENCE</p><h2>Findings, with their source</h2><div className="metrics"><div><strong>{detail.report.comparison?.estimated_coverage_percent.toFixed(1) ?? 'Unknown'}%</strong><span>Estimated speech coverage</span></div><div><strong>{detail.findings.length}</strong><span>Recorded findings</span></div><div><strong>Unreviewed</strong><span>Speech timing accuracy</span></div></div><p className="callout">An estimate is evidence for review. It is not a regulatory verdict.</p>{detail.findings.map(f => <details className="finding" key={f.id}><summary><span>{f.check.replaceAll('_',' ')}</span><span className="badge">{f.result.replaceAll('_',' ')}</span></summary><p>{f.description}</p><pre>{JSON.stringify(f.evidence,null,2)}</pre></details>)}<details><summary>Assessment coverage</summary><pre>{JSON.stringify(detail.report.assessment_coverage,null,2)}</pre></details></section>
        <section className="panel"><p className="eyebrow">02 / GUIDED TRIAGE</p><h2>Agent & self-audit</h2><p>The controller audits the evidence, references each finding, and limits suggestions to supported actions.</p><label>Planner mode<select value={mode} onChange={e => setMode(e.target.value)}><option value="deterministic">Deterministic · no model call</option><option value="gemini">Gemini planner + model judge</option></select></label>{mode === 'gemini' && <label className="check"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)}/>I allow recorded findings and measurements to be sent to Gemini.</label>}<button disabled={busy || active || (mode === 'gemini' && !consent)} onClick={() => act(() => json(`/videos/${id}/agent`,token,{mode,send_evidence_to_model:consent}), 'Agent job queued.')}>Run guided triage</button>{detail.agent && <><p className="badge">{detail.agent.mode} · {detail.agent.status}</p>{detail.agent.decisions.map(d => <article className="advice" key={d.finding_id}><strong>{d.finding_id} · {d.action.replaceAll('_',' ')}</strong><p>{d.reason}</p></article>)}<details><summary>Tool trace and judge output</summary><pre>{JSON.stringify(detail.agent,null,2)}</pre></details></>}</section>
        <section className="panel"><p className="eyebrow">03 / PREPARE A REPAIR</p><h2>Choose the caption interval</h2><p>Enter the timing you reviewed. The overlay adds text; it does not remove the existing caption. Only one caption overlay is supported per plan.</p><div className="two"><label>Start, seconds<input type="number" min="0" step="0.001" value={start} onChange={e=>setStart(e.target.value)}/></label><label>End, seconds<input type="number" min="0" step="0.001" value={end} onChange={e=>setEnd(e.target.value)}/></label></div><button disabled={busy || active || !start || !end || Number(end)<=Number(start)} onClick={() => act(() => json(`/videos/${id}/plans`,token,{start_sec:Number(start),end_sec:Number(end)}), 'Repair plan prepared. Rendering requires the next action.')}>Prepare repair plan</button></section></>}
        {plan && <section className="panel"><p className="eyebrow">04 / VERIFY & APPROVE</p><div className="section-title"><h2>Repair preview</h2><span className="badge">{plan.status.replaceAll('_',' ')}</span></div><details><summary>Repair manifest</summary><pre>{JSON.stringify(plan.data,null,2)}</pre></details>{!plan.current_review_matches && <p className="callout">This plan belongs to an earlier review snapshot. Its historical records remain available; prepare a new plan before further rendering or approval.</p>}{plan.status === 'proposed' && plan.current_review_matches && <button disabled={busy || active} onClick={()=>act(()=>json(`/plans/${plan.id}/render`,token,{}),'Rendering and verification queued.')}>Render & verify preview</button>}{['verified','approval_queued','approved','approval_failed'].includes(plan.status) && <><Media path={`/plans/${plan.id}/preview`} token={token} label="Repaired preview"/><button className="secondary" onClick={()=>act(()=>download(`/plans/${plan.id}/verification`,'verification.json'),'Verification downloaded.')}>Download verification</button></>}{plan.status === 'verified' && plan.current_review_matches && <div className="approval"><h3>Record your review</h3><label>Reviewer name<input value={reviewer} onChange={e=>setReviewer(e.target.value)} maxLength={160}/></label><label className="check"><input type="checkbox" checked={reviewed} onChange={e=>setReviewed(e.target.checked)}/>I watched and listened to this preview and approve this specific edit.</label><label>Type APPROVE<input value={confirmation} onChange={e=>setConfirmation(e.target.value)} placeholder="APPROVE"/></label><p className="muted">Approval rechecks the preview and records file hashes. This local record is not an authenticated electronic signature or FDA certification.</p><button disabled={busy || active || !canApprove(plan,reviewed,reviewer,confirmation)} onClick={()=>act(()=>json(`/plans/${plan.id}/approve`,token,{reviewer,confirmation,reviewed_preview:reviewed}),'Approval and evidence export queued.')}>Record approval & export</button></div>}{plan.status === 'approval_recorded_export_failed' && <div className="callout"><p>Your approval was recorded, but export failed. Retry export without recording another approval.</p><button disabled={busy || active} onClick={()=>act(()=>json(`/plans/${plan.id}/export`,token,{}),'Evidence export queued again.')}>Retry evidence export</button></div>}{plan.status === 'approved' && <button onClick={()=>act(()=>download(`/plans/${plan.id}/bundle`,'approved_bundle.zip'),'Approved evidence bundle downloaded.')}>Download approved evidence bundle</button>}{['render_failed','approval_failed'].includes(plan.status) && <p className="error">This operation failed. Inspect its job error below. Preserve this record and prepare a new plan before another media attempt.</p>}</section>}
        <section className="panel"><h2>Execution history</h2>{detail.jobs.length===0 ? <p>No jobs yet.</p> : detail.jobs.map(j=><article className="job" key={j.id}><div><strong>{j.kind}</strong><span className="badge">{j.status}</span></div>{j.error && <p className="error">{j.error}</p>}{j.status==='failed' && ['analysis','agent'].includes(j.kind) && <button className="quiet" disabled={busy || active} onClick={()=>act(()=>json(`/jobs/${j.id}/retry`,token,{}),'A new retry job was queued.')}>Retry as a new job</button>}</article>)}<details><summary>Recorded audit events</summary><pre>{JSON.stringify(events,null,2)}</pre></details></section>
      </>}</div></div>}
      {error && <div role="alert" className="toast error">{error}</div>}{notice && <div role="status" className="toast notice">{notice}</div>}
    </main><footer>AgentProof AI · Evidence-guided reviewer support · Human approval required</footer></div>;
}
createRoot(document.getElementById('root')).render(<App/>);
