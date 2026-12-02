"""Integration test for the positive-path driver (Task 4.1).

This is a DIRECT-invocation-only test: it launches the real sandbox, the
real uvicorn API and the real worker process, and runs the full
propose -> render -> verify -> approve -> export workflow against the
copied demo assets. It is deliberately kept out of the normal suite the
release harness invokes (pytest.ini `norecursedirs`); run it with:

    python -m pytest tests/integration/test_positive_path.py -q
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import verify_release as vr

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_positive_path_end_to_end():
    with vr.build_sandbox() as sandbox:
        # The freshness gate runs first; the positive path is only
        # attempted when the recorded evidence matches the asset bytes.
        fresh = vr.run_evidence_freshness(sandbox)
        assert fresh.outcome == vr.CheckStatus.PASS, (
            fresh.blocking_reason, fresh.error_output
        )

        api = vr.launch_api(sandbox)
        worker = vr.launch_worker(sandbox)
        try:
            outcome = vr.run_positive_path(sandbox, api=api, worker=worker)
        finally:
            worker.stop()
            api.stop()

        result = outcome.result
        assert result.outcome == vr.CheckStatus.PASS, (
            "positive path failed:\n"
            f"  blocking: {result.blocking_reason}\n"
            f"  error: {result.error_output}\n"
            f"  steps: {json.dumps(result.detail.get('steps', []), indent=2)}"
        )
        assert result.required is True
        assert result.layer == "api-worker"
        assert result.blocking_reason is None

        detail = result.detail
        # the asserted state sequence is exactly the product's states
        assert detail["state_sequence"] == [
            "proposed", "verified", "approved"
        ]
        # repair interval from the plan's own repairs[0], never the
        # review's text_start/text_end
        assert detail["repair_interval"]["start_sec"] == 12.0
        assert detail["repair_interval"]["end_sec"] == 14.0
        # only render + approval jobs, both completed (Req 2.5)
        assert detail["no_analysis_or_agent_jobs"] is True
        kinds = {j["kind"] for j in detail["jobs"]}
        assert kinds == {"render", "approval"}
        assert all(j["status"] == "completed" for j in detail["jobs"])
        # the automated-reviewer convention was used
        assert detail["reviewer"] == vr.POSITIVE_REVIEWER

        # artifacts exist inside the sandbox and are reusable
        artifacts = outcome.artifacts
        assert artifacts is not None
        assert artifacts.plan_json.is_file()
        assert artifacts.preview.is_file()
        assert artifacts.verification.is_file()
        assert artifacts.bundle.is_file()
        assert artifacts.approval.is_file()
        assert artifacts.bundle.stat().st_size > 0
        assert artifacts.bundle.read_bytes()[:4] == b"PK\x03\x04"
        assert artifacts.preview.stat().st_size > 2048

        # the verification JSON recorded success
        verification = json.loads(artifacts.verification.read_text())
        assert verification.get("passed") is True

        # the plan's own repair bounds drive the defect interval later
        plan = json.loads(artifacts.plan_json.read_text())
        assert plan["repairs"][0]["start_sec"] == artifacts.repair_start_sec
        assert plan["repairs"][0]["end_sec"] == artifacts.repair_end_sec
        assert (artifacts.repair_start_sec,
                artifacts.repair_end_sec) == (12.0, 14.0)

        # a scratch copy can be made without mutating the plan folder
        scratch = sandbox.root / "scratch-copy"
        copied = artifacts.make_scratch_copy(scratch)
        assert (copied / "plan.json").is_file()
        assert (copied / "preview.mp4").stat().st_size == \
            artifacts.preview.stat().st_size
        assert artifacts.plan_json.read_bytes() == \
            (copied / "plan.json").read_bytes()

        # the imported review's recorded hashes were never rewritten
        imported = json.loads(artifacts.review_json.read_text())
        assert imported["source_sha256"] == fresh.detail[
            "computed_video_sha256"
        ]
