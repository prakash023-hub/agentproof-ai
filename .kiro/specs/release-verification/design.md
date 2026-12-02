# Design Document — Release Verification Harness

## Overview

This feature adds a single, repeatable release-verification entry point
(`verify_release.py`, also exposed as `make verify-release`) that exercises the
existing AgentProof AI workflow — review evidence import → repair plan →
render/verify → approval → export — against controlled demo assets inside an
isolated sandbox, and emits a pass/fail Release Report with a defined exit
code.

The harness is **pure orchestration**: it contains no new product capability.
Every pipeline action it performs goes through the existing public interfaces
(FastAPI endpoints in `agentproof/api.py`, the real worker process
`agentproof/worker.py`, and the allowlisted CLI tools in
`agentproof/services.py` `command`). It reuses the existing test suites
(pytest suite under `tests/`, the correction regression suite
`test_review_corrections.py`, and the golden harness
`analysis/run_golden.py`) by invoking them, never by reimplementing them.

What the harness adds:

1. `verify_release.py` — the Verification Entry Point (CLI).
2. A check registry with required/optional designation and exit-code mapping.
3. Sandbox construction (temp storage, temp SQLite DB, generated token) and
   cleanup, with a `--keep` option.
4. A subprocess environment filter that guarantees the application's
   `Settings.load` never sees production values and `.env` is never read.
5. A fail-closed evidence-freshness gate: recorded evidence hashes must
   match the copied demo asset bytes; a mismatch is a failure, never
   papered over by rewriting recorded hashes.
6. A positive-path driver (API + real worker, no Gemini, no live ASR).
7. Negative-path drivers (altered `source_sha256`, replaced source video,
   deterministically damaged previews), each on a fresh sandbox record,
   with the worker-failure check using queue-then-replace ordering.
8. A Release Report writer that writes outside the sandbox before cleanup,
   labeling every check with its layer (api-worker / cli / suite).

### Scope guards honored by this design

- No LoRA/SFT/RLHF or model-training capability is added.
- No product endpoint, workflow state, or data model changes; all new code is
  non-production harness code.
- The report uses the existing "Reviewer support; no regulatory
  certification" wording and makes no FDA / 21 CFR Part 11 / accuracy claims.

## Research (code inspection this design is grounded in)

Files inspected (read-only; nothing executed or modified):

- `agentproof/config.py` — `Settings.load` reads `DATABASE_URL`, `APP_TOKEN`,
  `STORAGE_DIR`, `ASR_PYTHON` from `os.environ` **at call time**, not at
  module import time. `APP_TOKEN` must be ≥ 24 characters. This is the key
  fact that makes clean-environment subprocess isolation sufficient (see
  Components: `sandbox_env`).
- `agentproof/api.py` — `create_app(settings, database)` accepts explicit
  injection; the ASGI entry used by ops is
  `python -m uvicorn agentproof.api:create_app --factory` (Dockerfile CMD,
  docs/OPERATIONS.md). State guards confirmed: `approve` returns 409 unless
  `plan.status == "verified"`; `artifact(bundle)` requires
  `plan.status == "approved"`; `import_review` calls `verify_source` then
  `save_review` (422 on hash mismatch); `source_media` returns 409 when the
  stored file hash differs; `propose` re-runs `verify_source` and
  `validate_repair_plan`.
- `agentproof/services.py` — `verify_source` compares
  `file_sha256(path) != video.sha256`; `save_review` enforces
  `report["source_sha256"] == video.sha256` and the `audit_report` gate;
  `command` allowlists the 12 CLI tools; `queue`/`active_job` manage the job
  table.
- `agentproof/worker.py` — `process_one` claims queued jobs (row-locked),
  runs analysis/agent/render/approval/export kinds, and sets
  `Plan.status = "verified"` after render+verify, `"approved"` after the
  approval job (which also runs `export_approved.py`). Render and verify
  happen inside one job; a verify failure fails the job and the plan lands
  in `render_failed`.
- `evidence_integrity.py` — `file_sha256`, `validate_sha256`,
  `check_plan_source` (used by `verify_preview.py`).
- `verify_preview.py` — `media_timing` requires exactly one video and one
  audio stream (decode-failure path for truncated/garbage files);
  `check_outside_frames` compares original vs preview frames and OCRs the
  caption band during the plan window (content-verification path).
- `fixtures/review.json` — source-bound evidence with `source_sha256`
  `5b97c578…` and `caption_evidence`; the API's `propose` rewrites
  `caption_evidence.source_video` itself. **The recorded `5b97c578…` hash
  is authoritative**: the harness asserts `file_sha256` of the copied
  `fixtures/late_text_test.mp4` equals it and fails closed on any mismatch
  ("stale evidence"); the harness never rewrites recorded hashes.
- `propose_repair.py`, `render_preview.py`, `verify_preview.py` — the
  plan's repair interval is `plan["repairs"][0]["start_sec"` /
  `"end_sec"]`; `render_preview.py` draws the caption overlay inside that
  interval and `verify_preview.py`'s content check reads the same two
  fields. The harness derives every defect interval from these plan
  fields, never from the review's original late-caption interval
  (`text_start`/`text_end`, 15.0–18.0 s).
