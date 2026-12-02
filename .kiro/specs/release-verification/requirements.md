# Requirements Document

## Introduction

AgentProof AI (Steps 5–7 release) implements a local reviewer-support workflow:
review evidence collection → repair plan → preview rendering and verification →
explicit approval → evidence export. This feature adds a single repeatable
release-verification command that exercises that full pipeline against controlled
demo assets and reports a clear pass/fail result. It confirms that valid repairs
succeed end-to-end, that altered evidence is rejected by the existing integrity
checks, and that damaged previews are rejected — using deterministic corruption
inputs rather than random byte-flipping — by the existing verification step.
It reuses the existing test infrastructure rather than duplicating coverage,
discovering and reporting current suite counts at run time rather than asserting
historical counts as fixed targets. Required checks (the API/worker paths and
required test suites) must succeed; the run fails non-zero if any required check
cannot run. Only explicitly optional checks (such as browser E2E) may be skipped
without failing the run. The harness runs non-destructively against isolated
copies of demo assets, never reads or exposes `.env` secrets, and is a
verification harness, not a product-scope change.

## Glossary

- **System**: The release-verification harness comprising the verification entry
  point, the sandbox setup, the report generator, and the orchestration logic
  added by this feature.
- **Verification Entry Point**: The single user-facing command (for example
  `python verify_release.py` or `make verify-release`) that runs the full check.
- **Sandbox**: A temporary, self-contained workspace (isolated storage directory,
  isolated database, generated application token) created and destroyed by the
  Verification Entry Point, separate from production data.
- **Controlled Demo Assets**: The checked-in demo materials (for example
  `fixtures/late_text_test.mp4`, `fixtures/review.json`,
  `fixtures/legacy_approval_fixture.json`, and the synthetic cases of
  `analysis/golden_manifest.json`) that are controlled examples, not customer
  assets.
- **Existing Pipeline**: The application's review → plan → render/verify →
  approve → export flow, driven through the FastAPI app (`agentproof/api.py`),
  the worker (`agentproof/worker.py`), and the allowlisted CLI tools
  (`agentproof/services.py` `command` allowlist).
- **Evidence Integrity Check**: The existing hash validation in
  `evidence_integrity.py` (`check_plan_source`, `validate_sha256`) and
  `agentproof/services.py` (`verify_source`).
- **Preview Verification**: The existing check in `verify_preview.py` and the
  worker's verification step that a rendered preview matches the plan.
- **Release Report**: The pass/fail document emitted by the System, separating
  checks executed in this run from checks proposed or deferred, and labeling
  every check as required or optional.
- **Production Data**: Existing videos, reports, approvals, database contents,
  media volumes, and configuration of the running application, including
  `.env`, named Docker volumes, and the `storage/` directory.
- **Existing Tests**: The application's current test suites — the application
  test suite, the correction regression suite, `analysis/run_golden.py` golden
  cases, the frontend e2e flow (`frontend/e2e.mjs`) — as they exist at run
  time; recorded counts in `docs/VERIFICATION.md` and `docs/test-results/`
  are historical observations, not fixed targets.
- **Required Check**: A check whose inability to run fails the verification
  run with a non-zero exit code and a blocking reason: the API/worker positive
  path, the required negative paths, and the required test suites.
- **Optional Check**: A check explicitly designated optional (for example the
  browser e2e flow); WHEN unavailable, the System records it as skipped with
  the reason and the run may still pass.

## Requirements

### Requirement 1: Single repeatable verification command

**User Story:** As a release maintainer, I want one command that verifies the
full workflow, so that I can confirm a release before delivering it without
assembling individual test steps by hand.

#### Acceptance Criteria

1. THE System SHALL provide exactly one documented Verification Entry Point
   that executes the full release-verification sequence against Controlled Demo
   Assets in an isolated Sandbox.
2. WHEN the Verification Entry Point is invoked a second time in the same
   environment, THE System SHALL produce the same pass/fail outcome for
   identical inputs (repeatable).
3. THE Verification Entry Point SHALL exit with code 0 only when every
   required check either passes or is explicitly optional and skipped with a
   documented reason; WHEN a required check (the API/worker positive path, any
   required negative path, or a required test suite) cannot run, THE System
   SHALL exit non-zero and report the blocking reason. Only checks explicitly
   designated optional (for example the browser e2e flow) may be recorded as
   skipped without failing the run.
4. WHEN the Verification Entry Point completes, THE System SHALL write a Release
   Report to a documented location and print its summary to the console.
5. THE System SHALL document the Verification Entry Point in the existing
   operations documentation (`docs/OPERATIONS.md`) without altering any other
   product scope.
