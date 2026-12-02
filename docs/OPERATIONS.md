# Operations, endpoints and native development

## Local Docker operation

`docker compose up --build -d` starts all services. `docker compose down` stops
them and keeps named volumes. Do not use `down -v` unless deleting retained data
is intentional. `docker compose logs -f worker` follows job processing.

A failed analysis/agent job has a retry button. It creates a new job, preserving
the old error. A failed render requires a new plan to avoid overwriting artifacts.
If approval was recorded but export failed, the UI displays that distinct state
and allows export to be retried without recording another approval.

## Interrupted running jobs

After a worker process is killed, a running job is not automatically replayed.
Stop the worker, inspect the jobs and explicitly recover:

```bash
docker compose stop worker
docker compose exec api python scripts/recover_jobs.py
```

Type `WORKER STOPPED` only after stopping it. The command retains the jobs as
failed, records recovery events and preserves existing media/approvals. Restart:

```bash
docker compose start worker
```

Retry analysis/agent jobs in the UI. Prepare a fresh plan for failed rendering.
A recorded approval with a failed export supports export retry.

## API map

All endpoints except `/api/health` require `Authorization: Bearer APP_TOKEN`.
Interactive FastAPI docs are at `/docs`; use Authorize via a header-capable API
client for authenticated calls, as the schema exposes the Authorization header.

| Method / path | Operation |
|---|---|
| GET /api/health | Application liveness |
| GET, POST /api/videos | List/upload videos |
| GET /api/videos/{id} | Review, findings, jobs, plans and latest agent trace |
| GET /api/videos/{id}/media | Authenticated original playback |
| POST /api/videos/{id}/review | Import and audit existing source-bound evidence |
| POST /api/videos/{id}/analyze | Queue actual scan/transcription/evidence collection |
| POST /api/videos/{id}/agent | Queue deterministic or explicitly consented Gemini triage |
| POST /api/videos/{id}/plans | Prepare a repair with reviewer-supplied start/end |
| POST /api/plans/{id}/render | Render and verify a proposed plan |
| POST /api/plans/{id}/approve | Reverify, record explicit approval and export |
| POST /api/plans/{id}/export | Retry export after recorded approval/export failure |
| GET /api/plans/{id}/preview | Repaired video |
| GET /api/plans/{id}/verification | Verification evidence |
| GET /api/plans/{id}/approval | Recorded approval, if one exists |
| GET /api/plans/{id}/bundle | Approved export only |
| GET /api/videos/{id}/events | Recorded audit history |
| GET /api/jobs/{id} | Job status/result/error |
| POST /api/jobs/{id}/retry | New job for a failed analysis/agent request |

## Native setup on your Mac

This alternative lets you use the existing ASR environment. From this folder:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
npm --prefix frontend ci
npm --prefix frontend run build
python3 setup_local.py
# If .env already exists, keep it.
docker compose up -d db
set -a
source .env
set +a
.venv/bin/python -m uvicorn agentproof.api:create_app --factory --host 127.0.0.1 --port 8000
```

In a second Terminal, enter this folder, load `.env` and run the worker:

```bash
set -a
source .env
set +a
export ASR_PYTHON=/Users/prakashrajk/ccn-check/.venv-asr/bin/python
.venv/bin/python -m agentproof.worker
```

This path requires your host FFmpeg and Tesseract on PATH. If not using the previous
ASR environment, install `requirements-asr.txt` into the new environment instead.
For frontend development, `npm --prefix frontend run dev` uses a Vite proxy to the
API on port 8000, so no permissive CORS policy is needed.

## Tests

```bash
.venv/bin/python -m pytest -q
npm --prefix frontend test
npm --prefix frontend run build
```

Default API tests explicitly use temporary SQLite databases. To exercise persistence
on PostgreSQL, create a **dedicated disposable database**, set `TEST_DATABASE_URL`
and rerun pytest. The test fixture drops/recreates application tables in that test
database. Never point it at your working or production database.

```bash
TEST_DATABASE_URL='postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/agentproof_test' .venv/bin/python -m pytest -q
```

For browser testing, install a Playwright-supported browser on your machine and set
`APP_URL`, `APP_TOKEN` and optionally `CHROMIUM_PATH`, then run `node frontend/e2e.mjs`.
The browser test records an explicitly named automated test approval. Use a separate
test workspace; do not run it in your real approval history.

## External APIs

Gemini is optional and disabled without a configured key/model plus per-run consent.
The implementation uses the documented `generateContent` REST request, JSON schema
outputs and server-side validation:

- https://ai.google.dev/api/generate-content
- https://ai.google.dev/gemini-api/docs/structured-output

Configure a model currently available to your account. No key is included or inferred.
A failed or blocked response is reported rather than replaced with fabricated AI output.

## Before a public deployment

This local release is bound to loopback in Compose. Public hosting still needs
organization authentication, authorization, HTTPS, upload/request rate limits,
retention/deletion policy, backups/restores, database migration strategy and an
operational security review. These are separate from implementing Steps 5–7 locally.

## Release verification (completed after the Kiro scaffold)

Use Python 3.12+ with `requirements-release.txt` installed, plus
FFmpeg, ffprobe and Tesseract with English OCR. From the project root:

```sh
python3 verify_release.py --skip-browser
# Or use the same entry point via Make:
make verify-release PYTHON=python3 ARGS="--skip-browser"
```

Activate your existing project environment first, or replace `python3` with
its Python executable. This is a local sandbox check, not a production server.
It does not read `.env`, invoke models, stop Docker services or use database
volumes. Each API/worker scenario uses a generated token and temporary SQLite
storage. Required checks cannot silently skip; any executed browser test that
fails also fails the run. Without `--skip-browser`, browser E2E is attempted when
`frontend/dist/index.html`, Node, Playwright and its Chromium are available.
A missing optional browser dependency is recorded as skipped, not passed.

Exit status: **0** all required checks pass (optional browser may skip);
**1** a check failed or could not run; **2** setup/interruption error.
JSON and Markdown reports are saved to `release-reports/` outside the temporary
workspace. `--report-dir DIR` chooses a different report directory; `--keep`
retains the main media sandbox for debugging. Negative-scenario sandboxes and
suite sandboxes are always cleaned. Reports retain actual suite counts and
failure reasons; they never treat historical counts as pass criteria.

The positive path imports saved, source-bound speech evidence. It does **not**
validate live ASR, Gemini, PostgreSQL deployment, transcript accuracy or FDA
compliance. CLI media rejection is reported separately from API/worker state
rejection. Approval uses `AUTOMATED BROWSER TEST ONLY` solely inside the sandbox.
The ZIP's approved source/plan/preview and review/snapshot bindings are checked.

Lightweight harness tests are included in `python3 -m pytest tests/ -q`.
Full-process integration tests live under `tests/integration/`, excluded from
that nested suite to prevent recursion. Invoke them directly when needed:

```sh
python3 -m pytest tests/integration/test_positive_path.py -q
```

Kiro authored the release requirements, design, task plan and initial harness
through the positive-path implementation. The remaining orchestration, rejection
checks, reports and packaging were completed with ChatGPT/Codex after the Kiro
usage limit. Do not describe all of this implementation as Kiro-generated.
