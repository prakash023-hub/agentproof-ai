# Verification record — November 25, 2026

## Observed passing checks

| Check | Observed result |
|---|---|
| Application suite, default temporary SQLite setup | 14 passed |
| Application suite with API persistence fixture on actual PostgreSQL 16.2 | 14 passed; pure unit tests remain unit tests and two isolated tests explicitly use SQLite |
| Historical correction regression suite | 13 passed |
| React production build | Passed with Node 24.22.3, Vite 8.0.3, React 19.3.1 |
| Frontend approval guard test | Passed |
| Actual browser flow using imported source-bound evidence | Passed |
| Actual browser flow using live scan, Whisper transcription, layout and contrast | Passed |
| Browser desktop/mobile layout | Passed; no page errors or horizontal mobile overflow |
| Media integration | Actual FFmpeg rendering, Tesseract OCR, preview verification and ZIP export passed |
| Gemini HTTP contract, schema, finding/action validation and hold handling | Passed with mocked HTTP/model responses |
| Pinned top-level web dependencies | All downloadable in the build environment |

The browser flow covered upload, live evidence collection, deterministic agent
triage, plan preparation, actual rendering/verification, an explicitly named
**AUTOMATED BROWSER TEST ONLY** approval, and download of the eight-file ZIP.
It ran against the actual API, separate worker and PostgreSQL, not a mocked UI.

Live `base.en` transcription recognized "may cause dizziness" at approximately
11.660–12.920 seconds in this environment. These are unreviewed model estimates,
not established reference boundaries. Contrast at the newly sampled frame was
approximately 17.95:1; the older supplied frame measured 17.92:1. Different sampled
frames are correctly identified by their own hashes and timestamps.

Existing CCN-Check golden checks were already confirmed at 18/18 both in the review
environment and on Prakash's Mac. The media modules were retained from that tested
correction release. The application additionally reran the 13 correction regressions.

## Environment

Python 3.12.14, FastAPI 0.141.1, SQLAlchemy 2.1.9, psycopg 3.3.9,
PostgreSQL 16.2, FFmpeg 7.1.5, Tesseract 5.5.0, Pillow 13.0.0,
faster-whisper 1.2.1. The test runner emitted a third-party AnyIO/pytest deprecation
warning; tests passed. This warning does not establish future pytest compatibility.

## Not claimed as verified

- **Live Gemini requests:** no user API key/model access was available. The adapter
  and its error handling were tested with mock responses. Configure credentials
  and perform a live request before claiming live Gemini validation.
- **Docker execution:** Docker was unavailable in this environment. Compose/Docker
  files are supplied; the same application was exercised natively. The supplied
  Compose image requests PostgreSQL 17; actual database tests here used 16.2.
- **Your Mac startup:** the package still needs to be started on your machine.
- **Regulatory or speech accuracy:** tests do not establish FDA compliance,
  transcript accuracy, consumer understanding or validated timing boundaries.
- **Public production deployment:** this is a single local workspace. Separate
  organization accounts/roles, independent approval identities, HTTPS, retention,
  backups/restores, abuse controls, migration tooling and operational load/security
  verification are still release/deployment work.
- **LoRA/SFT/RLHF:** no trained models or claimed training gains are included.

## Deliberate boundaries

Only one overlay is supported per plan. Rendering adds text without removing the
old caption. Only exact whole-segment English phrase matching is implemented.
Layout and contrast are single-frame evidence. An OCR gap is conservatively
rejected, rather than represented as continuous 100% coverage. The media verifier
still uses a documented mean-pixel-error tolerance outside the permitted overlay
band; this is not a mathematical guarantee of semantic preservation.

The worker uses a persistent queue but does not automatically replay interrupted
running jobs. Use the documented stop-and-recover procedure. A local reviewer name
is an attribution string, not identity authentication. Audit events are retained by
application convention and can be changed by a privileged database administrator.