6. THE System SHALL designate each check as required or optional before
   execution, WHERE a check is optional (for example the browser e2e flow),
   THE System SHALL record the designation in the Release Report; all checks
   not explicitly designated optional SHALL be treated as required.

### Requirement 2: Positive path — valid repair succeeds end-to-end

**User Story:** As a release maintainer, I want a valid repair of a controlled
demo asset to succeed through the whole pipeline, so that I know the shipped
workflow still functions.

#### Acceptance Criteria

1. WHEN the Verification Entry Point drives the Existing Pipeline with a valid
   repair plan for a Controlled Demo Asset, THE System SHALL observe the plan
   progress through proposed → rendered → verified states.
2. WHEN the verification job for a valid rendered preview completes, THE System
   SHALL confirm the verification result records a successful preview
   verification.
3. WHEN the System submits a test-only approval for the verified preview, THE
   System SHALL confirm the approval is recorded with the reviewer name
   identifying it as an automated release verification (matching the existing
   `AUTOMATED BROWSER TEST ONLY` convention) and the plan reaches the approved
   state.
4. WHEN the export of the approved plan completes, THE System SHALL confirm the
   evidence bundle artifact exists and is downloadable, and the plan reaches the
   exported state.
5. WHEN the positive path drives the pipeline, THE System SHALL exercise it
   through the application's public interfaces (API and worker) using saved
   source-bound evidence, without invoking Gemini or live ASR.

### Requirement 3: Negative path — altered evidence is rejected

**User Story:** As a release maintainer, I want tampered evidence to be
rejected, so that a release cannot silently accept corrupted or mismatched
inputs.

#### Acceptance Criteria

1. WHEN the System alters the `source_sha256` of a stored review or plan in the
   Sandbox, THE System SHALL confirm the Evidence Integrity Check rejects the
   altered evidence with an error rather than accepting it.
2. WHEN the System replaces a stored source video with a different file having
   the same name in the Sandbox, THE System SHALL confirm `verify_source`
   (stored-hash comparison) blocks processing of that video.
3. WHEN a review report whose `source_sha256` does not match the video record is
   imported through the API in the Sandbox, THE System SHALL confirm the import
   endpoint returns an error status and the review is not recorded.
4. WHEN any negative-path check in this requirement is executed, THE System
   SHALL confirm the Existing Pipeline state remains blocked for that asset
   (no plan, render, approval, or export proceeds from the rejected evidence).

### Requirement 4: Negative path — damaged preview is rejected

**User Story:** As a release maintainer, I want a damaged or mismatched preview
to be rejected, so that an unverified render can never be approved.

#### Acceptance Criteria

1. WHEN the System places a deliberately invalid preview file (for example a
   truncated copy or garbage bytes) in the Sandbox before verification, THE
   System SHALL confirm the Preview Verification fails via the decoding-failure
   path and the plan does not reach the verified state.
2. WHEN a playable preview containing a known defect against the plan — a
   caption defect or a protected-region defect that fails content verification
   against the plan's timing/text evidence — is submitted for verification in
   the Sandbox, THE System SHALL confirm verification rejects it via the
   content-verification-failure path.
3. THE System SHALL construct the damaged-preview inputs of acceptance
   criteria 1 and 2 deterministically (truncation, garbage bytes, or a
   deliberately rendered content defect), and SHALL NOT rely on random
   byte-flipping as the corruption mechanism, because random byte-flipping may
   leave a playable video functionally unchanged.
4. WHEN a plan has not reached the verified state, THE System SHALL confirm the
   approval endpoint refuses the approval (409 or equivalent error), consistent
   with the existing guard in `agentproof/api.py`.
5. WHEN a verification failure is recorded in the Sandbox, THE System SHALL
   confirm the failure is captured in the job/plan state rather than being
   reported as a success.

### Requirement 5: Reuse of existing tests without duplication

**User Story:** As a release maintainer, I want the verification command to
reuse existing tests, so that coverage is not duplicated and the harness stays
maintainable.

#### Acceptance Criteria

1. THE System SHALL reuse the Existing Tests (application suite, correction
   regression suite, `analysis/run_golden.py` golden cases) by invoking them,
   not by reimplementing their logic.
2. WHEN the Verification Entry Point runs, THE System SHALL discover and execute
   the current application test suite and correction regression suite (rather
   than assuming recorded counts), SHALL treat their exit codes as required
   checks in the Release Report, and SHALL fail non-zero if either suite
   cannot run.
