"""Unit tests for the release-verification harness.

Groups:
- TestTask1*        : data models, check registry, exit codes, CLI (Task 1)
- TestSandbox*      : build_sandbox layout, assets, cleanup (Task 2.1)
- TestCanary*/Test*Env* : sandbox_env allowlist/canary trials (Task 2.2)
- TestLaunchers*    : subprocess launchers, run_tool, wait_for_job (Task 2.3)

Lightweight unit tests only — no full-harness runs. One unit-level
integration smoke (real uvicorn against a real sandbox) is included and
marked, with a short timeout.
"""

import hashlib
import http.server
import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import verify_release as vr


REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _mk_result(spec, outcome=None, blocking_reason=None, error=None):
    return vr.CheckResult(
        id=spec.id,
        title=spec.title,
        layer=spec.layer,
        required=spec.required,
        outcome=outcome or vr.CheckStatus.PASS,
        interface=spec.interface,
        duration_s=0.1,
        error_output=error,
        blocking_reason=blocking_reason,
        detail={},
    )


def _unimplemented_results(registry):
    return [spec.make_unimplemented_result() for spec in registry]


# ===========================================================================
# Task 1 — data models, registry, exit codes, CLI
# ===========================================================================

class TestExitCodeConstants:
    def test_exit_code_values(self):
        assert vr.EXIT_OK == 0
        assert vr.EXIT_CHECK_FAILURE == 1
        assert vr.EXIT_HARNESS_ERROR == 2

    def test_exit_code_rule_documented(self):
        assert vr.EXIT_CODE_RULE == "0 pass / 1 required-check failure / 2 harness error"

    def test_scope_note(self):
        assert vr.SCOPE_NOTE == "Reviewer support; no regulatory certification"


class TestCheckStatusAndResult:
    def test_status_values(self):
        assert vr.CheckStatus.PASS == "pass"
        assert vr.CheckStatus.FAIL == "fail"
        assert vr.CheckStatus.SKIPPED == "skipped"

    def test_checkresult_to_dict_roundtrip(self):
        r = vr.CheckResult(
            id="x", title="t", layer="cli", required=True,
            outcome="fail", interface="i", duration_s=1.5,
            error_output="e", blocking_reason="b", detail={"k": 1},
        )
        d = r.to_dict()
        assert set(d) == {"id", "title", "layer", "required", "outcome",
                         "interface", "duration_s", "error_output",
                         "blocking_reason", "detail"}
        assert d["detail"] == {"k": 1}

    def test_checkresult_default_detail_is_fresh_dict(self):
        r1 = vr.CheckResult("a", "t", "cli", True, "pass", "i", 0.0, None, None)
        r1.detail["x"] = 1
        r2 = vr.CheckResult("b", "t", "cli", True, "pass", "i", 0.0, None, None)
        assert r2.detail == {}

    def test_environment_versions_to_dict(self):
        ev = vr.EnvironmentVersions(
            python="3.12", ffmpeg="f", ffprobe="fp", tesseract="t",
            sqlite="3", node="20",
        )
        d = ev.to_dict()
        assert d["node"] == "20"
        d2 = vr.EnvironmentVersions("p", "f", "fp", "t", "s").to_dict()
        assert d2["node"] is None


class TestRegistry:
    EXPECTED_ORDER = [
        "evidence-freshness",
        "positive-path",
        "negative-integrity-hash",
        "negative-integrity-stored",
        "negative-integrity-source",
        "negative-approval-guard",
        "negative-worker-source-failure",
        "cli-negative-preview-decode",
        "cli-negative-preview-content",
        "suite-application",
        "suite-corrections",
        "suite-golden",
        "optional-browser-e2e",
    ]

    def test_registry_ids_in_order(self):
        registry = vr.build_registry()
        assert [s.id for s in registry] == self.EXPECTED_ORDER

    def test_registry_length(self):
        assert len(vr.build_registry()) == 13

    def test_only_browser_check_is_optional(self):
        registry = vr.build_registry()
        optional = [s for s in registry if not s.required]
        assert [s.id for s in optional] == ["optional-browser-e2e"]

    def test_registry_layers(self):
        by_id = {s.id: s for s in vr.build_registry()}
        assert by_id["evidence-freshness"].layer == "cli"
        assert by_id["positive-path"].layer == "api-worker"
        assert by_id["negative-worker-source-failure"].layer == "api-worker"
        assert by_id["cli-negative-preview-decode"].layer == "cli"
        assert by_id["cli-negative-preview-content"].layer == "cli"
        assert by_id["suite-application"].layer == "suite"
        assert by_id["suite-corrections"].layer == "suite"
        assert by_id["suite-golden"].layer == "suite"
        assert by_id["optional-browser-e2e"].layer == "api-worker"

    def test_registry_designation_is_static(self):
        # fn is not wired at registry build; designation decided before run
        for s in vr.build_registry():
            assert isinstance(s.required, bool)
            assert s.fn is None

    def test_registry_interfaces_populated(self):
        for s in vr.build_registry():
            assert s.interface and s.interface.strip()

    def test_unimplemented_required_is_fail_not_skipped(self):
        spec = next(s for s in vr.build_registry() if s.required)
        r = spec.make_unimplemented_result()
        assert r.outcome == vr.CheckStatus.FAIL
        assert r.blocking_reason == "check driver not yet implemented"

    def test_unimplemented_optional_is_skipped(self):
        spec = next(s for s in vr.build_registry() if not s.required)
        r = spec.make_unimplemented_result()
        assert r.outcome == vr.CheckStatus.SKIPPED
        assert r.blocking_reason.endswith("(optional)")


