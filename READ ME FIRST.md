# AgentProof AI | Judge test build

This build runs the **actual React interface, FastAPI service, and separate worker** with a fresh local SQLite database. It is not a video simulation or a hosted service. The controlled sample is loaded automatically. No Gemini key, Docker, account, or customer data is needed for the featured path.

## Start (macOS or Linux)

Requirements: Python 3.12, FFmpeg (including FFprobe), and Tesseract. The first setup needs internet for Python packages. On a Mac with Homebrew, missing tools can be installed with `brew install python@3.12 ffmpeg tesseract`.

Open Terminal in this unzipped folder, then run:

```bash
python3.12 -m venv .judge-venv
.judge-venv/bin/python -m pip install -r requirements-web.txt
.judge-venv/bin/python judge_demo.py
```

The browser opens on your own computer. Copy the **temporary workspace token** printed in Terminal into the app and click **Connect**. Leave that Terminal open. Press Ctrl+C to stop; this discards the disposable test workspace, not files you downloaded.

## Try the exact workflow

1. Select **controlled_late_caption.mp4**. Under **Findings, with their source**, expand **caption timing**. The saved speech estimate starts at 11.66 s; the original caption starts at 15.00 s. That's an estimated 3.34-second delay.
2. Under **Agent & self-audit**, leave **Deterministic · no model call** selected and click **Run guided triage**.
3. Keep **12** and **14** seconds, click **Prepare repair plan**, then **Render & verify preview**. Wait for **verified**.
4. Scrub the repaired preview to 12 seconds, listen, and read the caption. The edit adds an earlier overlay; it doesn't erase the later caption.
5. Only if you watched and listened, enter a demo reviewer name, tick the review checkbox, type **APPROVE**, and click **Record approval & export**.
6. Wait for **approved**, then click **Download approved evidence bundle**. Open the ZIP to inspect the preview, manifest, verification, approval, and supporting evidence.

The seeded case imports saved evidence linked to the source file. It does not run live speech recognition. This is evidence for a human reviewer, not an FDA compliance determination. Optional Gemini and live transcription aren't part of this judge build walkthrough.

## What Kiro contributed

This repository contains the [Kiro release-verification spec](.kiro/specs/release-verification). It separates the product from its release checks. For example, its evidence-freshness requirement says to stop when a fixture's bytes no longer match the recorded SHA-256, rather than silently update the recorded hash. It also specifies isolated test storage and fresh credentials, separate from the real workspace. The repository ships the runnable [release verification harness](verify_release.py). The Kiro task list is a development record, not a current implementation checklist.

AgentProof extends the earlier CCN-Check caption timing and rendering work. The application adds a web review workflow with guided triage, worker-based rendering, preview verification, explicit approval, and export. ChatGPT/Codex assisted with implementation and demo preparation; the Kiro contribution described above is distinct.
