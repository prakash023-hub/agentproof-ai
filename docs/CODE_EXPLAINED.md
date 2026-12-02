# How the code works — practical learning notes

## The whole application in ordinary language

React draws the page. When you click a button, `fetch` sends a request to FastAPI.
FastAPI validates the request, checks your workspace token and writes a job into
PostgreSQL. The worker takes that queued job and calls the existing tested tools.
The browser polls for the result, then displays the actual stored state.

The original video stays unchanged. A repair writes a new video. Verification
checks the new video against the original and the plan. Approval is a separate
explicit user action. Export checks recorded hashes before preparing the ZIP.

## Step 5: the controller and self-audit

`agentproof/agent.py` contains a bounded controller, not an unrestricted autonomous
assistant. `run_agent()` first calls `audit_report()`. A hold stops the workflow
before any model request. In deterministic mode it creates a fixed, finding-linked
triage decision. In Gemini mode it asks the configured model for structured JSON,
validates every finding ID and action, then requests a second model judgement.

`validate_advice()` rejects an invented finding ID, a duplicate/missing finding,
or an overlay action for something other than a known caption-timing finding.
The model cannot return shell commands or arbitrary tools. The tool interface
only allows `propose_caption_overlay` or `manual_review`.

`generate_json()` sends a REST request to Google's `generateContent` endpoint.
`GEMINI_API_KEY` stays on the server. `Advice` and `Judge` are Pydantic schemas:
they define which fields and values can be accepted. The response must be complete
and parse successfully. A blocked/invalid response causes an explicit error.
Model-generated reasons are suggestions and can still be wrong; refer to the
underlying measurements before accepting them.

`self_audit.py` recomputes timing from the saved transcript/caption evidence and
checks finding consistency, geometry, contrast bounds, hashes and assessment
coverage. It does not listen to speech or decide medical/regulatory truth.

## Step 6: the backend

- `config.py`: loads configuration. The application refuses to start without a
  database URL and a sufficiently long token. It never silently switches from
  PostgreSQL to SQLite. Tests explicitly select SQLite where applicable.
- `db.py`: defines tables using SQLAlchemy. A Python object such as `Video` becomes
  a database row. A `ForeignKey` links a plan to its video. `session()` groups writes
  into a transaction: commit together, or roll back on failure.
- `schemas.py`: validates incoming requests. For example, repair times must be
  finite and non-negative; approval must include the literal word `APPROVE` and
  a true review checkbox. Extra unexpected request fields are rejected.
- `api.py`: exposes endpoints. Authentication is a dependency, meaning the same
  token check runs before each protected endpoint. Uploads have generated internal
  paths; client-supplied filenames do not select storage locations.
- `services.py`: shared functions. `safe_path()` keeps artifacts within storage;
  `verify_source()` checks actual bytes against their SHA-256; `command()` calls
  allowlisted scripts with argument arrays, without `shell=True`.
- `worker.py`: claims one queued job using PostgreSQL row locking with
  `SKIP LOCKED`. It commits the claim before running expensive media work, then
  records completion or failure. Each job has a private directory and logs.

### What is persisted

| Table | Purpose |
|---|---|
| videos | Original file identity, duration and latest review snapshot |
| jobs | Requested operation, queued/running/completed/failed state and error |
| findings | Individual findings linked to the video |
| plans | Exact repair manifest and its frozen review snapshot |
| verifications | Results from running the actual preview verifier |
| approvals | Reviewer-attributed decision and recorded file hashes |
| agent_runs | Controller decisions, mode, judge output and tool trace |
| audit_events | Application events in time order |

Media is stored in a private filesystem volume. PostgreSQL holds metadata, evidence
and events, not MP4 bytes. Both volumes must be retained or backed up together.
An initial schema is created at startup; this release has no destructive automatic
schema migrations.

### One render operation

1. The browser posts `/api/plans/{id}/render`.
2. The API permits only a proposed plan, marks it queued and creates a job.
3. The worker validates the source hash and calls `render_preview.py`.
4. It calls `verify_preview.py` with a unique report path.
5. Only a successful verifier moves the plan to `verified`.
6. A failed verifier leaves a failed record. The API refuses approval.

Approval runs verification again. It records exact verification bytes and checks
that files did not change during the decision. Export uses the same frozen review
that the plan references; changing the video's latest report cannot rewrite an
existing plan's history.

## Step 7: React

`frontend/src/main.jsx` contains the interface. `useState` stores changing UI values:
selected video, findings, pending job, reviewer name and messages. A setter such as
`setDetail(next)` updates that value and asks React to redraw the affected UI.

`useEffect` runs work that depends on state: fetching the selected video, polling
active jobs, and releasing temporary video URLs. `useCallback` keeps the refresh
function stable until its dependencies change. `useRef` accesses the selected file
input without storing file bytes in component state.

`async` functions can use `await`. In `api.js`, `await fetch(...)` waits for the HTTP
response. A successful response is decoded as JSON or as a video/ZIP blob. A failed
response becomes an error displayed by the page. Loading a video through an
authenticated fetch avoids putting the workspace token in a public URL.

`canApprove()` is an interface guard. The server separately enforces the same
business state; changing JavaScript in the browser does not bypass the API check.

`Media` creates a temporary `blob:` URL for authenticated video playback and revokes
it when the selection changes. `act()` collects errors and refreshes the workspace.
The UI polls active jobs every two seconds; heavy processing happens in the worker,
not inside the browser.

## Limits you should be able to explain in an interview

- This is one local workspace with one bearer token, not individual user accounts.
- Reviewer names are supplied by the local operator; they are not independently authenticated.
- An agent reason/model judge is not proof. Deterministic checks and human review remain necessary.
- ASR word timestamps are estimates; an exact phrase must currently match one complete ASR segment.
- OCR uncertainty causes a hold/rejection rather than fabricated coverage.
- One frame of layout/contrast cannot establish readability throughout a moving video.
- The overlay adds a caption; it does not erase the original late caption.
- A process crash can leave a job running. The recovery command requires stopping the worker first.
- Tests demonstrate the cases they execute. They do not establish FDA compliance or a guaranteed job outcome.

## Keeping advice and plans tied to the correct review

`review_digest()` hashes a canonical serialization of the review. Each agent run
records that hash. If evidence is replaced, the UI stops showing advice derived
from the old snapshot. Plans record the originating review hash as well as their
frozen export snapshot. The API refuses rendering/approval when the plan no longer
matches the current review, while retaining historical approved artifacts.