class TestCLIAndMain:
    def test_arg_defaults(self):
        args = vr.build_arg_parser().parse_args([])
        assert args.keep is False
        assert args.skip_browser is False
        assert args.report_dir == "./release-reports/"

    def test_arg_flags(self):
        args = vr.build_arg_parser().parse_args(
            ["--keep", "--skip-browser", "--report-dir", "/tmp/x"]
        )
        assert args.keep and args.skip_browser and args.report_dir == "/tmp/x"

    def test_help_exits_zero(self, capsys):
        with pytest.raises(SystemExit) as exc:
            vr.build_arg_parser().parse_args(["--help"])
        assert exc.value.code == 0

    def test_main_unimplemented_run_checks_is_harness_error(self, monkeypatch):
        def unavailable(*args, **kwargs):
            raise NotImplementedError("injected harness setup failure")
        monkeypatch.setattr(vr, "run_checks", unavailable)
        assert vr.main([]) == vr.EXIT_HARNESS_ERROR

    def test_main_all_required_pass_exit_0(self, monkeypatch):
        registry = vr.build_registry()
        results = [
            _mk_result(s) if s.required else
            vr.CheckResult(
                id=s.id, title=s.title, layer=s.layer, required=False,
                outcome=vr.CheckStatus.SKIPPED, interface=s.interface,
                duration_s=0.0, error_output=None,
                blocking_reason="no Chromium available", detail={},
            )
            for s in registry
        ]
        monkeypatch.setattr(vr, "run_checks", lambda *a, **k: results)
        assert vr.main([]) == vr.EXIT_OK

    def test_main_one_required_fail_exit_1(self, monkeypatch):
        registry = vr.build_registry()
        results = []
        failed = False
        for s in registry:
            if s.required and not failed:
                failed = True
                results.append(_mk_result(
                    s, outcome=vr.CheckStatus.FAIL,
                    blocking_reason="stale evidence: recorded source hash "
                                    "does not match the demo asset bytes",
                ))
            elif s.required:
                results.append(_mk_result(s))
            else:
                results.append(_mk_result(s, outcome=vr.CheckStatus.SKIPPED))
        monkeypatch.setattr(vr, "run_checks", lambda *a, **k: results)
        assert vr.main([]) == vr.EXIT_CHECK_FAILURE

    def test_main_unimplemented_required_maps_to_exit_1(self, monkeypatch):
        # A required check that cannot run is a failure (never skipped)
        registry = vr.build_registry()
        monkeypatch.setattr(vr, "run_checks",
                            lambda *a, **k: _unimplemented_results(registry))
        assert vr.main([]) == vr.EXIT_CHECK_FAILURE

    def test_main_skipped_optional_still_exit_0(self, monkeypatch):
        registry = vr.build_registry()
        results = [
            _mk_result(s) if s.required else
            _mk_result(s, outcome=vr.CheckStatus.SKIPPED,
                       blocking_reason="no Chromium available")
            for s in registry
        ]
        monkeypatch.setattr(vr, "run_checks", lambda *a, **k: results)
        assert vr.main([]) == vr.EXIT_OK

    def test_main_first_required_failure_surfaced(self, monkeypatch, capsys):
        registry = vr.build_registry()
        results = [
            _mk_result(s, outcome=vr.CheckStatus.FAIL,
                       blocking_reason="negative path accepted tampered input")
            for s in registry
        ]
        monkeypatch.setattr(vr, "run_checks", lambda *a, **k: results)
        assert vr.main([]) == vr.EXIT_CHECK_FAILURE
        err = capsys.readouterr().err
        assert "verification FAILED" in err


# ===========================================================================
# Task 2.1 — build_sandbox
# ===========================================================================

@pytest.fixture()
def sandbox():
    with vr.build_sandbox() as state:
        yield state


class TestSandboxLayout:
    def test_dirs_and_db_created(self, sandbox):
        assert sandbox.storage_dir.is_dir()
        assert sandbox.db_path.is_file()
        assert sandbox.root.name.startswith("ap-verify-")

    def test_database_url_form(self, sandbox):
        assert sandbox.database_url == f"sqlite:///{sandbox.db_path}"

    def test_db_is_valid_sqlite(self, sandbox):
        con = sqlite3.connect(sandbox.db_path)
        try:
            assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            con.close()

    def test_all_paths_inside_root(self, sandbox):
        root = sandbox.root
        assert sandbox.storage_dir.parent == root
        assert sandbox.db_path.parent == root
        for p in sandbox.assets.values():
            assert p.is_relative_to(root / "assets")

    def test_api_port_valid(self, sandbox):
        assert isinstance(sandbox.api_port, int)
        assert 1024 <= sandbox.api_port <= 65535

    def test_find_free_port_rebindable(self):
        port = vr.find_free_port()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", port))  # must not raise

    def test_token_fresh_and_long(self, sandbox):
        assert len(sandbox.token) >= 24
        with vr.build_sandbox() as other:
            assert other.token != sandbox.token

    def test_token_never_from_environment(self, monkeypatch):
        monkeypatch.setenv("APP_TOKEN", "canary-app-token-value-XYZ")
        with vr.build_sandbox() as state:
            assert state.token != "canary-app-token-value-XYZ"
            assert "canary" not in state.token


class TestSandboxAssets:
    def test_assets_copied_byte_exact(self, sandbox):
        for name, copied in sandbox.assets.items():
            src = None
            for sub, want in vr.DEMO_ASSETS:
                if want == name:
                    cand = REPO_ROOT / sub / name
                    if cand.is_file():
                        src = cand
            assert src is not None
            assert _sha256(src) == _sha256(copied)
            assert copied.parent == sandbox.root / "assets"

    def test_originals_unmodified(self):
        before = {
            _sha256(REPO_ROOT / sub / name)
            for sub, name in vr.DEMO_ASSETS
            if (REPO_ROOT / sub / name).is_file()
        }
        with vr.build_sandbox() as state:
            assert state.root.exists()
        after = {
            _sha256(REPO_ROOT / sub / name)
            for sub, name in vr.DEMO_ASSETS
            if (REPO_ROOT / sub / name).is_file()
        }
        assert before == after

    def test_missing_asset_skipped_not_error(self, monkeypatch):
        monkeypatch.setattr(
            vr, "DEMO_ASSETS",
            vr.DEMO_ASSETS + (("fixtures", "definitely-missing.mp4"),),
        )
        with vr.build_sandbox() as state:
            assert "definitely-missing.mp4" not in state.assets

    def test_required_demo_asset_present(self, sandbox):
        assert "late_text_test.mp4" in sandbox.assets
        assert "review.json" in sandbox.assets


class TestSandboxCleanup:
    def test_temp_tree_removed_on_exit(self):
        with vr.build_sandbox() as state:
            root = state.root
            assert root.exists()
        assert not root.exists()

    def test_keep_retains_tree(self):
        with vr.build_sandbox(keep=True) as state:
            root = state.root
            assert root.exists()
        try:
            assert root.exists()  # retained for debugging
            assert root.name.startswith("ap-verify-")
        finally:
            import shutil as _sh
            _sh.rmtree(root, ignore_errors=True)

    def test_cleanup_failure_does_not_raise(self, monkeypatch, capsys):
        def boom(src, **kw):
            raise OSError("locked")
        monkeypatch.setattr(vr.shutil, "rmtree", boom)
        with vr.build_sandbox() as state:
            root = state.root
        assert "sandbox cleanup failed" in capsys.readouterr().err
        monkeypatch.undo()  # restore the real rmtree for manual cleanup
        import shutil as _sh
        _sh.rmtree(root, ignore_errors=True)


# ===========================================================================
# Task 2.2 — sandbox_env / build_isolated_env (preserved)
# ===========================================================================

@pytest.fixture()
def canary_env(monkeypatch):
    """Export production-like canaries into the test process environment."""
    canaries = {
        "APP_TOKEN": "canary-app-token-value-XYZ",
        "GEMINI_API_KEY": "canary-gemini-key-XYZ",
        "POSTGRES_PASSWORD": "canary-pg-password-XYZ",
        "DATABASE_URL": "postgresql://canary:pass@prod/db",
        "STORAGE_DIR": "/prod/storage",
        "GEMINI_MODEL": "canary-model",
        "SECRET_EXTRA": "canary-secret-XYZ",
        "MY_API_CREDENTIAL": "canary-cred-XYZ",
    }
    for name, value in canaries.items():
        monkeypatch.setenv(name, value)
    yield canaries
    # monkeypatch undoes the setenv automatically