- `agentproof/worker.py` (state names confirmed) — plans transition through
  exactly: `proposed` (on creation), `verified` (set by the worker's render
  job after `verify_preview.py` succeeds), `approved` (set by the approval
  job), plus failure states `render_failed`, `approval_failed`,
  `approval_recorded_export_failed`, and queue-transitions
  `render_queued`/`approval_queued`/`export_queued` set synchronously by the
  API. There is **no** `rendered` or `exported` state anywhere in the
  product; the harness confirms rendering and export via their artifacts
  (preview file, verification JSON, approved bundle ZIP).
- `frontend/e2e.mjs` — requires `APP_TOKEN` (and optionally `APP_URL`) from
  the environment; uploads `fixtures/late_text_test.mp4`, imports
  `fixtures/review.json`, runs the full flow with reviewer name
  `AUTOMATED BROWSER TEST ONLY`. This is the optional browser check.
- `compose.yaml` — production services (`db`, `api`, `worker`) with `.env`
  (`env_file`) and named volumes `pgdata`/`media`; the harness never touches
  these.
- `analysis/run_golden.py` — self-isolating golden harness; exits non-zero
  unless all manifest cases pass; requires `ffmpeg`/`tesseract` on PATH.
- `tests/` — pytest suites (`test_api.py`, `test_analysis.py`,
  `test_agent.py`, `test_export_recovery.py`); root-level
  `test_review_corrections.py` is the correction regression suite.
  `tests/test_api.py` already constructs `Settings(url, tmp_path/'storage',
  token, …)` directly, confirming the constructor-injection pattern.

## Architecture

```mermaid
flowchart TD
    CLI[verify_release.py<br/>Verification Entry Point] --> REG[Check Registry<br/>required / optional]
    CLI --> SB[Sandbox Builder<br/>temp dir, SQLite DB, generated token]
    SB --> ENV[Clean env filter<br/>sandbox_env]
    ENV --> API[(uvicorn subprocess<br/>agentproof.api:create_app --factory)]
    ENV --> WK[(real worker subprocess<br/>python -m agentproof.worker)]
    CLI -->|HTTP + Bearer token| API
    API -->|job rows| DB[(sandbox SQLite DB)]
    WK -->|claims jobs| DB
    WK -->|tools| TOOLS[allowlisted CLI tools<br/>render_preview.py, verify_preview.py, ...]
    API --> ST[(sandbox STORAGE_DIR)]
    WK --> ST
    CLI --> NEG[Negative-path drivers<br/>direct tool + API calls]
    CLI --> SUITES[existing suites<br/>pytest, corrections, run_golden.py]
    CLI --> OPT[optional: frontend/e2e.mjs<br/>with sandbox APP_TOKEN]
    CLI --> REP[Release Report writer<br/>report dir OUTSIDE sandbox]
    REP --> EXIT[exit code mapping]
    SB -.->|finally: rmtree unless --keep| CLEANUP
```

The harness process itself never imports `agentproof` and never imports
anything that reads `.env` (nothing in the codebase auto-loads `.env`;
`compose.yaml` applies it via `env_file`, which only applies inside Docker
containers the harness never starts). All application code runs in child
processes whose environment the harness fully controls.

## Components and Interfaces

All new code lives in one new module `verify_release.py` at the repository
root (plus a Makefile target and a documentation section in
`docs/OPERATIONS.md`). Internal structure:

```
verify_release.py
├── CheckResult / CheckStatus dataclasses
├── sandbox_env()            # clean environment construction
├── build_sandbox()          # temp dirs, DB, token; context manager
├── run_checks()              # check registry execution
│   ├── evidence freshness gate (recorded hash vs copied bytes)
│   ├── positive path (API + real worker)
│   ├── negative paths (integrity, replaced source, damaged previews,
│   │   worker source-failure) — fresh sandbox record per scenario
│   ├── test suites (pytest, corrections, run_golden — isolated env)
│   └── optional browser e2e
├── collect_environment_versions()
├── write_report()           # outside the sandbox
└── main()                   # argparse: --keep, --report-dir, --skip-browser
```

### 1. Entry point and CLI

- `python verify_release.py` — runs the full sequence. Options:
  `--keep` (retain sandbox for debugging, prints its path),
  `--report-dir DIR` (default `./release-reports/`),
  `--skip-browser` (pre-designates the browser check as skipped with the
  user-cited reason; it is optional, so this cannot fail the run).
- `make verify-release` target runs the same command and is documented in
  `docs/OPERATIONS.md` alongside the existing uvicorn instructions
  (Requirement 1.5). No other product documentation is modified.

### 2. Check registry and exit-code mapping

A check is a record: `id`, `title`, `layer` (`api-worker` | `cli` |
`suite`), `required: bool`, `callable`, and the command or interface it
exercises. Designation happens **before** execution
(Requirement 1.6): the registry is a static, ordered list built at startup;
`optional` is true only for the browser e2e check.

Required checks (a required check that cannot run, or that runs and fails,
both produce outcome `fail` with a blocking reason — never `skipped`).
Each check is recorded with the **layer** it exercises: `api-worker`
(driven through the public HTTP API and the real worker process) or
`cli` (a product CLI tool invoked directly, in the exact way the product
invokes it). A `cli`-layer rejection proves the tool rejects the input;
it does **not** by itself prove the job/plan failure state was recorded —
only `api-worker` checks may claim state-recording evidence, and the
report labels them accordingly (the Requirement 4.5 failure-recording
claim rests only on the `api-worker` layer):

