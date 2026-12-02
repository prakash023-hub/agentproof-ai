# Implementation Plan: Release Verification Harness

## Overview

Implement the release-verification harness as a single new root-level Python module `verify_release.py` plus a Makefile target and a documentation section, per design.md. The harness is pure orchestration: it drives the existing API/worker/CLI tools and existing test suites inside an isolated sandbox (temp storage, temp SQLite DB, generated token, allowlist-built environment) and emits a Release Report with a defined exit code. No application code changes; no new product capability.

All tasks below write new harness code or tests only. Requirements references use the numbering in requirements.md; design references use section names in design.md ("Components and Interfaces" sections 1–9).

## Tasks

- [x] 1. Scaffold verify_release.py with data models and CLI skeleton
  - Create `verify_release.py` at repository root with `CheckResult`, `CheckStatus`, `EnvironmentVersions` dataclasses exactly as specified in design "Data Models" (fields: id, title, layer, required, outcome, interface, duration_s, error_output, blocking_reason, detail).
  - Implement `main()` with argparse: `--keep`, `--report-dir DIR` (default `./release-reports/`), `--skip-browser`.
  - Define the static, ordered check registry (built at startup, before any execution) with required/optional designation and layer labels per design "Components and Interfaces" section 2 tables: `evidence-freshness` (cli), `positive-path` (api-worker), the five negative api-worker checks, the two cli preview checks, three suite checks, and `optional-browser-e2e` as the only optional check.
  - Implement exit-code mapping constants: 0 (all required pass / optional skipped with reason), 1 (required check failed or could not run), 2 (harness-level error before registry execution).
  - _Requirements: 1.1, 1.3, 1.6, 8.4_

- [x] 2. Sandbox builder and clean environment construction
  - [x] 2.1 Implement `build_sandbox()` context manager
    - Under `tempfile.mkdtemp(prefix="ap-verify-")`: create `storage/` dir, `sandbox.db` SQLite file with `DATABASE_URL=sqlite:///{...}/sandbox.db`, and `APP_TOKEN=secrets.token_urlsafe(32)` (never read from environment).
    - Copy controlled demo assets (`fixtures/late_text_test.mp4`, `fixtures/review.json`, `fixtures/legacy_approval_fixture.json`, `analysis/golden_manifest.json`) into the sandbox; never modify originals.
    - Cleanup in `finally`: remove temp tree unless `--keep` (then print and record path); never invoke docker compose or touch named volumes; free-port probe (bind-then-release) for the API port.
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 7.2_
  - [x] 2.2 Implement `sandbox_env()` allowlist environment constructor
    - Copy only `PATH`, `HOME`, `LANG`/`LC_*`, `SYSTEMROOT`-class, `PYTHONPATH`, `VIRTUAL_ENV` from the inherited environment; set sandbox `DATABASE_URL`, `STORAGE_DIR`, `APP_TOKEN`, `PYTHONDONTWRITEBYTECODE=1`.
    - Explicitly omit any `*TOKEN*`/`*KEY*`/`*PASSWORD*` variable, `DATABASE_URL`, `STORAGE_DIR`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `POSTGRES_PASSWORD` from inheritance.
    - Apply the same constructor to ALL subprocesses: uvicorn, worker, CLI tools, test suites (with per-suite temp DB/storage and their own generated token), and browser e2e (plus `APP_URL`).
    - Validation: with `APP_TOKEN`, `GEMINI_API_KEY`, `POSTGRES_PASSWORD`, `DATABASE_URL` exported in the test shell, constructed env contains none of them and does contain sandbox values.
    - _Requirements: 7.1, 7.4, 6.1_
  - [x] 2.3 Implement subprocess launchers for API and real worker
    - Launch `python -m uvicorn agentproof.api:create_app --factory --host 127.0.0.1 --port {free_port}` and `python -m agentproof.worker` with `env=sandbox_env`; start/stop control (SIGTERM, SIGKILL fallback) for the queue-then-replace ordering; capture stderr (last 4000 chars, scrubbed).
    - Validation: both children come up under the sandbox env, respond on the free port, and terminate cleanly on stop.
    - _Requirements: 2.5, 6.1, 6.5_
  - [ ]* 2.4 Write unit tests for sandbox and env construction
    - In new `tests/test_verify_release.py` (existing pytest conventions): allowlist filter test (secrets never copied), deterministic corruption helpers, plan-interval extraction, evidence-freshness gate match/mismatch, report scrubber, suite-summary parsers against fixture output strings.
    - _Requirements: 7.1, 7.4, 4.3_