class TestCanaryTrials:
    """Requirement 7.1/7.4: canaries exported in the shell never leak."""

    def test_no_canary_values_in_env(self, sandbox, canary_env):
        env = vr.sandbox_env(sandbox)
        for name, value in canary_env.items():
            assert value not in env.values(), (
                f"canary value for {name} leaked into the constructed env"
            )

    def test_no_canary_names_in_env(self, sandbox, canary_env):
        env = vr.sandbox_env(sandbox)
        sandbox_managed = {
            "APP_TOKEN": sandbox.token,
            "DATABASE_URL": sandbox.database_url,
            "STORAGE_DIR": str(sandbox.storage_dir),
        }
        for name, canary in canary_env.items():
            if name in sandbox_managed:
                # These names exist but MUST carry the sandbox value,
                # never the exported production canary.
                assert env.get(name) == sandbox_managed[name], (
                    f"{name} present but not the sandbox value"
                )
            else:
                assert name not in env, (
                    f"forbidden env name {name} was inherited"
                )
                assert canary not in env.get(name, "")

    def test_secret_shaped_names_never_inherit(self, sandbox, monkeypatch):
        for name in (
            "FOO_TOKEN", "BAR_API_KEY", "BAZ_PASSWORD",
            "QUX_SECRET", "MY_CREDENTIAL",
        ):
            monkeypatch.setenv(name, "leaky")
        env = vr.sandbox_env(sandbox)
        for name in ("FOO_TOKEN", "BAR_API_KEY", "BAZ_PASSWORD",
                     "QUX_SECRET", "MY_CREDENTIAL"):
            assert name not in env


class TestAllowlistInheritance:
    def test_path_and_home_inherited(self, sandbox, monkeypatch):
        monkeypatch.setenv("PATH", "/usr/bin:/bin")
        monkeypatch.setenv("HOME", "/home/tester")
        env = vr.sandbox_env(sandbox)
        assert env["PATH"] == "/usr/bin:/bin"
        assert env["HOME"] == "/home/tester"

    def test_lc_vars_inherited(self, sandbox, monkeypatch):
        monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
        monkeypatch.setenv("LC_SOMEOTHER", "C")
        env = vr.sandbox_env(sandbox)
        assert env["LC_ALL"] == "en_US.UTF-8"
        assert env["LC_SOMEOTHER"] == "C"

    def test_unlisted_vars_not_inherited(self, sandbox, monkeypatch):
        monkeypatch.setenv("UNRELATED_VAR", "value")
        env = vr.sandbox_env(sandbox)
        assert "UNRELATED_VAR" not in env


class TestSandboxValues:
    def test_sandbox_values_set(self, sandbox):
        env = vr.sandbox_env(sandbox)
        assert env["DATABASE_URL"] == sandbox.database_url
        assert env["STORAGE_DIR"] == str(sandbox.storage_dir)
        assert env["APP_TOKEN"] == sandbox.token
        assert env["PYTHONDONTWRITEBYTECODE"] == "1"

    def test_sandbox_token_is_generated_not_inherited(self, sandbox, canary_env):
        env = vr.sandbox_env(sandbox)
        assert env["APP_TOKEN"] == sandbox.token
        assert env["APP_TOKEN"] != "canary-app-token-value-XYZ"

    def test_extra_values_applied(self, sandbox):
        env = vr.sandbox_env(sandbox, extra={"APP_URL": "http://127.0.0.1:8123"})
        assert env["APP_URL"] == "http://127.0.0.1:8123"
        assert env["DATABASE_URL"] == sandbox.database_url


class TestFreshDict:
    def test_env_is_fresh_dict_per_call(self, sandbox):
        env1 = vr.sandbox_env(sandbox)
        env2 = vr.sandbox_env(sandbox)
        assert env1 is not env2
        assert env1 == env2  # same inputs, equal content

    def test_mutation_does_not_leak(self, sandbox):
        env1 = vr.sandbox_env(sandbox)
        env1["APP_TOKEN"] = "tampered"
        env2 = vr.sandbox_env(sandbox)
        assert env2["APP_TOKEN"] == sandbox.token

    def test_env_never_mutates_os_environ(self, sandbox):
        before = dict(os.environ)
        vr.sandbox_env(sandbox)
        assert dict(os.environ) == before


class TestBuildIsolatedEnv:
    """The per-suite constructor suite checks (task 7) will call."""

    def test_isolated_env_for_suite(self, tmp_path):
        token = secrets.token_urlsafe(32)
        env = vr.build_isolated_env(
            database_url=f"sqlite:///{tmp_path}/suite.db",
            storage_dir=tmp_path / "suite-storage",
            token=token,
        )
        assert env["DATABASE_URL"] == f"sqlite:///{tmp_path}/suite.db"
        assert env["STORAGE_DIR"] == str(tmp_path / "suite-storage")
        assert env["APP_TOKEN"] == token

    def test_isolated_env_excludes_secrets(self, tmp_path, canary_env):
        env = vr.build_isolated_env(
            database_url=f"sqlite:///{tmp_path}/s.db",
            storage_dir=tmp_path,
            token=secrets.token_urlsafe(32),
        )
        for value in canary_env.values():
            assert value not in env.values()

    def test_sandbox_env_delegates(self, sandbox):
        env = vr.sandbox_env(sandbox)
        assert env["DATABASE_URL"] == sandbox.database_url


# ===========================================================================
# Task 2.3 — subprocess launchers, run_tool, wait_for_job
# ===========================================================================

SLEEP_ARGV = ["-c", "import time; time.sleep(60)"]


