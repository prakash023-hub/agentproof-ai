# Function inventory
Actual functions/classes in this release. See CODE_EXPLAINED.md for their role in the workflow.

## `app.py`

## `attach_contrast.py`
- `main`

## `attach_layout.py`
- `main`

## `audio_windows.py`
- `extract_sound_windows`

## `build_review_report.py`
- `build_report`
- `main`

## `caption_contrast.py`
- `luminance`
- `main`

## `caption_layout.py`
- `parse_layout`
- `main`

## `caption_overlap.py`
- `find_caption_overlaps`

## `caption_text.py`
- `normalize_text`

## `case_validation.py`
- `validate_time`
- `validate_case`

## `ccn_check.py`
- `calculate_overlap`
- `calculate_total_overlap`
- `summary_status`

## `compare_speech_caption.py`
- `main`

## `evidence_integrity.py`
- `file_sha256`
- `validate_sha256`
- `check_plan_source`

## `export_approved.py`
- `main`

## `extract_caption_layout.py`
- `main`

## `interval_practice.py`
- `calculate_coverage`

## `make_caption.py`

## `match_transcript.py`
- `main`

## `presentation_validation.py`
- `validate_layout`
- `validate_contrast`

## `propose_repair.py`
- `file_sha256`
- `main`

## `record_approval.py`
- `file_hash`
- `main`

## `render_preview.py`
- `render_preview`

## `repair_validation.py`
- `validate_repair_plan`
- `main`

## `review_coverage.py`
- `summarize_coverage`

## `run_repair_demo.py`
- `main`

## `run_review_pipeline.py`
- `main`

## `scan_caption.py`
- `run_tool`
- `read_caption`
- `refine_boundary`
- `require_caption_continuity`
- `get_duration`
- `file_sha256`
- `main`

## `self_audit.py`
- `audit_report`
- `main`

## `setup_local.py`

## `transcribe_video.py`
- `file_sha256`
- `main`

## `verify_preview.py`
- `run_tool`
- `media_timing`
- `audio_hash`
- `caption_matches`
- `check_outside_frames`
- `main`

## `agentproof/__init__.py`

## `agentproof/agent.py`
- `review_digest`
- `generate_json`
  - `call`
- `validate_advice`
- `run_agent`

## `agentproof/api.py`
- `create_app`
  - `lifespan`
  - `authorize`
  - `video_for`
  - `plan_for`
  - `brief_video`
  - `health`
  - `videos`
  - `upload`
  - `detail`
  - `source_media`
  - `import_review`
  - `analyze`
  - `agent`
  - `propose`
  - `render`
  - `approve`
  - `retry_export`
  - `artifact`
  - `events`
  - `job`
  - `retry`

## `agentproof/config.py`
- `Settings`
  - `load`

## `agentproof/db.py`
- `now`
- `identity`
- `Base`
- `Video`
- `Job`
- `Finding`
- `Plan`
- `Verification`
- `Approval`
- `AgentRun`
- `AuditEvent`
- `Database`
  - `__init__`
  - `initialize`
  - `session`

## `agentproof/schemas.py`
- `StrictModel`
- `AnalysisRequest`
- `AgentRequest`
- `PlanRequest`
- `ApprovalRequest`
- `ReviewRequest`
- `Decision`
- `Advice`
- `Judge`

## `agentproof/services.py`
- `write_json`
- `safe_path`
- `verify_source`
- `command`
- `save_review`
- `queue`
- `active_job`

## `agentproof/worker.py`
- `process_one`
- `main`

## `scripts/recover_jobs.py`

## `scripts/seed_demo.py`