- [x] 3. Evidence-freshness gate (fail-closed, no hash rewriting)
  - [x] 3.1 Implement the `evidence-freshness` required check
    - Compare the recorded `source_sha256` in the copied `fixtures/review.json` (and golden manifest hashes) with `file_sha256` of the copied fixture bytes; on mismatch, fail with blocking reason "stale evidence: recorded source hash does not match the demo asset bytes" and do not attempt the positive path; never rewrite recorded hashes.
    - Implement a `file_sha256` helper in the harness (do not import `agentproof`; the harness never imports application modules).
    - _Requirements: 3.1, 5.4 (orchestration scope), design section 5 step 1_
  - [ ]* 3.2 Write unit tests for the freshness gate
    - Match passes; a single-byte-different copy fails with the stale-evidence reason and no hash rebinding occurs.
    - _Requirements: 3.1_

- [ ] 4. Positive path — valid repair succeeds end-to-end (api-worker layer)
  - [ ] 4.1 Implement the positive-path driver
    - Through public HTTP with Bearer token: `POST /api/videos` (copied fixture), review import of the copied `fixtures/review.json` with only `source_video` path fields rewritten (all `source_sha256` untouched), plan propose with `{"start_sec": 12, "end_sec": 14}`, `POST /api/plans/{id}/render` (202 + job_id), poll `GET /api/jobs/{job_id}` every 0.5 s (300 s timeout), approve with reviewer name `AUTOMATED BROWSER TEST ONLY`, poll approval job, fetch bundle.
    - Assert exactly the state sequence `proposed → verified → approved`; confirm rendering via the preview artifact (`GET /api/plans/{id}/preview` returning the rendered mp4) and verification JSON (`GET /api/plans/{id}/verification`); confirm export via a non-empty bundle ZIP at `GET /api/plans/{id}/bundle` and an Approval row via `GET /api/plans/{id}/approval`.
    - Read back the plan and record actual `repairs[0].start_sec`/`end_sec` for later defect-interval derivation; never use the review's `text_start`/`text_end`.
    - No Gemini, no live ASR: import the saved evidence; no analysis job is queued.
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5_
  - [ ]* 4.2 Write integration test for the positive path
    - Full `python verify_release.py` run exits 0 (once all checks exist); report records the state sequence, artifacts, and durations.
    - _Requirements: 2.1–2.5_

- [ ] 5. Negative paths — integrity and worker-failure scenarios (fresh sandbox records per scenario)
  - [~] 5.1 Implement `negative-integrity-hash`
    - Fresh video upload; POST review with `source_sha256` set to `"0" * 64`; expect HTTP 422 and `has_review: false` on the video.
    - _Requirements: 3.1, 3.3_
  - [~] 5.2 Implement `negative-integrity-stored`
    - Fresh upload + successful review import; patch the stored review JSON's `source_sha256` directly in the sandbox SQLite; next dependent operation (plan propose) returns 409/422 and creates no plan folder.
    - _Requirements: 3.1, 3.4_
  - [~] 5.3 Implement `negative-integrity-source`
    - Fresh upload + review; overwrite the sandbox-uploaded source with a different valid synthetic MP4 (ffmpeg-generated, same name/folder); expect 409 on `GET /api/videos/{id}/media`, 422 on plan propose, and empty plan list for that video.
    - _Requirements: 3.2, 3.4_
  - [~] 5.4 Implement `negative-worker-source-failure` (queue-then-replace ordering)
    - Fresh video, imported review, fresh proposed plan, worker stopped: `POST /api/plans/{id}/render` accepted (202, job_id) while source valid; then replace the source; then start the real worker. Expect job `status: "failed"` with non-empty `error` and plan `render_failed`. Record timestamps proving the request was accepted before replacement.
    - _Requirements: 4.5, 3.2_
  - [~] 5.5 Implement `negative-approval-guard`
    - On a fresh plan only ever proposed: `POST /api/plans/{id}/approve` returns 409.
    - _Requirements: 4.4_
  - [~] 5.6 Implement fresh-record bookkeeping
    - Every negative scenario uploads its own video, review, and (where needed) plan; report detail records distinct video ids per scenario; each scenario's "pipeline blocked" assertion checks only its own record's plan list.
    - _Requirements: 3.4, design "Negative paths" cross-cutting rule_
  - [ ]* 5.7 Write integration tests for negative scenarios
    - Each scenario rejects via its intended failure path; unexpected acceptance fails the check with "negative path accepted tampered input"; fresh-records detail shows distinct video ids.
    - _Requirements: 3.1–3.4, 4.4, 4.5_