class TestStopProcess:
    def test_terminate_then_reap(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"]
        )
        vr._stop_process(proc, timeout=5)
        assert proc.poll() is not None

    def test_kill_fallback(self):
        # A process that ignores SIGTERM forces the SIGKILL path.
        script = (
            "import signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "time.sleep(60)\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", script])
        time.sleep(0.5)  # let the handler install
        vr._stop_process(proc, timeout=1)
        assert proc.poll() is not None


class TestWorkerHandle:
    def _handle(self, sandbox):
        return vr.WorkerHandle(
            sandbox, env=vr.sandbox_env(sandbox),
            python=sys.executable, argv=SLEEP_ARGV,
        )

    def test_start_stop_cycle(self, sandbox):
        h = self._handle(sandbox)
        assert not h.running
        h.start()
        assert h.running
        h.stop()
        assert not h.running
        # restartable: the queue-then-replace ordering needs this
        h.start()
        assert h.running and h.starts == 2
        h.stop()

    def test_queue_then_replace_ordering_supported(self, sandbox):
        h = vr.launch_worker(sandbox, start=False, python=sys.executable,
                             argv=SLEEP_ARGV)
        # jobs could be queued here while the worker is stopped
        assert not h.running
        h.start()  # started only after the queue/replace step
        assert h.running
        h.stop()

    def test_start_is_idempotent(self, sandbox):
        h = self._handle(sandbox)
        h.start()
        h.start()
        assert h.starts == 1
        h.stop()

    def test_stop_before_start_noop(self, sandbox):
        h = self._handle(sandbox)
        h.stop()  # must not raise

    def test_logs_go_to_sandbox_files(self, sandbox):
        h = self._handle(sandbox)
        h.start()
        time.sleep(0.3)
        h.stop()
        assert h.log_path is not None
        assert h.log_path.is_relative_to(sandbox.root / "logs")
        # each restart gets its own numbered log
        h.start()
        time.sleep(0.1)
        h.stop()
        assert (sandbox.root / "logs" / "worker-1.log").exists()
        assert (sandbox.root / "logs" / "worker-2.log").exists()

    def test_real_worker_starts_and_stops(self, sandbox):
        # The REAL unmodified worker process under the sandbox env.
        h = vr.launch_worker(sandbox)
        try:
            assert h.running
            deadline = time.time() + 15
            while time.time() < deadline:
                if "worker ready" in h.tail_output().lower():
                    break
                time.sleep(0.2)
            assert "worker ready" in h.tail_output().lower()
        finally:
            h.stop()
        assert not h.running

    def test_worker_env_is_isolated(self, sandbox, canary_env):
        h = self._handle(sandbox)
        for value in canary_env.values():
            assert value not in h._env.values()
        assert h._env["APP_TOKEN"] == sandbox.token


class TestLaunchAPI:
    def test_early_exit_raises_runtime_error(self, sandbox):
        with pytest.raises(RuntimeError, match="exited early"):
            vr.launch_api(
                sandbox, python=sys.executable,
                argv=["-c", "import sys; sys.exit(1)"],
                ready_timeout=10,
            )

    def test_readiness_timeout_raises(self, sandbox):
        with pytest.raises(TimeoutError, match="did not become ready"):
            vr.launch_api(
                sandbox, python=sys.executable,
                argv=SLEEP_ARGV, ready_timeout=1.5,
            )

    def test_real_api_smoke(self, sandbox):
        """Unit-level integration: the REAL uvicorn API under the sandbox
        env answers /api/health, guards token auth, and stops cleanly."""
        import urllib.request
        api = vr.launch_api(sandbox)
        try:
            assert api.running
            status, body = vr._http_request(
                "GET", f"{api.base_url}/api/health"
            )
            assert status == 200
            assert b"Reviewer support" in body
            # protected endpoints require the sandbox token
            status, _ = vr._http_request(
                "GET", f"{api.base_url}/api/videos"
            )
            assert status in (401, 403)
            status, _ = vr._http_request(
                "GET", f"{api.base_url}/api/videos", token=sandbox.token
            )
            assert status == 200
            assert api.base_url == f"http://127.0.0.1:{sandbox.api_port}"
        finally:
            api.stop()
        assert not api.running

    def test_api_log_in_sandbox_never_console(self, sandbox, canary_env,
                                              capsys):
        api = vr.launch_api(sandbox)
        try:
            assert api.log_path.is_relative_to(sandbox.root / "logs")
        finally:
            api.stop()
        # nothing from the child was echoed to our console
        out = capsys.readouterr()
        assert "uvicorn" not in out.out and "uvicorn" not in out.err


class TestRunTool:
    def _env(self, sandbox):
        return vr.sandbox_env(sandbox)

    def test_success_capture(self, sandbox):
        run = vr.run_tool(
            [sys.executable, "-c", "print('hello-tool')"],
            env=self._env(sandbox), cwd=REPO_ROOT,
        )
        assert run.returncode == 0
        assert "hello-tool" in run.output
        assert not run.timed_out
        assert run.duration_s >= 0

    def test_nonzero_exit_captured(self, sandbox):
        run = vr.run_tool(
            [sys.executable, "-c",
             "import sys; print('boom', file=sys.stderr); sys.exit(3)"],
            env=self._env(sandbox), cwd=REPO_ROOT,
        )
        assert run.returncode == 3
        assert "boom" in run.output  # stderr merged into output

    def test_timeout_recorded(self, sandbox):
        run = vr.run_tool(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            env=self._env(sandbox), cwd=REPO_ROOT, timeout=1.0,
        )
        assert run.timed_out
        assert run.returncode is None

    def test_log_written_to_dir(self, sandbox):
        run = vr.run_tool(
            [sys.executable, "-c", "print('logged')"],
            env=self._env(sandbox), cwd=REPO_ROOT,
            log_dir=sandbox.root / "logs", log_name="tool-x.log",
        )
        assert run.log_path == sandbox.root / "logs" / "tool-x.log"
        assert "logged" in run.log_path.read_text()

    def test_output_truncated_to_4000(self, sandbox):
        run = vr.run_tool(
            [sys.executable, "-c", "print('x' * 100000)"],
            env=self._env(sandbox), cwd=REPO_ROOT,
        )
        assert len(run.output) <= 4000
        assert "x" in run.output


class TestHttpRequest:
    def test_200_and_error_status(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/ok":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"status": "ok"}')
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            status, body = vr._http_request("GET", f"{base}/ok")
            assert status == 200 and b"ok" in body
            status, _ = vr._http_request("GET", f"{base}/missing")
            assert status == 404
            # token header accepted
            status, body = vr._http_request("GET", f"{base}/ok", token="t")
            assert status == 200
        finally:
            server.shutdown()
            server.server_close()

    def test_connection_failure_raises(self):
        port = vr.find_free_port()
        with pytest.raises(OSError):
            vr._http_request("GET", f"http://127.0.0.1:{port}/x",
                             timeout=2.0)


class TestWaitForJob:
    def _job_server(self, states):
        """Real HTTP server returning queued... then a terminal state."""
        state = {"i": 0}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/api/jobs/job-1":
                    idx = min(state["i"], len(states) - 1)
                    state["i"] += 1
                    payload = {"id": "job-1", "status": states[idx]}
                    body = json.dumps(payload).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def test_polls_until_completed(self):
        server = self._job_server(["queued", "running", "completed"])
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            job = vr.wait_for_job(base, token="t", job_id="job-1",
                                  timeout=10, poll=0.05)
            assert job["status"] == "completed"
        finally:
            server.shutdown()
            server.server_close()

    def test_polls_until_failed(self):
        server = self._job_server(["queued", "failed"])
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            job = vr.wait_for_job(base, token="t", job_id="job-1",
                                  timeout=10, poll=0.05)
            assert job["status"] == "failed"
        finally:
            server.shutdown()
            server.server_close()

    def test_timeout_raises(self):
        server = self._job_server(["queued"])
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            with pytest.raises(TimeoutError, match="job-1"):
                vr.wait_for_job(base, token="t", job_id="job-1",
                                timeout=1.0, poll=0.05)
        finally:
            server.shutdown()
            server.server_close()

    def test_non_200_keeps_polling(self):
        # a 404 (e.g. job not visible yet) must not abort the wait
        state = {"i": 0}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                state["i"] += 1
                if state["i"] < 3:
                    self.send_response(404)
                    self.end_headers()
                    return
                body = json.dumps({"id": "j", "status": "completed"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            job = vr.wait_for_job(base, token="t", job_id="j",
                                  timeout=10, poll=0.05)
            assert job["status"] == "completed"
        finally:
            server.shutdown()
            server.server_close()


class TestLauncherIsolation:
    def test_launchers_never_import_agentproof_in_harness(self):
        source = (REPO_ROOT / "verify_release.py").read_text()
        assert "import agentproof" not in source
        assert "from agentproof" not in source

    def test_launch_api_never_binds_8000(self, sandbox):
        # free-port probe: the chosen port is an ephemeral probe result,
        # never the production default 8000
        assert sandbox.api_port != 8000
        port = vr.find_free_port()
        assert port != 8000


# ===========================================================================
# Task 3.1 — evidence-freshness gate (fail-closed, no hash rewriting)
# ===========================================================================

RECORDED_SOURCE_SHA256 = (
    "5b97c578f1e17c044951a3523ad2bdc0dee7d656b01049ff9877a8a36b5f71b9"
)


class TestFileSha256Helper:
    def test_known_vector(self, tmp_path):
        target = tmp_path / "abc.bin"
        target.write_bytes(b"abc")
        assert vr.file_sha256(target) == (
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        )

    def test_empty_file(self, tmp_path):
        target = tmp_path / "empty.bin"
        target.write_bytes(b"")
        assert vr.file_sha256(target) == hashlib.sha256(b"").hexdigest()

    def test_matches_fixture_bytes(self):
        assert vr.file_sha256(
            REPO_ROOT / "fixtures" / "late_text_test.mp4"
        ) == RECORDED_SOURCE_SHA256

    def test_large_file_streamed(self, tmp_path):
        target = tmp_path / "big.bin"
        target.write_bytes(os.urandom(1 << 18))
        assert vr.file_sha256(target) == _sha256(target)


class TestHashCollectors:
    def _load(self, *parts):
        return json.loads((REPO_ROOT.joinpath(*parts)).read_text())

    def test_review_bindings_all_source_hashes(self):
        review = self._load("fixtures", "review.json")
        bindings = vr.collect_review_hash_bindings(review)
        assert len(bindings["video_bound"]) >= 5
        for where, value in bindings["video_bound"]:
            assert where.endswith(".source_sha256")
            assert value == RECORDED_SOURCE_SHA256
        assert "$.source_sha256" in [w for w, _ in bindings["video_bound"]]

    def test_review_derived_hashes_unverifiable(self):
        review = self._load("fixtures", "review.json")
        bindings = vr.collect_review_hash_bindings(review)
        unverifiable_wheres = [w for w, _, _ in bindings["unverifiable"]]
        assert any("frame_sha256" in w for w in unverifiable_wheres)
        assert any("tsv_sha256" in w for w in unverifiable_wheres)
        # nothing derived is treated as video-bound
        for where, _ in bindings["video_bound"]:
            assert "frame" not in where and "tsv" not in where

    def test_legacy_bindings(self):
        legacy = self._load("fixtures", "legacy_approval_fixture.json")
        bindings = vr.collect_legacy_hash_bindings(legacy)
        video_bound = dict(bindings["video_bound"])
        assert video_bound.get("$.files.source.sha256") == RECORDED_SOURCE_SHA256
        unverifiable_wheres = [w for w, _, _ in bindings["unverifiable"]]
        assert any("files.plan" in w for w in unverifiable_wheres)
        assert any("files.preview" in w for w in unverifiable_wheres)
        assert any("verification_report_sha256" in w for w in unverifiable_wheres)
        assert any("audio_sha256" in w for w in unverifiable_wheres)

    def test_legacy_none_is_empty(self):
        bindings = vr.collect_legacy_hash_bindings(None)
        assert bindings["video_bound"] == []
        assert bindings["unverifiable"] == []

    def test_golden_manifest_has_no_hash_fields(self):
        manifest = self._load("analysis", "golden_manifest.json")
        assert vr.golden_manifest_hash_fields(manifest) == []

    def test_golden_manifest_scan_fields_when_present(self):
        # The scanner only reports fields that ACTUALLY exist; it must
        # never invent them (safeguard), but a manifest that did record a
        # hash field would be picked up.
        synthetic = {"cases": [{"id": "x", "sha256": "ab" * 32}]}
        fields = vr.golden_manifest_hash_fields(synthetic)
        assert len(fields) == 1
        assert fields[0][0] == "$.cases[0].sha256"

    def test_stale_reason_constant(self):
        assert vr.STALE_EVIDENCE_REASON == (
            "stale evidence: recorded source hash does not match the "
            "demo asset bytes"
        )


class TestEvidenceFreshnessCheck:
    def _spec(self):
        return next(
            s for s in vr.build_registry() if s.id == "evidence-freshness"
        )

    def _run(self, sandbox):
        return vr.run_evidence_freshness(sandbox, self._spec())

    def test_pass_on_genuine_fixture(self, sandbox):
        result = self._run(sandbox)
        assert result.outcome == vr.CheckStatus.PASS
        assert result.required is True
        assert result.layer == "cli"
        assert result.blocking_reason is None
        assert result.duration_s >= 0
        assert result.detail["computed_video_sha256"] == RECORDED_SOURCE_SHA256
        assert result.detail["mismatches"] == []
        # review.json's source hashes plus the legacy source hash verified
        assert "$.source_sha256" in result.detail["verified_hashes"]
        assert "$.files.source.sha256" in result.detail["verified_hashes"]
        assert result.detail["recorded_source_hash_count"] >= 6
        assert result.detail["no_hash_rewriting"] is True

    def test_pass_documents_unverifiable_hashes(self, sandbox):
        result = self._run(sandbox)
        not_verified_wheres = [e["where"] for e in result.detail["not_verified"]]
        # derived artifacts in the review + plan/preview/verification in
        # the legacy fixture are documented, not invented
        assert any("frame_sha256" in w for w in not_verified_wheres)
        assert any("files.plan" in w for w in not_verified_wheres)
        assert any("verification_report_sha256" in w for w in not_verified_wheres)
        for entry in result.detail["not_verified"]:
            assert entry["reason"].strip()

    def test_golden_manifest_documented_not_invented(self, sandbox):
        result = self._run(sandbox)
        gm = result.detail["golden_manifest"]
        assert gm["hash_fields_present"] == 0
        assert "never invented" in gm["note"]
        # nothing from the manifest appears among verified hashes
        assert all(
            not w.startswith("$.cases") for w in result.detail["verified_hashes"]
        )

    def test_byte_modified_copy_fails_stale(self, sandbox):
        # tamper ONLY the sandbox copy of the demo video
        video = sandbox.assets["late_text_test.mp4"]
        original_bytes = video.read_bytes()
        video.write_bytes(original_bytes + b"\x00")
        result = self._run(sandbox)
        assert result.outcome == vr.CheckStatus.FAIL
        assert result.blocking_reason == vr.STALE_EVIDENCE_REASON
        assert result.error_output is not None
        assert RECORDED_SOURCE_SHA256 in result.error_output
        assert result.detail["computed_video_sha256"] != RECORDED_SOURCE_SHA256
        assert result.detail["mismatches"], "mismatch must be recorded"
        assert result.detail["no_hash_rewriting"] is True

    def test_mismatch_never_rewrites_recorded_hashes(self, sandbox):
        video = sandbox.assets["late_text_test.mp4"]
        review = sandbox.assets["review.json"]
        fixture_bytes = (REPO_ROOT / "fixtures" / "review.json").read_bytes()
        video.write_bytes(video.read_bytes()[:-1] + b"\xff")
        result = self._run(sandbox)
        assert result.outcome == vr.CheckStatus.FAIL
        # the copied review is untouched: the recorded hash survives
        assert review.read_bytes() == fixture_bytes
        assert RECORDED_SOURCE_SHA256 in review.read_text()
        # and so is the repo fixture itself
        assert _sha256(REPO_ROOT / "fixtures" / "review.json") == _sha256(review)
        # the sandbox copy was NOT rebound to the tampered bytes
        assert result.detail["computed_video_sha256"] != RECORDED_SOURCE_SHA256

    def test_missing_video_asset_fails(self, sandbox):
        sandbox.assets["late_text_test.mp4"].unlink()
        result = self._run(sandbox)
        assert result.outcome == vr.CheckStatus.FAIL
        assert result.required is True  # never skipped
        assert "missing" in result.blocking_reason
        assert "late_text_test.mp4" in result.blocking_reason

    def test_missing_review_fails(self, sandbox):
        sandbox.assets["review.json"].unlink()
        result = self._run(sandbox)
        assert result.outcome == vr.CheckStatus.FAIL
        assert "review.json" in result.blocking_reason

    def test_no_recorded_source_hash_is_stale(self, sandbox):
        # strip every recorded hash from the sandbox COPIES (originals
        # untouched): the evidence chain is unbound, so the gate fails
        sandbox.assets["review.json"].write_text("{}")
        sandbox.assets["legacy_approval_fixture.json"].write_text("{}")
        result = self._run(sandbox)
        assert result.outcome == vr.CheckStatus.FAIL
        assert result.blocking_reason == vr.STALE_EVIDENCE_REASON
        assert result.detail["recorded_source_hash_count"] == 0

    def test_check_runs_first_in_registry(self):
        registry = vr.build_registry()
        assert registry[0].id == "evidence-freshness"
        assert registry[0].layer == "cli"
        assert registry[0].required is True

    def test_check_needs_no_api_or_worker(self, sandbox, monkeypatch):
        # The check is a pure file comparison: it must never launch the
        # API, the worker, or any tool subprocess.
        launched = []
        monkeypatch.setattr(
            vr, "launch_api",
            lambda *a, **k: launched.append("api") or (_ for _ in ()).throw(
                AssertionError("launch_api must not be called")),
        )
        monkeypatch.setattr(
            vr, "launch_worker",
            lambda *a, **k: launched.append("worker") or (_ for _ in ()).throw(
                AssertionError("launch_worker must not be called")),
        )
        monkeypatch.setattr(
            vr, "run_tool",
            lambda *a, **k: launched.append("tool") or (_ for _ in ()).throw(
                AssertionError("run_tool must not be called")),
        )
        result = self._run(sandbox)
        assert result.outcome == vr.CheckStatus.PASS
        assert launched == []


# ===========================================================================
# Task 4.1 — positive-path driver (mocked HTTP layer, no server)
# ===========================================================================

class _FakeAPI:
    def __init__(self):
        self.base_url = "http://127.0.0.1:65535"
        self.running = True
        self.stopped = False

    def stop(self):
        self.stopped = True

    def tail_output(self, limit=4000):
        return ""


class _FakeWorker:
    def __init__(self):
        self.running = True
        self.stopped = False

    def stop(self):
        self.stopped = True

    def tail_output(self, limit=4000):
        return ""


class _ScriptedHttp:
    """Replaces vr._http_request with an ordered (method, path) script.

    Each call must match the next entry; the mock also remembers the
    exact request bodies so tests can assert on what was sent.
    """

    def __init__(self, script):
        # script: list of (method, path, status, body_bytes_or_dict)
        self.script = list(script)
        self.calls = []  # (method, url, data_bytes)

    def __call__(self, method, url, token=None, data=None, timeout=10.0,
                 headers=None):
        self.calls.append((method, url, data))
        assert self.script, f"unexpected HTTP call {method} {url}"
        want_method, want_path, status, body = self.script.pop(0)
        assert method == want_method, f"{method} != {want_method} for {url}"
        assert url.endswith(want_path), f"{url} does not end with {want_path}"
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        if isinstance(body, str):
            body = body.encode()
        return status, body


def _prep_sandbox_files(sandbox, video_id="vid-1", plan_id="plan-1"):
    """Create the sandbox-storage files the driver verifies on disk."""
    video_src = sandbox.storage_dir / "videos" / video_id / "source.mp4"
    video_src.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(sandbox.assets["late_text_test.mp4"], video_src)
    plan_folder = sandbox.storage_dir / "plans" / plan_id
    plan_folder.mkdir(parents=True, exist_ok=True)
    (plan_folder / "plan.json").write_text(json.dumps({
        "schema_version": "1.0",
        "source_video": str(video_src),
        "source_sha256": RECORDED_SOURCE_SHA256,
        "status": "proposed",
        "repairs": [{"start_sec": 12.0, "end_sec": 14.0}],
    }))
    return video_src, plan_folder


MP4_HEAD = b"\x00\x00\x00\x18ftypisom\x00\x00" + b"\x11" * 4096
BUNDLE = b"PK\x03\x04" + b"zipdata" * 512


def _positive_script(video_id="vid-1", plan_id="plan-1",
                     render_status="completed", approve_status="completed",
                     upload_status=201, import_status=200,
                     import_body=None):
    plan_payload = {
        "schema_version": "1.0",
        "source_video": "/anywhere/source.mp4",
        "source_sha256": RECORDED_SOURCE_SHA256,
        "status": "proposed",
        "timing_basis": "Explicit CLI input; not validated speech timing",
        "repairs": [{
            "id": "repair-001", "finding_id": "finding-002",
            "operation": "add_caption_overlay",
            "start_sec": 12.0, "end_sec": 14.0,
            "text": "May cause dizziness",
            "placement": "bottom", "style": "white_on_black",
        }],
    }
    review = json.loads(
        (REPO_ROOT / "fixtures" / "review.json").read_text()
    )
    n_findings = len(review["findings"])

    def detail(plan_status, jobs, has_review=True):
        return {
            "id": video_id, "filename": "late_text_test.mp4",
            "sha256": RECORDED_SOURCE_SHA256, "duration": 25.0,
            "has_review": has_review, "report": review, "findings": [],
            "jobs": jobs, "plans": [
                {"id": plan_id, "status": plan_status, "data": plan_payload,
                 "current_review_matches": True},
            ],
            "agent": None,
        }

    script = [
        ("POST", f"/api/videos", upload_status,
         {"id": video_id, "filename": "late_text_test.mp4",
          "sha256": RECORDED_SOURCE_SHA256, "duration": 25.0,
          "created_at": "t", "has_review": False}),
    ]
    if upload_status != 201:
        return script
    script += [
        ("POST", f"/api/videos/{video_id}/review", import_status,
         import_body or {"status": "needs_review",
                         "findings": n_findings}),
    ]
    if import_status != 200:
        return script
    script += [
        ("GET", f"/api/videos/{video_id}", 200, detail("proposed", [])),
        ("POST", f"/api/videos/{video_id}/plans", 201,
         {"id": plan_id, "status": "proposed", "data": plan_payload}),
        ("POST", f"/api/plans/{plan_id}/render", 202, {"job_id": "job-r"}),
        ("GET", "/api/jobs/job-r", 200,
         {"id": "job-r", "kind": "render", "status": render_status,
          "error": None if render_status == "completed" else
          "verify_preview.py failed: decode"}),
    ]
    if render_status != "completed":
        return script
    script += [
        ("GET", f"/api/videos/{video_id}", 200,
         detail("verified", [{"id": "job-r", "kind": "render",
                              "status": "completed", "error": None}])),
        ("GET", f"/api/plans/{plan_id}/preview", 200, MP4_HEAD),
        ("GET", f"/api/plans/{plan_id}/verification", 200,
         {"passed": True, "timing_matches": True,
          "audio_samples_identical": True}),
        ("POST", f"/api/plans/{plan_id}/approve", 202, {"job_id": "job-a"}),
        ("GET", "/api/jobs/job-a", 200,
         {"id": "job-a", "kind": "approval", "status": approve_status,
          "error": None}),
    ]
    if approve_status != "completed":
        return script
    jobs = [
        {"id": "job-r", "kind": "render", "status": "completed",
         "error": None},
        {"id": "job-a", "kind": "approval", "status": "completed",
         "error": None},
    ]
    script += [
        ("GET", f"/api/videos/{video_id}", 200, detail("approved", jobs)),
        ("GET", f"/api/plans/{plan_id}/approval", 200,
         {"reviewer": vr.POSITIVE_REVIEWER, "decision": "approved",
          "scope": "test"}),
        ("GET", f"/api/plans/{plan_id}/bundle", 200, BUNDLE),
        ("GET", f"/api/videos/{video_id}", 200, detail("approved", jobs)),
    ]
    return script


class TestMultipartBody:
    def test_shape_and_content_type(self):
        body, ctype = vr.multipart_file_body(
            "file", "late_text_test.mp4", b"ABCDE",
        )
        assert ctype.startswith("multipart/form-data; boundary=ap-verify-")
        boundary = ctype.split("boundary=", 1)[1]
        assert f"--{boundary}".encode() in body
        assert body.endswith(f"--{boundary}--\r\n".encode())
        assert b'name="file"' in body
        assert b'filename="late_text_test.mp4"' in body
        assert b"ABCDE" in body
        assert b"Content-Type: video/mp4" in body

    def test_only_basename_used(self):
        # path traversal in the filename never escapes the field name
        body, _ = vr.multipart_file_body(
            "file", "../../etc/passwd.mp4", b"x"
        )
        assert b"../../" not in body
        assert b'filename="passwd.mp4"' in body

    def test_unique_boundaries(self):
        b1, c1 = vr.multipart_file_body("file", "a.mp4", b"x")
        b2, c2 = vr.multipart_file_body("file", "a.mp4", b"x")
        assert c1 != c2


class TestRewriteSourceVideoPaths:
    def test_only_paths_change_hashes_untouched(self):
        original = (REPO_ROOT / "fixtures" / "review.json").read_text()
        report = json.loads(original)
        before_hashes = [
            (p, v) for p, v in vr.collect_review_hash_bindings(report)
            ["video_bound"]
        ]
        target = Path("/sandbox/storage/videos/vid-1/source.mp4")
        count = vr.rewrite_source_video_paths(report, target)
        assert count == 3  # caption/speech/layout evidence
        after = json.loads(json.dumps(report))
        for section in ("caption_evidence", "speech_evidence",
                        "layout_evidence"):
            assert after[section]["source_video"] == str(target)
        # every recorded source hash is untouched
        after_hashes = [
            (p, v) for p, v in vr.collect_review_hash_bindings(after)
            ["video_bound"]
        ]
        assert before_hashes == after_hashes
        assert len(after_hashes) >= 5
        # and the recorded root hash still matches the fixture bytes
        assert after["source_sha256"] == RECORDED_SOURCE_SHA256

    def test_nested_lists_walked(self):
        doc = {"a": [{"source_video": "x", "other": 1}],
               "b": {"source_video": "y", "sha": "z"}}
        count = vr.rewrite_source_video_paths(doc, "/new/path.mp4")
        assert count == 2
        assert doc["a"][0]["source_video"] == "/new/path.mp4"
        assert doc["b"]["source_video"] == "/new/path.mp4"
        assert doc["a"][0]["other"] == 1
        assert doc["b"]["sha"] == "z"

    def test_no_paths_returns_zero(self):
        assert vr.rewrite_source_video_paths({"x": 1}, "/p") == 0


class TestPositivePathDriver:
    def _run(self, sandbox, script, api=None, worker=None):
        http = _ScriptedHttp(script)
        monkey_http = pytest.MonkeyPatch()
        monkey_http.setattr(vr, "_http_request", http)
        try:
            outcome = vr.run_positive_path(
                sandbox, api=api or _FakeAPI(), worker=worker or _FakeWorker(),
            )
        finally:
            monkey_http.undo()
        return outcome, http

    def test_full_pass(self, sandbox):
        _prep_sandbox_files(sandbox)
        outcome, http = self._run(sandbox, _positive_script())
        r = outcome.result
        assert r.outcome == vr.CheckStatus.PASS, r.error_output
        assert r.required is True and r.layer == "api-worker"
        assert r.blocking_reason is None
        assert outcome.artifacts is not None

        # the state sequence is exactly proposed -> verified -> approved
        assert r.detail["state_sequence"] == [
            "proposed", "verified", "approved"
        ]
        assert r.detail["repair_interval"] == {
            "start_sec": 12.0, "end_sec": 14.0,
            "source": "plan.repairs[0] (never review "
                      "text_start/text_end)",
        }
        # only render + approval jobs — no analysis, no agent (Req 2.5)
        assert r.detail["no_analysis_or_agent_jobs"] is True
        kinds = {j["kind"] for j in r.detail["jobs"]}
        assert kinds == {"render", "approval"}
        assert all(j["status"] == "completed" for j in r.detail["jobs"])

        # artifacts carry the plan's own interval and sandbox paths
        a = outcome.artifacts
        assert (a.repair_start_sec, a.repair_end_sec) == (12.0, 14.0)
        assert a.plan_folder == sandbox.storage_dir / "plans" / "plan-1"
        assert a.source_path == (
            sandbox.storage_dir / "videos" / "vid-1" / "source.mp4"
        )

        # the uploaded review body kept every recorded hash, and only the
        # source_video path fields were rewritten to the sandbox upload
        upload_call = next(
            c for c in http.calls if c[1].endswith("/api/videos")
        )
        assert upload_call[2] is not None
        import_call = next(
            c for c in http.calls if c[1].endswith("/review")
        )
        sent = json.loads(import_call[2])
        assert sent["report"]["source_sha256"] == RECORDED_SOURCE_SHA256
        for section in ("caption_evidence", "speech_evidence",
                        "layout_evidence"):
            assert sent["report"][section]["source_video"] == str(
                sandbox.storage_dir / "videos" / "vid-1" / "source.mp4"
            )

        # approval used the automated-reviewer convention
        approve_call = next(
            c for c in http.calls if c[1].endswith("/approve")
        )
        assert json.loads(approve_call[2]) == {
            "reviewer": "AUTOMATED BROWSER TEST ONLY",
            "confirmation": "APPROVE",
            "reviewed_preview": True,
        }
        # caller-owned services are never stopped by the driver
        assert not http.script  # entire script consumed

    def test_reviewer_constant(self):
        assert vr.POSITIVE_REVIEWER == "AUTOMATED BROWSER TEST ONLY"
        assert vr.POSITIVE_PLAN_START_SEC == 12.0
        assert vr.POSITIVE_PLAN_END_SEC == 14.0
        assert sorted(vr.POSITIVE_ALLOWED_JOB_KINDS) == ["approval",
                                                         "render"]

    def test_render_job_failure_fails_check(self, sandbox):
        _prep_sandbox_files(sandbox)
        outcome, _ = self._run(
            sandbox, _positive_script(render_status="failed")
        )
        r = outcome.result
        assert r.outcome == vr.CheckStatus.FAIL
        assert r.blocking_reason is None or "render job" in str(
            r.blocking_reason
        )
        assert "job-r" in r.error_output
        assert "verify_preview" in r.error_output
        assert r.detail["render_job"]["status"] == "failed"
        assert outcome.artifacts is None

    def test_approval_job_failure_fails_check(self, sandbox):
        _prep_sandbox_files(sandbox)
        outcome, _ = self._run(
            sandbox, _positive_script(approve_status="failed")
        )
        r = outcome.result
        assert r.outcome == vr.CheckStatus.FAIL
        assert r.detail["approval_job"]["status"] == "failed"

    def test_upload_rejection_fails_check(self, sandbox):
        _prep_sandbox_files(sandbox)
        outcome, _ = self._run(
            sandbox,
            [("POST", "/api/videos", 422,
              b"Video could not be validated.")],
        )
        r = outcome.result
        assert r.outcome == vr.CheckStatus.FAIL
        assert "upload rejected" in r.error_output
        assert "422" in r.error_output

    def test_import_rejection_is_stale_evidence(self, sandbox):
        _prep_sandbox_files(sandbox)
        outcome, _ = self._run(
            sandbox,
            _positive_script(import_status=422,
                             import_body=b"Review refers to a different "
                                         b"source video."),
        )
        r = outcome.result
        assert r.outcome == vr.CheckStatus.FAIL
        assert r.blocking_reason == vr.STALE_EVIDENCE_REASON

    def test_wrong_plan_interval_fails(self, sandbox):
        _prep_sandbox_files(sandbox)
        script = _positive_script()
        # mutate the plan payload interval: 11-13 instead of 12-14
        bad = [list(e) for e in script]
        for entry in bad:
            if entry[1].endswith("/plans") and entry[2] == 201:
                entry[3]["data"]["repairs"][0]["start_sec"] = 11.0
        outcome, _ = self._run(sandbox, [tuple(e) for e in bad])
        assert outcome.result.outcome == vr.CheckStatus.FAIL
        assert "repair interval" in outcome.result.error_output

    def test_extra_analysis_job_fails_check(self, sandbox):
        # an analysis job in the video's history means live ASR ran
        _prep_sandbox_files(sandbox)
        script = [list(e) for e in _positive_script()]
        # the final detail call (last entry) gains an analysis job
        last = script[-1]
        last[3]["jobs"].append({"id": "job-x", "kind": "analysis",
                                "status": "completed", "error": None})
        outcome, _ = self._run(sandbox, [tuple(e) for e in script])
        r = outcome.result
        assert r.outcome == vr.CheckStatus.FAIL
        assert "no analysis" in r.error_output

    def test_launch_failure_is_failed_check(self, sandbox, monkeypatch):
        def boom(*a, **k):
            raise RuntimeError("uvicorn gone")
        monkeypatch.setattr(vr, "launch_api", boom)
        outcome = vr.run_positive_path(sandbox)  # api=None -> launch
        r = outcome.result
        assert r.outcome == vr.CheckStatus.FAIL
        assert r.blocking_reason == "sandbox API/worker failed to start"
        assert "uvicorn gone" in r.error_output

    def test_fresh_worker_stopped_on_success(self, sandbox, monkeypatch):
        # api provided, worker None: the driver must launch and stop
        # its own worker. Use a fake launch_worker.
        _prep_sandbox_files(sandbox)
        fake_worker = _FakeWorker()

        def fake_launch_worker(sb, **k):
            return fake_worker

        monkeypatch.setattr(vr, "launch_worker", fake_launch_worker)
        http = _ScriptedHttp(_positive_script())
        monkeypatch.setattr(vr, "_http_request", http)
        outcome = vr.run_positive_path(sandbox, api=_FakeAPI())
        assert outcome.result.outcome == vr.CheckStatus.PASS
        assert fake_worker.stopped is True


class TestPositivePathArtifacts:
    def _artifacts(self, sandbox, plan_id="plan-1"):
        _prep_sandbox_files(sandbox, plan_id=plan_id)
        plan_folder = sandbox.storage_dir / "plans" / plan_id
        (plan_folder / "review.json").write_text("{}")
        (plan_folder / "preview.mp4").write_bytes(MP4_HEAD)
        (plan_folder / "verification.json").write_text(
            json.dumps({"passed": True})
        )
        return vr.PositivePathArtifacts(
            video_id="vid-1", plan_id=plan_id,
            source_path=sandbox.storage_dir / "videos" / "vid-1" / "source.mp4",
            plan_folder=plan_folder,
            plan_json=plan_folder / "plan.json",
            review_json=plan_folder / "review.json",
            preview=plan_folder / "preview.mp4",
            verification=plan_folder / "verification.json",
            bundle=plan_folder / "approved_bundle.zip",
            approval=plan_folder / "preview.approval.json",
            repair_start_sec=12.0, repair_end_sec=14.0,
        )

    def test_scratch_copy_is_byte_exact_and_originals_untouched(
            self, sandbox, tmp_path):
        a = self._artifacts(sandbox)
        before = {
            p.name: _sha256(p) for p in a.plan_folder.iterdir()
        }
        scratch = a.make_scratch_copy(tmp_path / "scratch")
        for name, digest in before.items():
            copied = scratch / name
            assert copied.is_file()
            assert _sha256(copied) == digest
        # the plan folder itself is untouched
        after = {p.name: _sha256(p) for p in a.plan_folder.iterdir()}
        assert before == after
        # the copied plan still binds to the sandbox source video
        plan = json.loads((scratch / "plan.json").read_text())
        assert plan["source_video"] == str(a.source_path)
        assert plan["source_sha256"] == RECORDED_SOURCE_SHA256

    def test_scratch_copy_requires_plan_json(self, sandbox, tmp_path):
        a = self._artifacts(sandbox, plan_id="plan-x")
        (a.plan_folder / "plan.json").unlink()
        with pytest.raises(FileNotFoundError):
            a.make_scratch_copy(tmp_path / "scratch")

    def test_scratch_copy_creates_missing_dir(self, sandbox, tmp_path):
        a = self._artifacts(sandbox)
        scratch = a.make_scratch_copy(tmp_path / "deep" / "nested")
        assert (scratch / "plan.json").is_file()


class TestPhysicalTempDir:
    """macOS: /tmp is a symlink; tesseract's leptonica cannot read image
    files through it, so children must get a physically resolved TMPDIR."""

    def test_tmpdir_symlink_resolved(self, monkeypatch):
        monkeypatch.setenv("TMPDIR", "/tmp")
        resolved = vr._physical_temp_dir()
        if sys.platform == "darwin":
            assert not resolved.startswith("/tmp/")
            assert resolved.startswith("/private")
        assert Path(resolved).is_absolute()

    def test_children_get_physical_temp(self, sandbox, monkeypatch):
        monkeypatch.setenv("TMPDIR", "/tmp")
        env = vr.sandbox_env(sandbox)
        for name in ("TMPDIR", "TEMP", "TMP"):
            assert env[name] == vr._physical_temp_dir()
        assert Path(env["TMPDIR"]).exists()

    def test_normal_tmpdir_unchanged(self, sandbox, monkeypatch):
        real = tempfile.gettempdir()  # a real, existing temp dir
        monkeypatch.setenv("TMPDIR", real)
        env = vr.sandbox_env(sandbox)
        assert Path(env["TMPDIR"]) == Path(real).resolve()

    def test_sandbox_root_not_behind_tmp_symlink(self):
        if sys.platform != "darwin":
            return
        with vr.build_sandbox() as state:
            assert not state.root.as_posix().startswith("/tmp/")
