# Start here — Prakash's setup guide

Use Terminal for the commands below, not the Python `>>>` prompt.
This is a separate folder so your current `~/ccn-check` stays available.

## 1. Extract the downloaded ZIP

Double-click `agentproof-steps-5-7.zip` in Downloads. Then:

```bash
cd ~/Downloads/agentproof-steps-5-7
python3 setup_local.py
```

This creates `.env` with a random workspace token and database password. If it says
`.env already exists`, retain that configuration; do not regenerate it.

## 2. Start Docker Desktop, then start the application

```bash
docker compose up --build -d
```

This builds the React app and starts PostgreSQL, the API and the worker. The first
build downloads dependencies. Check readiness:

```bash
docker compose ps
docker compose logs --tail=30 api worker
```

The API should report startup complete; the worker should say it is ready.
If port 8000 or 5432 is already occupied, stop the earlier application using that
port before starting this one. Do not delete database volumes to fix a port conflict.

## 3. Open the web app

```bash
open http://localhost:8000
open -e .env
```

Copy only the value after `APP_TOKEN=` from `.env` into the app's Workspace token
field, then click **Connect**. Keep `.env` private; it is excluded from Git.

## 4. Load the controlled demo

```bash
docker compose exec api python scripts/seed_demo.py
```

Click **Refresh** in the app. Select `controlled_late_caption.mp4`.
This imports existing evidence, without rerunning ASR or using Gemini.

## 5. Complete the workflow in the app

1. Play the original and inspect its findings: the caption is late.
2. Run **Guided triage** in **Deterministic** mode. Inspect the finding IDs and tool trace.
3. Enter start `12`, end `14`; click **Prepare repair plan**.
4. Read the manifest. Click **Render & verify preview**.
5. Wait for `verified`. Watch and listen to the repaired preview. Download verification if desired.
6. Enter your name, tick the review checkbox, type `APPROVE`, then record approval.
7. When export completes, download the approved evidence bundle.

The existing late caption remains later in the source. The repair adds an earlier
overlay; it does not remove the original caption. This is a local reviewer-support
demo, not an FDA compliance approval.

## 6. Run a new video's live analysis

Upload an MP4/MOV/MKV with one video and one audio stream, under 25 MB and 180 seconds.
Enter its exact expected caption. Click **Analyze video**. The separate worker
scans frames, transcribes audio and collects evidence. Whisper `base.en` downloads
on first use; this requires access to Hugging Face. The model cache is retained
in the media volume. An exact whole-segment phrase match is currently required.
Missing or repeated phrases, uncertain OCR and complex backgrounds are not silently
converted into successful compliance results. Read the job error or remaining
assessment coverage when analysis cannot establish something.

## 7. Optional Gemini mode

In `.env`, enter your Google API key and an available model identifier:

```text
GEMINI_API_KEY=your_actual_key
GEMINI_MODEL=your_available_model_id
```

Restart the services after editing:

```bash
docker compose up -d --force-recreate api worker
```

Select Gemini mode and explicitly allow evidence transmission. Planner output is
schema-validated and finding-linked; a second model call judges it. Neither call
can authorize rendering or approval. If credentials, model access or the request
fail, the job reports failure. It does not pretend Gemini was used.

## Stopping without losing work

```bash
docker compose down
```

Start again with `docker compose up -d`. Database and media live in named volumes.
**Do not add `-v`** unless you deliberately intend to delete those stored records.

## If Docker build/start fails

Send the output of:

```bash
docker compose ps
docker compose logs --tail=60 api worker db
```

Do not share `.env` or your API keys. Docker itself could not be launched in the
build-review environment; see `docs/VERIFICATION.md`. Native development setup is
also documented in `docs/OPERATIONS.md`.