| id | layer | check | interface |
|---|---|---|---|
| `evidence-freshness` | cli | copied demo video hash equals the recorded evidence hash in `fixtures/review.json` | `file_sha256` of the copy vs recorded `5b97c578…` |
| `positive-path` | api-worker | valid repair: propose → render → verify → approve → export | API + real worker |
| `negative-integrity-hash` | api-worker | review import with mismatched `source_sha256` rejected (422, review not recorded) | API `import_review` → `save_review` |
| `negative-integrity-stored` | api-worker | altered stored review blocked at next dependent operation | API (after harness-only sandbox-DB tampering) |
| `negative-integrity-source` | api-worker | replaced source video blocks processing (409 on media access; no plan proceeds) | API `verify_source` |
| `negative-approval-guard` | api-worker | approval of a proposed (unverified) plan returns 409 | API |
| `negative-worker-source-failure` | api-worker | render job on a replaced source fails in job/plan state (`failed` job with error; plan `render_failed`) | API + real worker (queue-then-replace ordering) |
| `cli-negative-preview-decode` | cli | invalid preview file rejected by decode path | `verify_preview.py` directly |
| `cli-negative-preview-content` | cli | known caption/protected-region defect rejected | `verify_preview.py` directly |

Suite checks (layer `suite`, invoked as subprocesses under the isolated
environment — see Section 7):

| id | layer | check | interface |
|---|---|---|---|
| `suite-application` | suite | pytest suite under `tests/` | subprocess, isolated env |
| `suite-corrections` | suite | `test_review_corrections.py` | subprocess, isolated env |
| `suite-golden` | suite | `analysis/run_golden.py` | subprocess, isolated env |

Optional checks:

| id | layer | check | interface |
|---|---|---|---|
| `optional-browser-e2e` | api-worker | `frontend/e2e.mjs` full flow | Playwright vs sandbox API |

Exit codes (Requirement 1.3):

- `0` — every required check passed; optional checks either passed or were
  recorded as skipped with a reason.
- `1` — at least one required check failed or could not run (report lists
  the blocking reason).
- `2` — harness-level error before the registry could run (e.g. sandbox
  construction failed); reported distinctly so it is never mistaken for a
  product failure.

### 3. Sandbox construction (Requirement 6)

`build_sandbox()` is a context manager that creates, under
`tempfile.mkdtemp(prefix="ap-verify-")`:

- `storage/` — sandbox `STORAGE_DIR`.
- `sandbox.db` — SQLite database; `DATABASE_URL = sqlite:///{…}/sandbox.db`
  (the app's `Database(settings.database_url)` accepts SQLite URLs —
  `tests/test_analysis.py` and `tests/test_export_recovery.py` already run
  the full stack on SQLite).
- `APP_TOKEN = secrets.token_urlsafe(32)` — freshly generated, never read
  from the environment (Requirement 7.2).

Controlled demo assets are **copied** into the sandbox (`fixtures/…`,
synthetic clips generated by `run_golden.py` logic where needed); originals
are never modified (Requirement 6.2). The harness verifies non-interference
by hashing `fixtures/`, `analysis/golden_manifest.json` and, when present,
the repo `storage/` directory before and after the run and comparing.

Cleanup runs in `finally`: the temp tree is removed unless `--keep`, in
which case the path is printed and retained. The harness never invokes
`docker compose down`, `-v`, or touches named volumes, and never connects to
`127.0.0.1:5432` or any production service (Requirement 6.4/6.5) — the
sandbox SQLite URL is the only database the child processes ever see.

### 4. Clean environment: how isolated Settings reach the application

`agentproof/config.py` resolves `DATABASE_URL`, `APP_TOKEN`, `STORAGE_DIR`
inside `Settings.load()` **at call time** from `os.environ`. Therefore the
only reliable way to make the application read sandbox values is to control
the environment of the process that calls `Settings.load()` — the uvicorn
and worker child processes. The harness:

1. Builds `sandbox_env` as an **allowlist-copy**, not a blacklist: copy only
   `PATH`, `HOME`, `LANG`/`LC_*`, `SYSTEMROOT`-class variables, plus
   `PYTHONPATH`/`VIRTUAL_ENV` needed to run the app, then set
   `DATABASE_URL`, `STORAGE_DIR`, `APP_TOKEN` to sandbox values, and
   `PYTHONDONTWRITEBYTECODE=1`.
2. Explicitly **omits** `APP_TOKEN`, `DATABASE_URL`, `STORAGE_DIR`,
   `GEMINI_API_KEY`, `GEMINI_MODEL`, `POSTGRES_PASSWORD`, and anything
   matching `*TOKEN*`/`*KEY*`/`*PASSWORD*` from the inherited environment.
   Even if the invoking shell exported production-like variables
   (Requirement 7.4), the children cannot see them.
3. Never opens or parses `.env` anywhere (Requirement 7.1). The harness
   process itself contains zero reads of the filesystem outside the
   repository, temp dirs, and report dir.

Because the harness never imports `agentproof`, there is no in-process
`Settings` to contaminate; `Settings.load()` executes only inside children
whose `os.environ` the harness constructed. This is stronger than setting
`os.environ` in-process and matches the code's actual resolution semantics.

Subprocess launches:

- API: `python -m uvicorn agentproof.api:create_app --factory
  --host 127.0.0.1 --port {free_port}` with `env=sandbox_env`. The harness
  picks a free port via a bind-then-release probe to avoid colliding with a
  running production API on 8000 (Requirement 6.5).
- Worker: `python -m agentproof.worker` with the same `sandbox_env` — the
  **real, unmodified** worker loop (see next section).

