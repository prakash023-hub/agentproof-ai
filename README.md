# AgentProof AI — Pharmaceutical Video Review & Repair

A local reviewer-support application built on the tested CCN-Check pipeline.
It collects caption/speech evidence, prepares a bounded caption overlay, verifies
the rendered preview, records a reviewer's explicit decision, and exports evidence.
It does not certify FDA compliance.

**Start with [START_HERE.md](START_HERE.md).** The archive is a separate application
folder. Keep your existing `~/ccn-check` and its approved records intact.

## Implemented scope

| Stage | Implementation | Boundary |
|---|---|---|
| 5 | Evidence-linked deterministic controller; optional Gemini structured planner and model judge; self-audit and action allowlist | Model advice cannot choose unreviewed repair timings, render or approve |
| 6 | FastAPI, PostgreSQL persistence, separate job worker, upload validation, original hashes, review import, analysis, jobs, proposals, verification, approvals, export and audit history | Single local workspace/token; not a multi-tenant regulated service |
| 7 | React video library, upload, evidence import/live analysis, findings, coverage, agent trace, repair timing, preview, explicit approval and ZIP download | One caption overlay per plan; English ASR; all uncertain results remain for review |

See [docs/VERIFICATION.md](docs/VERIFICATION.md) for precisely what was tested.
See [docs/CODE_EXPLAINED.md](docs/CODE_EXPLAINED.md) for the code and data flow.
See [docs/OPERATIONS.md](docs/OPERATIONS.md) for endpoints, states and recovery.

## Data and model boundaries

The checked-in demo clip and report are controlled examples from CCN-Check, not
customer assets or company validation. The demo uses saved source-bound evidence;
live analysis actually invokes FFmpeg, Tesseract and faster-whisper. A matching
recorded source hash establishes file pairing, not the truth of a transcript.

Gemini mode is opt-in. It sends findings, measurements and assessment coverage,
not the original video, to Google's configured API. Configure a currently available
model yourself. Do not place API keys in frontend code. The model judge is another
model call, not independent ground truth. Deterministic mode makes no model call.

The app never labels a video FDA-compliant. Speech estimates, layout and contrast
remain evidence for review. Contrast only supports a controlled light-on-dark
single-frame heuristic. Readability, distraction, language understanding and
regulatory interpretation remain outside these automated checks.

The approval is a locally attributed record, with hashes. It is not an authenticated
electronic signature or a 21 CFR Part 11 validation claim. Audit rows are append-only
through the app's API, but a database administrator can alter them.

## Existing command-line tools

The corrected media scripts remain usable. Their historical test commands are:

```bash
python audio_windows.py
python caption_overlap.py
python test_review_corrections.py
python test_presentation_evidence.py
python test_speech_comparison.py
python analysis/run_golden.py
```

They require Python 3.12+, FFmpeg, Tesseract and Pillow 13. ASR additionally needs
`requirements-asr.txt`. The previous Streamlit app is retained for reference and
is not the React web application.

## Completion boundary

This release implements Steps 5–7 as a local application. Public deployment,
organization accounts, role-based authorization, independently validated medical
benchmarks, trained LoRA/SFT models, retention policies and regulatory validation
are not implied by this implementation. See the remaining release tasks in the
verification document.