3. WHEN `analysis/run_golden.py` is executed as part of verification, THE System
   SHALL discover and report its actual case count and outcomes in the Release
   Report; recorded counts in `docs/test-results/` and `docs/VERIFICATION.md`
   SHALL be used only as a historical reference, not as a fixed target.
4. THE System SHALL NOT create new checks that duplicate an existing check's
   coverage; new checks SHALL only cover the release-verification orchestration
   itself (Sandbox setup, positive/negative paths, report generation).
5. WHERE a browser is available in the release environment, THE System SHALL
   offer the frontend e2e flow from `frontend/e2e.mjs` as an optional check;
   WHEN a browser is unavailable, THE System SHALL record that optional check
   as skipped with the reason, without failing the run.

### Requirement 6: Non-destructive execution

**User Story:** As the application owner, I want verification to leave all my
existing data intact, so that running a check never destroys reviewer work.

#### Acceptance Criteria

1. THE System SHALL execute all pipeline operations inside a Sandbox consisting
   of a temporary storage directory and a temporary database (SQLite or an
   isolated PostgreSQL schema/database), never the production database or
   `storage/` directory.
2. THE System SHALL copy Controlled Demo Assets into the Sandbox before use and
   SHALL NOT modify the originals in `fixtures/`, `analysis/`, or any media
   volume.
3. WHEN the Verification Entry Point finishes (success or failure), THE System
   SHALL remove its temporary Sandbox artifacts, or retain them under a
   documented `--keep` style option for debugging.
4. THE System SHALL NOT require Docker named volumes to be deleted, stopped
   services to be destroyed, or `docker compose down -v` to be run, and SHALL
   NOT invoke any of these.
5. WHEN the Verification Entry Point runs in an environment where the production
   application is running, THE System SHALL NOT connect to, write to, or stop
   the production services.

### Requirement 7: Secret handling

**User Story:** As the application owner, I want verification to never touch or
leak my credentials, so that running a check carries no secret-exposure risk.

#### Acceptance Criteria

1. THE System SHALL NOT read, parse, print, or transmit the contents of `.env`
   or any `GEMINI_API_KEY`, `APP_TOKEN`, or database-password value from the
   user's environment.
2. WHEN the Sandbox needs an application token, THE System SHALL generate a
   fresh random token inside the Sandbox rather than reading the production
   `APP_TOKEN`.
3. THE System SHALL generate the Release Report and console output such that
   no secret or environment-variable value appears in them.
4. WHEN the Verification Entry Point is invoked with production-like
   environment variables set, THE System SHALL still run using only
   Sandbox-generated values for its isolated services.

### Requirement 8: Scope guards

**User Story:** As the application owner, I want the verification feature to
stay inside the current product scope, so that no unreviewed capability or
claim ships with it.

#### Acceptance Criteria

1. THE System SHALL NOT add LoRA, SFT, RLHF, or any model-training capability.
2. THE System SHALL NOT change the product's workflow, endpoints, or data model
   except where the Verification Entry Point, Sandbox setup, and Release Report
   require new non-production code.
3. THE Release Report and its documentation SHALL NOT claim FDA compliance,
   21 CFR Part 11 validation, transcript accuracy, or regulatory certification;
   any status wording SHALL follow the existing "Reviewer support; no
   regulatory certification" convention.
4. WHEN the Release Report describes verified behavior, THE System SHALL label
   each check as required or optional and as executed, failed, or skipped in
   this run, SHALL record a required check that cannot run as failed with the
   blocking reason, and SHALL NOT label a proposed or deferred check as
   executed.

### Requirement 9: Release report content

**User Story:** As a release maintainer, I want a report that distinguishes
what actually ran from what is only proposed, so that I know exactly what a
pass means.

#### Acceptance Criteria

1. THE Release Report SHALL list every check with its designation (required or
   optional), its outcome (pass, fail, skipped), the command or interface
   exercised, and the duration.
2. THE Release Report SHALL contain an "Executed in this run" section listing
   only checks that actually ran, and a "Proposed or deferred" section listing
   checks not runnable in the current environment (for example live Gemini
   without credentials) with the blocking reason.
3. WHEN a required check cannot run (the API/worker positive path, a required
   negative path, or a required test suite), THE Release Report SHALL record
   that check as failed with the blocking reason, and the Verification Entry
   Point SHALL exit non-zero; THE System SHALL NOT record a required check as
   skipped.
4. WHEN a check fails, THE Release Report SHALL include the failing check's
   relevant error output (excluding any secret values, per Requirement 7).
5. THE Release Report SHALL record the environment versions it observed (for
   example Python, PostgreSQL if used, FFmpeg, Tesseract) without asserting
   compatibility beyond those versions.