### 5. Exercising the real worker (Requirement 2, user-specified detail 2)

The worker is not stubbed, monkey-patched, or replaced. The harness starts
and stops `python -m agentproof.worker` as a subprocess under its control
(started for the positive path, stopped where a check requires
queue-then-replace ordering, restarted to process the queued job), and
stops it (SIGTERM, then SIGKILL fallback) in the cleanup phase.

Positive-path sequence (all through public HTTP, using the generated token
as `Authorization: Bearer …`):

1. `POST /api/videos` with the copied `late_text_test.mp4` (multipart).
   The endpoint itself runs `get_duration`, `media_timing`, and
   `file_sha256`. **Fail-closed freshness gate**: the `evidence-freshness`
   check runs before anything else — the harness compares the recorded
   `source_sha256` in the copied `fixtures/review.json`
   (`5b97c578…`) with the actual `file_sha256` of the copied fixture
   bytes (and, for golden-bound assets, with the recorded manifest hash).
   On any mismatch the `evidence-freshness` required check fails with
   blocking reason "stale evidence: recorded source hash does not match
   the demo asset bytes" and the positive path is not attempted (the
   remaining pipeline checks still run and record their own inability to
   proceed as failures). The harness **never rewrites recorded hash
   values** to match a re-encoded asset; a mismatch is a defect to fix,
   not a condition to paper over.
2. Import the saved evidence: the harness loads the copied
   `fixtures/review.json` **unmodified except for the `source_video` path
   fields** (the API's `propose` step rewrites
   `caption_evidence.source_video` itself, but `source_video` in the
   imported report must point at the sandbox upload, so the harness
   rewrites only those path fields), keeping every `source_sha256` exactly
   as recorded — they must equal the uploaded video's hash because the
   freshness gate already proved the fixture bytes match. Then
   `POST /api/videos/{id}/review` with this JSON. Expected: 200, findings
   recorded (no Gemini, no live ASR — the analysis job is never queued;
   Requirement 2.5). If the import is rejected with the hash-mismatch
   error, the positive path fails with the stale-evidence reason.
3. `POST /api/videos/{id}/plans` with `{"start_sec": 12, "end_sec": 14}`
   (the repair interval that covers the recorded narration window
   12.006–13.109 s). Expected: 201, plan `status: "proposed"`. The harness
   reads back the plan data and records the actual
   `repairs[0].start_sec`/`end_sec` (12/14 here) — every later step,
   including the CLI defect construction, derives its time window from
   **these plan fields**, never from the review's original late-caption
   interval (`text_start`/`text_end`, 15.0–18.0 s).
4. `POST /api/plans/{plan_id}/render`. Expected: 202 with a `job_id`.
5. **Waiting for job completion**: the harness polls
   `GET /api/jobs/{job_id}` every 0.5 s until `status` is `completed` or
   `failed`, with a 300 s timeout (render+verify of the demo clip is fast;
   the tool timeout inside `command()` is 900 s). On `failed`, the harness
   records `job.error` in the check's error output. Polling via the API (not
   the DB) keeps the check on public interfaces; a direct DB read of the
   sandbox SQLite file is used only as a fallback diagnostic when the API
   itself is unreachable.
6. **Rendering is confirmed by artifacts, not invented state names.** The
   product defines exactly the states `proposed`, `verified`, `approved`
   (plus failure/queue states) — there is no `rendered` or `exported`
   state, and the harness does not assert observation of transient
   queue states (`render_queued`/`approval_queued`) that a 0.5 s poll may
   legitimately miss. After the render job completes:
   `GET /api/plans/{plan_id}/preview` returns 200 with the rendered
   `preview.mp4` (the rendering evidence), and
   `GET /api/plans/{plan_id}/verification` downloads the verification JSON —
   the successful preview verification of Requirement 2.2 — and the plan
   shows `status: "verified"` (the worker's render job sets this after
   `verify_preview.py` succeeds and a `Verification` row exists). The
   asserted state sequence is therefore exactly
   `proposed → verified → approved` (Requirements 2.1–2.3), with rendering
   evidenced by the preview artifact and export evidenced by the bundle
   artifact below.
7. `POST /api/plans/{plan_id}/approve` with reviewer name
   `"AUTOMATED BROWSER TEST ONLY"` (the existing automated-reviewer
   convention; Requirement 2.3), poll its job to completion, confirm the
   plan reaches `approved` and an `Approval` row exists (visible via
   `GET /api/plans/{plan_id}/approval`).