- [ ] 6. Negative paths — deterministically damaged previews (cli layer)
  - [~] 6.1 Implement `cli-negative-preview-decode`
    - In a scratch copy of the positive-path plan folder, run the allowlisted `render_preview.py [plan.json, preview.mp4]` to produce a valid preview; create one variant truncated to the first 2048 bytes (`r+b` truncate) and one of fixed garbage bytes (`b"\x00garbage-not-a-container" * 64`); pass each to `verify_preview.py [variant, plan.json, verification.json]`; expect non-zero exit (decoding failure) and no success verification JSON. No random byte-flipping.
    - _Requirements: 4.1, 4.3_
  - [~] 6.2 Implement `cli-negative-preview-content`
    - From the valid rendered preview, build a playable defect variant with fixed ffmpeg filter strings during the plan's own repair interval (`repairs[0].start_sec`/`end_sec`): caption defect (opaque rectangle or boxblur on the caption band) and protected-region defect (opaque rectangle above the caption band). Pass each to `verify_preview.py`; expect non-zero exit via the content-verification path.
    - _Requirements: 4.2, 4.3_
  - [ ]* 6.3 Write tests for corruption and defect construction
    - Truncated variant is a byte-prefix of the original; garbage variant is the fixed literal; defect-interval helper returns plan `repairs[0]` bounds (12/14), not review `text_start`/`text_end` (15/18).
    - _Requirements: 4.3_

- [ ] 7. Test-suite invocation with run-time count discovery (suite layer)
  - [~] 7.1 Implement suite checks under isolated env
    - `python -m pytest tests/ -q`, `python -m pytest test_review_corrections.py -q`, `python analysis/run_golden.py` as subprocesses under the `sandbox_env` constructor with per-suite temp DB/storage and generated token.
    - Parse run-time summaries (pytest terminal line; `run_golden.py` stdout and its `golden_report.json`) to discover actual counts and outcomes; no count is asserted; inability to start (no summary) is a failed required check with blocking reason, never skipped.
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 7.4_
  - [~] 7.2 Implement optional browser e2e check
    - When a browser is available (Playwright chromium path or `CHROMIUM_PATH`), run `node frontend/e2e.mjs` with only `APP_URL` and the sandbox `APP_TOKEN`; otherwise record `skipped` with reason "no Chromium available"; `--skip-browser` records skipped-by-request. The check is optional, so skipping never fails the run.
    - _Requirements: 5.5, 7.2_

- [ ] 8. Release Report, scrubbing, and environment-version capture
  - [~] 8.1 Implement `collect_environment_versions()`
    - Capture `python --version`, `ffmpeg -version` (first line), `ffprobe -version`, `tesseract --version`, sqlite3 module version, Node version when the browser check runs; assert no compatibility beyond those versions; no PostgreSQL entry (sandbox uses SQLite).
    - _Requirements: 9.5_
  - [~] 8.2 Implement the secret scrubber
    - Redact the sandbox `APP_TOKEN` value and any `(?i)(api[_-]?key|token|password)\s*[=:]`-matched values from every string written to report or console; error output truncated to 4000 chars then scrubbed.
    - _Requirements: 7.1, 7.3, 9.4_
  - [~] 8.3 Implement `write_report()`
    - Write `{report_dir}/release-report-{UTC}.json` and a `.md` summary outside the sandbox, before cleanup; structure per design "Release Report JSON schema": `executed_in_this_run` vs `proposed_or_deferred`, per-check layer labels, required-but-unrunnable as `fail` with `blocking_reason` (never skipped), `suite_counts` (discovered at run time), `historical_reference` block (docs/VERIFICATION.md counts as reference only), `scope_note` "Reviewer support; no regulatory certification", `--keep` retained path, failing-check error output (scrubbed).
    - Print the summary to console; summary wording states skipped-optional explicitly and never claims skipped checks passed.
    - _Requirements: 1.4, 8.3, 8.4, 9.1, 9.2, 9.3, 9.4, 9.6, 9.7_
  - [ ]* 8.4 Write report and scrubber tests
    - Unit: scrubber removes token/canary values from serialized output. Integration: report exists outside the sandbox dir after the run; sandbox temp dir removed without `--keep`, retained with `--keep`.
    - _Requirements: 7.3, 9.4_