6. THE Release Report SHALL report the actual test counts and outcomes of each
   executed suite discovered at run time, and SHALL present the recorded
   historical counts (for example those in `docs/VERIFICATION.md`) only as a
   reference comparison, not as pass criteria.
7. WHEN all executed required checks pass and only explicitly optional checks
   are skipped, THE System SHALL exit 0 and the report summary SHALL state
   that verification passed with skipped optional checks, never claiming the
   skipped checks passed.

## Verified by inspection (checks actually performed while authoring this spec)

Files read during authoring (no code, data, or configuration was modified, and
no application or test was executed):

- `README.md` — implemented scope table, data/model boundaries, command-line
  tool history, completion boundary.
- `START_HERE.md` — startup flow, demo seeding, workflow walkthrough, stopping
  guidance.
- `docs/VERIFICATION.md` — recorded passing checks, environment, "Not claimed
  as verified" list, deliberate boundaries.
- `docs/FUNCTION_INVENTORY.md` — function inventory for all modules.
- `analysis/run_golden.py` — read in full; confirmed it runs 18 manifest cases
  in an isolated temp directory, generates synthetic clips, and writes a
  golden report with pass/false-pass accounting.
- `analysis/golden_manifest.json` — read in full; confirmed the 18 case
  definitions and expected verdicts.
- `analysis/forensic_audit.log` — read; contains only timestamp entries.
- `fixtures/review.json` — read in part; confirmed source-bound evidence
  structure (`source_sha256`, findings) used for the controlled demo.
- `evidence_integrity.py` — read in full; confirmed `file_sha256`,
  `validate_sha256`, and `check_plan_source` implement the evidence integrity
  hash checks this feature's negative path relies on.
- `agentproof/api.py` — read in part (creation, authorization, review import,
  plan propose, render, approve, export, artifact endpoints); confirmed the
  state guards (only verified previews approvable, only approved plans
  exportable) and the `verify_source` call on media access.
- `agentproof/services.py` — read in full; confirmed `verify_source` hash
  check, `command` allowlist, `save_review` audit gate, and job queueing.
- `agentproof/config.py` — read in full; confirmed `Settings.load` reads
  `DATABASE_URL`, `APP_TOKEN`, `STORAGE_DIR` from the environment (relevant to
  the Sandbox design and secret handling).
- `agentproof/worker.py` — read in part; confirmed analysis job flow with
  per-job private workspace directories.
- `frontend/package.json` — read; confirmed test scripts (`node --test`) and
  Playwright dependency.
- `frontend/e2e.mjs` — read in full; confirmed the browser flow covers upload
  → evidence import or live analysis → triage → plan → render/verify →
  test-only approval → ZIP download.
- Session file-tree listing of the workspace.

Observations made from these reads (inspection only, no execution):

- The API already blocks: approval of non-verified plans (409), export without
  recorded approval, review import on source-hash mismatch (via
  `save_review`'s `source_sha256` comparison), and processing of changed
  source files (via `verify_source`).
- `analysis/run_golden.py` already provides an isolated, self-cleaning golden
  harness the verification command can invoke directly.
- `frontend/e2e.mjs` requires `APP_TOKEN` from the environment; per
  Requirement 7, the verification harness must supply a Sandbox-generated
  token, not the production one.

## Proposed checks (to be executed during implementation)

- Run the Verification Entry Point end-to-end in a Sandbox; confirm positive
  path states, both negative-path rejections, and exit codes.
- Run the application suite and correction regression suite; confirm their
  actual run-time counts and outcomes, comparing the recorded counts in
  `docs/VERIFICATION.md` (14 and 13) only as a historical reference.
- Run `analysis/run_golden.py`; confirm its actual run-time case count and
  outcomes (18/18 is the historical reference, not a fixed target).
- Tamper trial: altered `source_sha256`, replaced source video, deliberately
  invalid preview file (truncated or garbage bytes), and playable preview
  with a known caption or protected-region defect; confirm each is rejected
  via the intended failure path (integrity, stored-hash, decoding failure,
  content-verification failure).
- Idempotence trial: invoke the Verification Entry Point twice; confirm
  identical outcomes and that no production artifact changed (hash the
  `storage/` directory and demo fixtures before and after).
- Secret-safety trial: run with a canary value in `APP_TOKEN`/
  `GEMINI_API_KEY`; confirm the canary string does not appear in any report or
  console output.
- Optional browser e2e via `frontend/e2e.mjs` against the Sandbox with a
  generated token, when a browser is available.