8. `GET /api/plans/{plan_id}/bundle` — expects 200 and a non-empty ZIP
   (Requirement 2.4); the export is confirmed by this artifact (written by
   the approval job's `export_approved.py` step) and the bundle endpoint
   guard passing, not by any "exported" state name.

The same subprocess worker also serves any jobs the negative paths queue
(if a negative path unexpectedly succeeds and proceeds, the harness detects
it via plan/job state, failing the check); only
`negative-worker-source-failure` uses the stop → queue → replace → start
ordering described in Section 6.

### 6. Negative paths

**Fresh records per scenario (cross-cutting rule).** Every negative
scenario runs against **its own fresh sandbox record**: a fresh video
upload (new `POST /api/videos`), a fresh review import, and — where a
plan is needed — a fresh proposal, all created for that scenario alone.
No scenario reuses the positive-path video/plan rows or a record another
negative scenario has already tampered with, so a rejection can never be
an artifact of an earlier scenario's state.

**`negative-integrity-hash`** (Requirement 3.1 via 3.3, layer
`api-worker`): with a **fresh** video upload, the harness POSTs a review
copied from `fixtures/review.json` (path fields rewritten as in the
positive path) whose `source_sha256` is `"0" * 64` (well-formed but
wrong, so the hash-shape check passes and the equality check in
`save_review` is what fires). Expected: HTTP 422, and
`GET /api/videos/{id}` shows `has_review: false` for that video — the
review is not recorded.

**`negative-integrity-stored`** (Requirement 3.1, layer `api-worker`):
with a **fresh** video upload and a **successfully imported** review
(untampered), the harness patches the sandbox SQLite directly: it loads
the stored review JSON for that video, alters its `source_sha256`, and
writes it back. The next `verify_source`/`save_review`-dependent
operation (plan propose on that video) must return 409/422 and create no
plan folder. The direct-DB patch is harness-only tampering inside the
sandbox — exactly the attack being tested. This scenario's video is
never used by any other scenario.

**`negative-integrity-source`** (Requirement 3.2, layer `api-worker`):
with a **fresh** video upload and imported review, the harness
overwrites that video's sandbox-uploaded source file with a different
valid MP4 (a synthetic clip generated with ffmpeg, same name, same
folder). Expected: `GET /api/videos/{id}/media` returns 409
("Stored source video changed; processing stopped." from `verify_source`),
and `POST /api/videos/{id}/plans` returns 422 — the pipeline is blocked
(Requirement 3.4: no plan, render, approval, or export proceeds; the
harness asserts the plan list stays empty for this video). Note the
worker's per-job `verify_source` runs at **job execution** time, not
request time — the dedicated worker-failure check below exercises that
path with the correct ordering.

**`negative-worker-source-failure`** (Requirement 4.5, layer
`api-worker`): proves the failure is recorded in job/plan state with the
**queue-then-replace ordering** — the API must accept the request while
the source is still valid, and only then is the source swapped, so the
worker's `verify_source` fails during job execution:

1. With a **fresh** video (valid source, imported review) and a fresh
   proposed plan, and the worker **stopped**, the harness calls
   `POST /api/plans/{plan_id}/render` — the request is accepted (202,
   `job_id` exists) because the source is still valid at request time.
2. The harness then replaces that video's sandbox source file with the
   synthetic MP4.
3. The harness (re)starts the real worker. The worker claims the queued
   job, and its per-job `verify_source` fails during execution.
4. Expected: `GET /api/jobs/{job_id}` shows `status: "failed"` with a
   non-empty `error`, and the plan status is `render_failed` — the
   failure is captured in job/plan state, never reported as success.

This is the only check that may claim Requirement 4.5 state-recording
evidence (the CLI checks below are labeled separately and cannot). The
application suite's `test_stored_source_change_stops_worker` covers the
same logic at unit level; the harness check confirms it end-to-end in
the sandbox without duplicating coverage beyond orchestration.

**`negative-approval-guard`** (Requirement 4.4, layer `api-worker`): on
a **fresh** plan that has only been proposed (never rendered),
`POST /api/plans/{id}/approve` must return 409 ("Only a verified preview
can be submitted for approval.") — the existing guard in
`agentproof/api.py`.

**`cli-negative-preview-decode`** (Requirement 4.1, 4.3, layer `cli`,
invoked directly and labeled separately from any API/worker check): the
harness produces a valid preview first by running the same allowlisted
tool the worker runs — `render_preview.py` with
`[plan.json, preview.mp4]` — in a **scratch copy** of the positive-path
plan folder (the production plan folder is reused read-only via copies).
It then corrupts **deterministically**: one variant of `preview.mp4`
truncated to the first 2048 bytes
(`open(..., "r+b").truncate(2048)`), and a second variant written as
fixed garbage bytes (`b"\x00garbage-not-a-container" * 64`). Each
variant is passed to `verify_preview.py [variant, plan.json,
verification.json]` — the identical tool and arguments the worker's
render branch uses. Expected: non-zero exit from the decoding path
(`media_timing`/ffmpeg probing fails) and no `verification.json`
claiming success. No random byte-flipping anywhere (4.3). A CLI
rejection here does **not** by itself count as evidence of plan-state
recording; plan-level blocking is proven by the API/worker checks above
(the approval guard and worker-failure check).

**`cli-negative-preview-content`** (Requirement 4.2, 4.3, layer `cli`):
a **playable** preview with a known content defect, constructed
deterministically with ffmpeg from the valid rendered preview. The
defect interval is read **from the plan under test** —
`plan["repairs"][0]["start_sec"]` and `["end_sec"]` (12–14 s for the
demo plan) — never from the review's original late-caption interval
(15.0–18.0 s):
- caption defect: an opaque rectangle or `boxblur` applied to the
  caption band region **during the plan's repair interval** so the
  OCR-able text no longer matches the plan's expected caption; and
- protected-region defect: an opaque rectangle drawn over a region above
  the caption band **during the same plan-derived interval**, so
  `check_outside_frames`'s original-vs-preview frame comparison fails
  outside the caption band.

The ffmpeg filter commands are fixed strings in the harness (no
randomness); only the time bounds come from the plan data. Each defect
variant is run through `verify_preview.py`; expected: non-zero exit via
the content-verification failure path (frame/OCR mismatch) and no
success record. Where to inject: the worker's render job renders and
verifies in one atomic step, so mid-job injection is not possible; this
check therefore drives `verify_preview.py` directly — and is explicitly
labeled `cli` layer for that reason, with no plan/job-state claims.

### 7. Test-suite invocation and count discovery (Requirement 5)

The harness invokes the suites as subprocesses under the **same isolated
environment construction** as the sandbox services — never an inherited
shell environment:

- The suite env is built by the same `sandbox_env` allowlist function
  (`PATH`, `HOME`, locale, `VIRTUAL_ENV`/`PYTHONPATH` only), with its own
  generated `APP_TOKEN`, its own `STORAGE_DIR` (a per-suite temp dir), and
  its own `DATABASE_URL` pointing at a per-suite temp SQLite file, so
  suite-time DB/storage writes never collide with the sandbox DB used by
  the live API/worker checks. No `*KEY*`/`*TOKEN*`/`*PASSWORD*` value and
  no `DATABASE_URL`/`STORAGE_DIR` from the invoking shell reaches any
  suite subprocess; nothing anywhere in the run inherits production
  values (Requirement 7.4).
- `python -m pytest tests/ -q` — application suite. The harness parses the
  terminal summary line (`N passed…`) to discover the actual count and
  outcome; **no count is asserted**. (The suite's own tests construct
  their `Settings` directly, so the suite env's values are a safety net,
  not a dependency.)
- `python -m pytest test_review_corrections.py -q` — correction regression
  suite, same discovery, same isolated env.
- `python analysis/run_golden.py` — self-isolating (it builds its own
  temp workspace), run under the same isolated env. The harness parses
  its stdout (`P/FN/{cases} passed` summary and the per-case lines) and
  the `golden_report.json` it writes to its own temp dir; the report
  records the discovered case count and outcomes (historical 18/18 is
  reference only).

Failure to even start (non-zero exit with no test summary, e.g. missing
dependency) is recorded as a **failed required check** with the blocking
reason — it is never skipped (Requirement 1.3).

No new check duplicates existing coverage: the harness's own new checks are
only sandbox setup, the positive/negative orchestration, and reporting
(Requirement 5.4).

**Optional browser check** (Requirement 5.5): before the sandbox is
destroyed, if a browser is available (Playwright's `chromium.executablePath()`
resolves, or `CHROMIUM_PATH` is set), the harness runs
`node frontend/e2e.mjs` with `APP_URL=http://127.0.0.1:{sandbox_port}` and
`APP_TOKEN={sandbox token}` (the only two env vars the script reads). If no
browser exists, the check is recorded `skipped` with reason "no Chromium
available" and the run still passes. `--skip-browser` records it as
skipped-by-request.

### 8. Release Report (Requirement 9, user-specified detail 3)

The report is written to `{report_dir}/release-report-{UTC timestamp}.json`
(+ a human-readable `.md` summary), where `report_dir` defaults to
`./release-reports/` **outside the sandbox**, and is also printed to the
console (Requirement 1.4). Writing happens in the harness process, which
never held sandbox-only state; the `finally` cleanup of the sandbox cannot
affect it. The `--keep` option retains the sandbox tree and records its
path in the report for debugging.

Report structure (see Data Models) with two top-level outcome lists:
"executed_in_this_run" (pass/fail/skipped entries that actually ran or were
attempted) and "proposed_or_deferred" (e.g. "live Gemini analysis — deferred:
no credentials in sandbox by design", "browser e2e — skipped: no Chromium").
A required check that cannot run appears in the executed list as `fail`
with `blocking_reason` — never as skipped (Requirement 9.3). Each entry
carries its `layer` (`api-worker` / `cli` / `suite`), so a reader can see
that plan/job-state-recording evidence comes only from `api-worker`
checks while `cli` entries are direct tool rejections (Requirement 8.4
labeling). Failing checks
include their captured error output, truncated to 4000 chars and passed
through the secret scrubber (below). The summary line states either
"verification passed (N required checks, M optional skipped)" — never
claiming skipped checks passed — or "verification FAILED: {first blocking
reason}".

### 9. Secret safety (Requirement 7)

- The harness reads no `.env` and copies no `*KEY*`/`*TOKEN*`/`*PASSWORD*`
  variables into child environments (see sandbox_env).
- A scrubber runs over every string written to the report or console: it
  redacts the sandbox `APP_TOKEN` value and any value matching
  `(?i)(api[_-]?key|token|password)\s*[=:]` patterns. As a defensive
  measure the harness also generates an internal canary (a random marker
  string placed in `APP_TOKEN` alongside the token is not possible since
  the token is one field; instead the canary trial lives in the test plan:
  run the harness with `APP_TOKEN=canary-…` exported in the shell and
  assert the canary never appears in the report — covered in Testing
  Strategy).
- Environment-version capture (Requirement 9.5): `python --version`,
  `ffmpeg -version` (first line), `ffprobe -version`, `tesseract --version`,
  SQLite version via the `sqlite3` module, and Node version when the
  browser check runs. PostgreSQL is not used by the sandbox; if
  `--report-dir` run happens where a production compose stack is up, the
  report simply does not list PostgreSQL (the report states versions
  observed, asserting no compatibility beyond them).

## Data Models

New harness-only structures (no product data model changes):

```python
@dataclass
class CheckResult:
    id: str                      # e.g. "positive-path"
    title: str
    layer: str                   # "api-worker" | "cli" | "suite"
    required: bool                # designation decided before execution
    outcome: str                 # "pass" | "fail" | "skipped"
    interface: str               # command or API surface exercised
    duration_s: float
    error_output: str | None     # scrubbed, truncated
    blocking_reason: str | None  # for failed-required or skipped-optional
    detail: dict                 # e.g. {"plan_states": [...], "defect_interval": [12, 14], "suite_counts": {...}}

@dataclass
class EnvironmentVersions:
    python: str
    ffmpeg: str
    ffprobe: str
    tesseract: str
    sqlite: str
    node: str | None
```

Release Report JSON schema:

```json
{
  "generated_at_utc": "...",
  "status": "pass | fail",
  "summary": "verification passed (12 required checks, 1 optional skipped)",
  "scope_note": "Reviewer support; no regulatory certification",
  "exit_code_rule": "0 pass / 1 required-check failure / 2 harness error",
  "sandbox": {"keep_requested": false, "retained_path": null},
  "environment_versions": { "...": "..." },
  "executed_in_this_run": [ CheckResult... ],
  "proposed_or_deferred": [
    {"id": "live-gemini-analysis", "reason": "Sandbox uses saved evidence only; no credentials by design."}
  ],
  "suite_counts": {
    "application": {"discovered": 14, "passed": 14, "failed": 0},
    "corrections": {"discovered": 13, "passed": 13, "failed": 0},
    "golden": {"discovered": 18, "passed": 18, "false_passes": 0}
  },
  "historical_reference": {
    "note": "Counts from docs/VERIFICATION.md are reference only, not pass criteria.",
    "docs_verification_md_counts": {"application": 14, "corrections": 13, "golden": 18}
  }
}
```

`suite_counts.discovered` values are whatever the run actually found; the
historical block is presented only as a comparison (Requirements 5.2, 5.3,
9.6).

## Error Handling

- **Subprocess failures** (uvicorn/worker exit, tool non-zero): captured
  with return code and last 4000 chars of stderr (scrubbed); mapped to the
  owning check's failure.
- **Timeouts**: job polling 300 s; suite subprocesses 900 s; browser e2e
  360 s. Timeout → check `fail` with blocking reason "timeout".
- **Port collision / production API already on 8000**: free-port probe
  chooses another port; the harness never binds 8000 preferentially and
  never issues requests to any host other than its own `127.0.0.1:{port}`.
- **Sandbox construction failure**: exit 2 with the reason; no partial
  report claiming checks ran.
- **Unexpected positive outcome in a negative check** (tampered evidence
  accepted): the check fails with "negative path accepted tampered input" —
  the most serious failure class, surfaced first in the summary.
- **Cleanup failure**: best-effort `rmtree(..., ignore_errors=False)` with a
  warning; never masks the run outcome; on Windows-style lock issues the
  path is reported for manual deletion.
- **KeyboardInterrupt**: sandbox cleanup still runs (context manager
  `finally`); exit 2.

## Testing Strategy

**Property-based testing is not applicable to this feature and is
deliberately omitted.** The harness is orchestration over subprocesses,
HTTP calls, a database, and the filesystem — side-effect-only operations
with no meaningful pure-function input space to quantify over (no
parsers, serializers, or data transformations belong to this feature;
the only pure helpers are trivial env-filtering and exit-code
aggregation that example tests cover exhaustively given the small
domain). Correctness is established by the example-based and integration
tests below, the appropriate strategy for an orchestration harness.

**Unit / example tests** (new, in `tests/test_verify_release.py`, using the
existing pytest conventions):

- `sandbox_env` allowlist: with `APP_TOKEN`, `GEMINI_API_KEY`,
  `POSTGRES_PASSWORD`, `DATABASE_URL` set in the test environment, the
  constructed env contains none of them and does contain the sandbox
  values (Requirement 7.1/7.4).
- Exit-code mapping: all-required-pass → 0; one required fail → 1 with
  blocking reason; registry construction failure → 2.
- Deterministic corruption helpers produce the intended bytes (truncated
  file is a prefix of the original; garbage variant is the fixed literal).
- Plan-interval extraction: given a sample plan JSON, the defect-interval
  helper returns `repairs[0].start_sec/end_sec` (e.g. 12/14), not the
  review's `text_start`/`text_end` (15/18).
- Evidence-freshness gate: recorded hash vs actual bytes — match passes;
  any byte difference fails with the stale-evidence reason.
- Report scrubber: the sandbox token and canary-like values never appear in
  serialized output.
- Suite-summary parsers: given sample pytest and `run_golden.py` output
  strings, the discovered counts match (fixture strings, no execution).

**Integration tests** (marked, run the real entry point in a subprocess):

- Full `python verify_release.py` run → exit 0; report exists outside the
  sandbox dir; sandbox temp dir removed.
- `--keep` run → sandbox retained, path printed and recorded in report.
- Idempotence (Requirement 1.2): run twice; identical pass/fail outcome;
  fixture and `storage/` hashes unchanged before/after both runs.
- Failure propagation: with a deliberately broken `verify_preview.py` on
  PATH-shimmed copy (test-only), exit 1 and the report names the check.
- Secret canary trial: run with `APP_TOKEN=canary-value-…` and
  `GEMINI_API_KEY=canary-key-…` exported; assert neither canary string
  appears in report or console capture (Requirement 7.3).
- Skipped optional: with no browser available (or `--skip-browser`), exit 0
  and the report shows the optional check as skipped with reason.
- Worker-failure ordering: the `negative-worker-source-failure` check's
  recorded detail shows the render request was accepted (202 with a
  `job_id`) **before** the source replacement timestamp, and the job
  ended `failed` with the plan `render_failed`.
- Fresh-records: the report's per-check details show distinct video ids for
  each negative scenario (no shared record).
- Stale-evidence trial: with a byte-modified copy of the demo asset
  (test-only), the run fails on `evidence-freshness` with the
  stale-evidence reason rather than rebinding hashes.

**Reuse, not duplication** (Requirement 5.4): the suite checks themselves
are covered by the existing application/correction/golden tests; the
harness tests above cover only orchestration, sandbox, and reporting.

Long-running commands note: `verify_release.py` and the dev servers it
starts are single-shot commands (they terminate), but full runs take
minutes; run them directly in a terminal, not under a watch mode.

## Requirements Alignment Notes (revisions relative to requirements.md)

These notes record where user-requested design refinements interpret, but
do not change, the requirements document:

- **Requirement 2.1 (state sequence).** The product defines no
  `rendered` or `exported` states; the design asserts
  `proposed → verified → approved` and evidences rendering/export via
  artifacts (preview file, bundle ZIP), which satisfies the intent of
  2.1/2.4 through the actual state names.
- **Requirement 4.5 (failure recorded in state).** Only the
  `api-worker`-layer `negative-worker-source-failure` check supplies this
  evidence; the CLI-layer preview checks are separately labeled and make
  no state-recording claim, which the report's layer field makes
  explicit per Requirement 8.4 labeling.
- **Requirement 3.1 (altered evidence).** The design splits this into two
  fresh-record checks (`negative-integrity-hash` for import-time
  rejection, `negative-integrity-stored` for stored-review tampering) to
  satisfy the fresh-records rule; both trace to 3.1/3.3.
- **Requirement 3.4 (pipeline stays blocked).** Each scenario asserts
  emptiness of that scenario's own fresh record's plan list, so
  "blocked" is attributable to the scenario's tampering alone.
- **Freshness gate.** The recorded-hash-verification gate is an
  orchestration-level precondition (Requirement 5.4's "orchestration
  itself" scope); it adds no product capability and enforces the
  integrity chain the requirements' negative paths depend on.

## Design Decisions and Rationale

1. **Subprocess isolation over in-process monkeypatching.** `Settings.load`
   reads the environment at call time, so in-process `os.environ` mutation
   would work but leaks state across checks and risks importing production
   settings transitively. Child processes with an allowlist env are
   hermetic and exercise the exact production entry points
   (`uvicorn … create_app --factory`, `python -m agentproof.worker`).
2. **SQLite sandbox over a Postgres schema.** The app's own tests already
   run the full stack on SQLite; it needs no credentials and no running
   service, satisfying Requirements 6.1 and 7 without a second database
   dependency. If Postgres-specific behavior ever matters, the sandbox DB
   URL is a single switch, isolated by the same env mechanism.
3. **Direct `verify_preview.py` invocation for damaged previews, labeled
   `cli` layer.** The worker renders and verifies atomically inside one
   job, so a damaged preview cannot be injected mid-job without patching
   product code. The harness therefore corrupts a valid preview
   deterministically and runs the same tool with the same arguments the
   worker uses — testing the exact verification code path (Requirements
   4.1–4.3). Because this is a direct tool invocation, it is registered
   and reported **separately** from API/worker checks: a CLI rejection
   alone cannot claim plan/job-state evidence, so the worker-level
   failure-recording claim (4.5) rests solely on the
   `negative-worker-source-failure` api-worker check.
4. **Fail-closed evidence freshness, never hash rebinding.** The recorded
   `source_sha256` in `fixtures/review.json` is treated as authoritative:
   the harness verifies it against the actual bytes of the copied demo
   asset and fails the run on mismatch ("stale evidence"). Rebinding the
   recorded hash to whatever is on disk would silently validate a
   re-encoded or corrupted asset and defeat the very integrity chain the
   product exists to enforce.
5. **Defect interval derived from the plan, not the review.** The caption
   and protected-region defects are injected inside the plan's actual
   repair interval — `plan["repairs"][0]["start_sec"/"end_sec"]` (12–14 s
   for the demo plan) — the same fields `render_preview.py` and
   `verify_preview.py` read. Hardcoding the review's original
   late-caption interval (15.0–18.0 s) would target the wrong window:
   the rendered preview differs from the source only inside the repair
   interval, so a defect outside it might not constitute a defect at all.
6. **Queue-then-replace ordering for the worker-failure check.** The
   application's per-job `verify_source` runs at job-execution time, not
   request time, so the test must let the API accept the render request
   while the source is still valid (a job row exists), replace the source
   only afterwards, and then start the worker. Replacing first would get
   the request rejected (409/422) with no job to fail — testing the API
   guard, not the worker's failure recording.
7. **Fresh sandbox records per negative scenario.** Each negative
   scenario uploads its own video and imports its own review, so a
   rejection cannot be an artifact of another scenario's tampering and
   scenario failures stay independently diagnosable.
8. **Allowlist env, not blacklist — applied to every subprocess.** Blacklists
   miss future secret-shaped variables; an allowlist guarantees nothing
   unspecified reaches the children. The suite and browser subprocesses
   get the same construction (with per-suite temp DB/storage), so nothing
   in the entire run — API, worker, tools, suites, e2e — inherits
   production values.
9. **Report written by the harness process, outside the sandbox, before
   cleanup.** The cleanup `finally` can never destroy the report;
   `--keep` preserves everything for debugging when it must.