- [ ] 9. Wire the registry, exit codes, and error handling end-to-end
  - [~] 9.1 Implement `run_checks()` orchestration
    - Execute the registry in order: freshness gate first (positive path not attempted on mismatch, remaining checks record their inability to proceed as failures), positive path, negative scenarios, suites, optional browser, with per-check duration and captured errors.
    - Map outcomes: all required pass + optional passed/skipped → exit 0; any required fail/unrunnable → exit 1 with first blocking reason surfaced; sandbox construction failure → exit 2 with no partial report claiming checks ran. Unexpected negative-path success fails with "negative path accepted tampered input", surfaced first.
    - Timeouts: job polling 300 s, suites 900 s, browser e2e 360 s → `fail` with reason "timeout". KeyboardInterrupt still cleans the sandbox (exit 2).
    - _Requirements: 1.2, 1.3, 9.7_
  - [ ]* 9.2 Write integration tests for exit codes and idempotence
    - Full run twice → identical pass/fail outcome; fixture and `storage/` hashes unchanged before/after (non-interference). Broken-`verify_preview` PATH-shim trial → exit 1, report names the check. Canary trial: run with `APP_TOKEN=canary-…` and `GEMINI_API_KEY=canary-…` exported; neither canary string appears in report or console. `--skip-browser` / no browser → exit 0 with the optional check recorded skipped with reason. Stale-evidence trial: byte-modified demo copy → run fails on `evidence-freshness`.
    - _Requirements: 1.2, 1.3, 3.1, 5.5, 7.3, 9.3_

- [~] 10. Checkpoint - Full harness verification run
  - Ensure all tests pass, ask the user if questions arise.
  - Run `python verify_release.py` end-to-end in a terminal (single-shot, minutes-long); confirm exit 0, report contents, and sandbox cleanup.

- [ ] 11. Makefile target and documentation
  - [~] 11.1 Add `make verify-release` target
    - Target invokes `python verify_release.py` with pass-through of `--keep`/`--skip-browser`/`--report-dir` flags.
    - _Requirements: 1.1_
  - [~] 11.2 Document the entry point in docs/OPERATIONS.md
    - Add a section alongside the existing uvicorn instructions: the command, options, exit-code meaning (0/1/2), report location, sandbox behavior, `--keep`, and the "Reviewer support; no regulatory certification" scope note; alter no other product documentation.
    - _Requirements: 1.5, 8.3_

- [~] 12. Final checkpoint - Complete verification
  - Ensure all tests pass, ask the user if questions arise.
  - Re-run the full suite discovery paths and confirm the Release Report's executed/deferred sections, layer labels, and counts are all populated from run-time discovery.

## Notes

- Tasks marked with `*` are optional (test sub-tasks) and can be skipped for a faster MVP, though the integration tests in 9.2 cover the canary/idempotence trials the design's Testing Strategy calls for.
- The design deliberately omits property-based testing (orchestration-only feature, no meaningful pure-function input space), so no property test sub-tasks appear.
- The harness never imports `agentproof`, never reads `.env`, and never starts or stops production services; all child processes run under the allowlist `sandbox_env`.
- No application code is modified by any task; only `verify_release.py`, `tests/test_verify_release.py`, the Makefile target, and `docs/OPERATIONS.md` change.
- `verify_release.py` full runs and the uvicorn/worker children are single-shot but minutes-long; run them directly in a terminal, never under a watch mode.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2.1", "2.2", "2.3"] },
    { "id": 2, "tasks": ["2.4", "3.1"] },
    { "id": 3, "tasks": ["3.2", "4.1"] },
    { "id": 4, "tasks": ["4.2", "5.1", "5.2", "5.3", "5.5", "5.6", "6.1", "6.2"] },
    { "id": 5, "tasks": ["5.4", "5.7", "6.3", "7.1"] },
    { "id": 6, "tasks": ["7.2", "8.1", "8.2"] },
    { "id": 7, "tasks": ["8.3", "8.4"] },
    { "id": 8, "tasks": ["9.1"] },
    { "id": 9, "tasks": ["9.2"] },
    { "id": 10, "tasks": ["10"] },
    { "id": 11, "tasks": ["11.1", "11.2"] },
    { "id": 12, "tasks": ["12"] }
  ]
}
```
