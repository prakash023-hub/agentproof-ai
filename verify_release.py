"""Release verification harness for AgentProof AI (Steps 5-7).

Pure orchestration: this module never imports `agentproof` and never reads
`.env`. All application code runs in child processes whose environment the
harness fully controls through `sandbox_env`.

Completes the Kiro-authored scaffold with required API/worker, rejection,
suite and reporting checks. No model calls are made by this harness.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Optional

REPO_ROOT = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Exit-code mapping (Requirement 1.3)
# ---------------------------------------------------------------------------

EXIT_OK = 0            # all required checks passed; optional passed/skipped
EXIT_CHECK_FAILURE = 1  # a required check failed or could not run
EXIT_HARNESS_ERROR = 2  # harness-level error before registry execution

EXIT_CODE_RULE = "0 pass / 1 required-check failure / 2 harness error"

SCOPE_NOTE = "Reviewer support; no regulatory certification"

# ---------------------------------------------------------------------------
# Data models (design "Data Models")
# ---------------------------------------------------------------------------

class CheckStatus:
    """Outcome labels. Required checks are never 'skipped' (Req 1.3/9.3)."""

    PASS = "pass"
    FAIL = "fail"
    SKIPPED = "skipped"


@dataclass
class CheckResult:
    id: str                      # e.g. "positive-path"
    title: str
    layer: str                   # "api-worker" | "cli" | "suite"
    required: bool               # designation decided before execution
    outcome: str                 # "pass" | "fail" | "skipped"
    interface: str              # command or API surface exercised
    duration_s: float
    error_output: Optional[str]  # scrubbed, truncated to 4000 chars
    blocking_reason: Optional[str]  # for failed-required or skipped-optional
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "layer": self.layer,
            "required": self.required,
            "outcome": self.outcome,
            "interface": self.interface,
            "duration_s": self.duration_s,
            "error_output": self.error_output,
            "blocking_reason": self.blocking_reason,
            "detail": self.detail,
        }


@dataclass
class EnvironmentVersions:
    python: str
    ffmpeg: str
    ffprobe: str
    tesseract: str
    sqlite: str
    node: Optional[str] = None  # captured when the browser check runs

    def to_dict(self) -> dict:
        return {
            "python": self.python,
            "ffmpeg": self.ffmpeg,
            "ffprobe": self.ffprobe,
            "tesseract": self.tesseract,
            "sqlite": self.sqlite,
            "node": self.node,
        }


# ---------------------------------------------------------------------------
# Check registry (design "Components and Interfaces" section 2)
# ---------------------------------------------------------------------------

@dataclass
class CheckSpec:
    """Static check designation, built before any execution (Req 1.6)."""

    id: str
    title: str
    layer: str           # "api-worker" | "cli" | "suite"
    required: bool
    interface: str        # command or API surface the check exercises
    fn: Optional[Callable[..., CheckResult]] = None  # wired in later tasks

    def make_unimplemented_result(self) -> CheckResult:
        """Required checks that cannot run are failures, never skipped."""
        return CheckResult(
            id=self.id,
            title=self.title,
            layer=self.layer,
            required=self.required,
            outcome=CheckStatus.FAIL if self.required else CheckStatus.SKIPPED,
            interface=self.interface,
            duration_s=0.0,
            error_output=None,
            blocking_reason=(
                "check driver not yet implemented"
                if self.required
                else "check driver not yet implemented (optional)"
            ),
            detail={},
        )


def build_registry() -> list[CheckSpec]:
    """Ordered static registry. `optional` is only the browser e2e check."""
    return [
        CheckSpec(
            id="evidence-freshness",
            title="Copied demo video hash equals the recorded evidence hash in fixtures/review.json",
            layer="cli",
            required=True,
            interface="file_sha256 of copied fixture vs recorded 5b97c578… hash",
        ),
        CheckSpec(
            id="positive-path",
            title="Valid repair: propose → render → verify → approve → export",
            layer="api-worker",
            required=True,
            interface="public HTTP API + real worker process",
        ),
        CheckSpec(
            id="negative-integrity-hash",
            title="Review import with mismatched source_sha256 rejected (422, review not recorded)",
            layer="api-worker",
            required=True,
            interface="API import_review → save_review",
        ),
        CheckSpec(
            id="negative-integrity-stored",
            title="Altered stored review blocked at next dependent operation",
            layer="api-worker",
            required=True,
            interface="API (after harness-only sandbox-DB tampering)",
        ),
        CheckSpec(
            id="negative-integrity-source",
            title="Replaced source video blocks processing (409 on media access; no plan proceeds)",
            layer="api-worker",
            required=True,
            interface="API verify_source",
        ),
        CheckSpec(
            id="negative-approval-guard",
            title="Approval of a proposed (unverified) plan returns 409",
            layer="api-worker",
            required=True,
            interface="API approval guard",
        ),
        CheckSpec(
            id="negative-worker-source-failure",
            title="Render job on a replaced source fails in job/plan state",
            layer="api-worker",
            required=True,
            interface="API + real worker (queue-then-replace ordering)",
        ),
        CheckSpec(
            id="cli-negative-preview-decode",
            title="Invalid preview file rejected by decode path",
            layer="cli",
            required=True,
            interface="verify_preview.py directly",
        ),
        CheckSpec(
            id="cli-negative-preview-content",
            title="Known caption/protected-region defect rejected",
            layer="cli",
            required=True,
            interface="verify_preview.py directly",
        ),
        CheckSpec(
            id="suite-application",
            title="Application pytest suite under tests/",
            layer="suite",
            required=True,
            interface="python -m pytest tests/ -q (subprocess, isolated env)",
        ),
        CheckSpec(
            id="suite-corrections",
            title="Correction regression suite",
            layer="suite",
            required=True,
            interface="python -m pytest test_review_corrections.py -q (subprocess, isolated env)",
        ),
        CheckSpec(
            id="suite-golden",
            title="Golden harness",
            layer="suite",
            required=True,
            interface="python analysis/run_golden.py (subprocess, isolated env)",
        ),
        CheckSpec(
            id="optional-browser-e2e",
            title="Browser e2e full flow (frontend/e2e.mjs)",
            layer="api-worker",
            required=False,  # the only optional check
            interface="Playwright vs sandbox API",
        ),
    ]


# ---------------------------------------------------------------------------
# Sandbox construction (design "Components and Interfaces" section 3)
# ---------------------------------------------------------------------------

# Controlled demo assets copied into the sandbox. Missing files are skipped
# (never an error) so the harness stays runnable on checkouts that carry a
# subset of the demo materials; the evidence-freshness gate (task 3) is the
# authority on whether the required asset is present and byte-exact.
DEMO_ASSETS: tuple[tuple[str, str], ...] = (
    ("fixtures", "late_text_test.mp4"),
    ("fixtures", "review.json"),
    ("fixtures", "legacy_approval_fixture.json"),
    ("analysis", "golden_manifest.json"),
    (".", "aligned_text_test.mp4"),
    (".", "brief_damage_test.mp4"),
)

# Allowlist of env var names the sandbox_env constructor (task 2.2) copies
# from the invoking shell. Declared here so the sandbox state can carry it.
ENV_ALLOWLIST: tuple[str, ...] = (
    "PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "LC_NUMERIC",
    "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PYTHONPATH", "VIRTUAL_ENV",
)


@dataclass
class SandboxState:
    """Everything the drivers need to reach the isolated application.

    The harness never imports `agentproof`; child processes receive these
    values through their environment (built by `sandbox_env`, task 2.2).
    """

    root: Path                # temp sandbox tree (prefix ap-verify-)
    storage_dir: Path          # sandbox STORAGE_DIR
    db_path: Path             # sandbox.db (SQLite)
    database_url: str          # sqlite:///{db_path}
    token: str                # secrets.token_urlsafe(32); never from env
    api_port: int              # free port chosen by bind-then-release probe
    assets: dict[str, Path]   # asset name -> copied path inside sandbox
    keep: bool                 # --keep retention requested

    def to_dict(self) -> dict:
        return {
            "root": str(self.root),
            "storage_dir": str(self.storage_dir),
            "db_path": str(self.db_path),
            "database_url": self.database_url,
            "token": self.token,
            "api_port": self.api_port,
            "assets": {k: str(v) for k, v in self.assets.items()},
            "keep": self.keep,
        }


def find_free_port() -> int:
    """Bind-then-release probe on 127.0.0.1 so the API never collides with
    a production service (the harness never binds 8000 preferentially)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _copy_demo_assets(sandbox_root: Path, repo_root: Path) -> dict[str, Path]:
    """Copy controlled demo assets into the sandbox; never touch originals.

    Missing sources are skipped (the freshness gate decides whether the
    required asset's absence is fatal), and copies are byte-exact.
    """
    assets_dir = sandbox_root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    copied: dict[str, Path] = {}
    for sub, name in DEMO_ASSETS:
        src = repo_root / sub / name
        if not src.is_file():
            continue
        dst = assets_dir / name
        shutil.copy2(src, dst)
        copied[name] = dst
    return copied


@contextmanager
def build_sandbox(
    keep: bool = False,
    repo_root: Optional[Path] = None,
) -> Iterator[SandboxState]:
    """Create the isolated sandbox; clean it up on exit unless `keep`.

    Layout under tempfile.mkdtemp(prefix="ap-verify-"):
      {root}/storage/    — sandbox STORAGE_DIR
      {root}/sandbox.db  — sandbox SQLite DB (DATABASE_URL target)
      {root}/assets/     — copied demo assets

    The APP_TOKEN is freshly generated (secrets.token_urlsafe(32)) and never
    read from the environment (Requirement 7.2). No docker compose, no
    named volumes, no production services are touched (Req 6.4/6.5).
    """
    root = repo_root if repo_root is not None else REPO_ROOT
    tmp = Path(tempfile.mkdtemp(
        prefix="ap-verify-", dir=_physical_temp_dir()
    ))

    try:
        storage_dir = tmp / "storage"
        storage_dir.mkdir(parents=True, exist_ok=True)
        db_path = tmp / "sandbox.db"
        # Create the (empty) SQLite file so DATABASE_URL points at an
        # existing database; the application's Database.initialize() creates
        # the schema in child processes.
        sqlite3.connect(db_path).close()
        database_url = f"sqlite:///{db_path}"
        token = secrets.token_urlsafe(32)
        assets = _copy_demo_assets(tmp, root)

        state = SandboxState(
            root=tmp,
            storage_dir=storage_dir,
            db_path=db_path,
            database_url=database_url,
            token=token,
            api_port=find_free_port(),
            assets=assets,
            keep=keep,
        )
        yield state
    finally:
        if keep:
            # Retained for debugging: print and record the path (Req 6.3).
            print(f"sandbox retained for debugging at: {tmp}", file=sys.stderr)
        else:
            try:
                shutil.rmtree(tmp, ignore_errors=False)
            except OSError as exc:  # cleanup failure must not mask the run
                print(f"warning: sandbox cleanup failed for {tmp}: {exc}",
                      file=sys.stderr)


# ---------------------------------------------------------------------------
# Clean environment construction (design "Components and Interfaces" §4)
# ---------------------------------------------------------------------------

# Names that are never inherited even if somehow allowlisted — they are
# always replaced by isolated values or omitted entirely.
_ENV_EXCLUDED_EXACT = frozenset({
    "DATABASE_URL", "STORAGE_DIR", "GEMINI_API_KEY", "GEMINI_MODEL",
    "POSTGRES_PASSWORD", "APP_TOKEN",
})

# Secret-shaped names are excluded from inheritance by pattern, not just by
# the exact list above, so future *KEY*/*TOKEN*/*PASSWORD*/*SECRET*/*CRED*
# variables can never leak into a child (Req 7.4).
_ENV_SECRET_RE = re.compile(r"(?i)(token|key|password|secret|credential)")

# The single fixed env var we add so child processes never litter the
# sandbox with __pycache__ trees.
_PYTHONDONTWRITEBYTECODE = "1"

# Temp-dir env names. On macOS `/tmp` is a symlink to `/private/tmp` and
# the homebrew leptonica (used by tesseract) fails to open image files
# whose path traverses the symlink, so the OCR tools used by the
# application (extract_caption_layout.py, verify_preview.py) break when
# children resolve their temp dirs through /tmp. Every child therefore
# receives the PHYSICALLY RESOLVED temp dir; nothing secret-shaped is
# involved (these are directory locators, not credentials).
_TEMP_ENV_NAMES = ("TMPDIR", "TEMP", "TMP")


def _physical_temp_dir() -> str:
    """The invoking temp dir resolved to its physical (non-symlink) path."""
    candidate = None
    for name in _TEMP_ENV_NAMES:
        value = os.environ.get(name)
        if value:
            candidate = value
            break
    if not candidate:
        candidate = tempfile.gettempdir()
    return str(Path(candidate).resolve())


def _is_forbidden_env_name(name: str) -> bool:
    """True when an inherited env name must NOT be copied into a child.

    Forbidden: the exact overridden names plus anything secret-shaped.
    """
    if name in _ENV_EXCLUDED_EXACT:
        return True
    return bool(_ENV_SECRET_RE.search(name))


def _inherited_env() -> dict[str, str]:
    """Allowlist-copy of the invoking environment (Req 7.1/7.4).

    Only ENV_ALLOWLIST names (plus any LC_* locale vars) survive, and only
    if they are not secret-shaped. This is an allowlist with a secret
    backstop — a blacklist alone could never guarantee that nothing
    unspecified reaches the children.
    """
    env: dict[str, str] = {}
    for name in ENV_ALLOWLIST:
        value = os.environ.get(name)
        if value is None or _is_forbidden_env_name(name):
            continue
        env[name] = value
    for name in os.environ:
        if name.startswith("LC_") and not _is_forbidden_env_name(name):
            value = os.environ.get(name)
            if value is not None:
                env[name] = value
    return env


def build_isolated_env(
    database_url: str,
    storage_dir: Path,
    token: str,
    extra: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    """The single environment constructor for EVERY subprocess.

    Used by the API/worker launchers (via `sandbox_env`), by the CLI tool
    invocations, and by the suite checks — the latter pass their own
    per-suite temp DATABASE_URL/STORAGE_DIR and a freshly generated token,
    so suite writes never collide with the sandbox services and nothing in
    the entire run inherits production values (Req 6.1/7.4).

    `extra` is for harness-generated values only (e.g. APP_URL for the
    browser e2e, or a per-suite APP_TOKEN); it is applied after the
    secret filter because its contents are constructed by this harness,
    not inherited from the invoking shell.
    """
    env = _inherited_env()
    env["DATABASE_URL"] = database_url
    env["STORAGE_DIR"] = str(storage_dir)
    env["APP_TOKEN"] = token
    env["PYTHONDONTWRITEBYTECODE"] = _PYTHONDONTWRITEBYTECODE
    physical_tmp = _physical_temp_dir()
    for name in _TEMP_ENV_NAMES:
        env[name] = physical_tmp
    if extra:
        for name, value in extra.items():
            env[name] = value
    return env


def sandbox_env(
    sandbox: SandboxState,
    extra: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    """Environment for the sandbox API/worker/tool subprocesses.

    Fresh dict per call (never a mutation of os.environ or of a cached
    dict), containing only the allowlisted inherited vars plus the sandbox
    DATABASE_URL / STORAGE_DIR / APP_TOKEN. The harness process itself
    never imports `agentproof`; children resolve `Settings.load()` against
    exactly these values at call time.
    """
    return build_isolated_env(
        database_url=sandbox.database_url,
        storage_dir=sandbox.storage_dir,
        token=sandbox.token,
        extra=extra,
    )


# ---------------------------------------------------------------------------
# Subprocess launchers: sandbox API, real worker, CLI tools (Task 2.3)
# ---------------------------------------------------------------------------

# Output captured from children is truncated to this many characters before it
# is ever attached to a CheckResult (full output stays in the sandbox logs).
OUTPUT_TAIL = 4000

# Readiness / termination bounds (design "Error Handling").
API_READY_TIMEOUT_S = 30.0
PROC_STOP_TIMEOUT_S = 5.0
TOOL_TIMEOUT_S = 900.0

# Job states the product defines as terminal (agentproof/worker.py).
JOB_TERMINAL_STATES = ("completed", "failed")


def _http_request(
    method: str,
    url: str,
    token: Optional[str] = None,
    data: Optional[bytes] = None,
    timeout: float = 10.0,
    headers: Optional[dict[str, str]] = None,
) -> tuple[int, bytes]:
    """Minimal HTTP call against the sandbox API only (never any other host).

    Returns (status_code, body_bytes); HTTP error statuses are returned, not
    raised, so callers can assert on them. Network-level failures propagate
    as OSError/URLError.
    """
    req = urllib.request.Request(url, method=method, data=data)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for name, value in (headers or {}).items():
        req.add_header(name, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def _stop_process(proc: subprocess.Popen, timeout: float = PROC_STOP_TIMEOUT_S) -> None:
    """SIGTERM, then SIGKILL fallback; never lets a child outlive the run."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
        return
    except subprocess.TimeoutExpired:
        pass
    proc.kill()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f"warning: child {proc.pid} did not exit after SIGKILL",
              file=sys.stderr)


class APIHandle:
    """Handle to the sandbox uvicorn subprocess."""

    def __init__(self, process: subprocess.Popen, base_url: str, port: int,
                 log_path: Path, log_file):
        self.process = process
        self.base_url = base_url
        self.port = port
        self.log_path = log_path
        self._log_file = log_file

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def tail_output(self, limit: int = OUTPUT_TAIL) -> str:
        """Last `limit` characters of the captured child output (scrubbing
        happens later, in the report writer; the console never sees this)."""
        try:
            data = self.log_path.read_bytes()
        except OSError:
            return ""
        return data[-limit:].decode("utf-8", errors="replace")

    def stop(self) -> None:
        _stop_process(self.process)
        if self._log_file is not None and not self._log_file.closed:
            self._log_file.flush()
            self._log_file.close()


def launch_api(
    sandbox: "SandboxState",
    env: Optional[dict[str, str]] = None,
    python: str = sys.executable,
    argv: Optional[list[str]] = None,
    ready_timeout: float = API_READY_TIMEOUT_S,
) -> APIHandle:
    """Start the sandbox API as `python -m uvicorn
    agentproof.api:create_app --factory --host 127.0.0.1 --port {port}`.

    `argv` overrides the uvicorn module arguments — used only by the harness's
    own tests; production calls never pass it. Output goes to a sandbox log
    file, never the console. Waits for GET /api/health to answer 200 (bounded
    by `ready_timeout`); on failure the child is killed and an error raised
    (the caller maps it to exit 2 or a failed check, never a silent pass).
    """
    if env is None:
        env = sandbox_env(sandbox)

    port = find_free_port()
    sandbox.api_port = port
    logs_dir = sandbox.root / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"api-{port}.log"
    log_file = open(log_path, "ab")

    if argv is None:
        argv = ["-m", "uvicorn", "agentproof.api:create_app", "--factory",
                "--host", "127.0.0.1", "--port", str(port)]
    else:
        argv = [str(a) for a in argv]
    cmd = [python] + argv

    proc = subprocess.Popen(
        cmd, cwd=str(REPO_ROOT), env=env,
        stdout=log_file, stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"

    deadline = time.time() + ready_timeout
    last_error: Optional[Exception] = None
    while time.time() < deadline:
        if proc.poll() is not None:
            log_file.close()
            raise RuntimeError(
                f"API subprocess exited early (code {proc.returncode}); "
                f"see {log_path}"
            )
        try:
            status, _body = _http_request("GET", f"{base_url}/api/health")
            if status == 200:
                return APIHandle(proc, base_url, port, log_path, log_file)
            last_error = None
        except OSError as exc:
            last_error = exc
        time.sleep(0.2)

    _stop_process(proc)
    log_file.close()
    raise TimeoutError(
        f"API did not become ready on {base_url} within {ready_timeout}s "
        f"({last_error or 'no response'}); see {log_path}"
    )


class WorkerHandle:
    """Start/stop control for the real worker subprocess.

    Deliberately NOT a one-shot context: the queue-then-replace check must be
    able to queue a job first, replace the source, and only then start the
    worker (design section 6). Each `start()` spawns a fresh
    `python -m agentproof.worker` under the isolated env, appending to its
    own numbered log file inside the sandbox; `stop()` uses SIGTERM with a
    SIGKILL fallback. `argv` overrides the worker module arguments for
    harness tests only.
    """

    def __init__(self, sandbox: "SandboxState",
                 env: Optional[dict[str, str]] = None,
                 python: str = sys.executable,
                 argv: Optional[list[str]] = None):
        self._sandbox = sandbox
        self._env = env if env is not None else sandbox_env(sandbox)
        self._python = python
        self._argv = argv if argv is not None else ["-m", "agentproof.worker"]
        self._proc: Optional[subprocess.Popen] = None
        self.log_path: Optional[Path] = None
        self._log_file = None
        self.starts = 0

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> "WorkerHandle":
        if self.running:
            return self
        self.starts += 1
        logs_dir = self._sandbox.root / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = logs_dir / f"worker-{self.starts}.log"
        self._log_file = open(self.log_path, "ab")
        self._proc = subprocess.Popen(
            [self._python] + [str(a) for a in self._argv],
            cwd=str(REPO_ROOT), env=self._env,
            stdout=self._log_file, stderr=subprocess.STDOUT,
        )
        return self

    def stop(self) -> None:
        if self._proc is not None:
            _stop_process(self._proc)
        if self._log_file is not None and not self._log_file.closed:
            self._log_file.flush()
            self._log_file.close()
        self._proc = None

    def tail_output(self, limit: int = OUTPUT_TAIL) -> str:
        if self.log_path is None:
            return ""
        try:
            data = self.log_path.read_bytes()
        except OSError:
            return ""
        return data[-limit:].decode("utf-8", errors="replace")


def launch_worker(
    sandbox: "SandboxState",
    env: Optional[dict[str, str]] = None,
    start: bool = True,
    python: str = sys.executable,
    argv: Optional[list[str]] = None,
) -> WorkerHandle:
    """Build a WorkerHandle; starts it unless `start=False`.

    `start=False` exists for the queue-then-replace ordering: create the
    handle while queuing jobs, start it only after the source swap.
    """
    handle = WorkerHandle(sandbox, env, python, argv)
    if start:
        handle.start()
    return handle


@dataclass
class ToolRun:
    """Result of one allowlisted-CLI-tool invocation."""

    returncode: Optional[int]  # None when the run timed out
    output: str                 # merged stdout+stderr, truncated to 4000
    timed_out: bool
    duration_s: float
    log_path: Optional[Path]    # full output retained in the sandbox


def run_tool(
    args: list,
    env: dict[str, str],
    cwd: Path,
    timeout: float = TOOL_TIMEOUT_S,
    log_dir: Optional[Path] = None,
    log_name: str = "tool.log",
) -> ToolRun:
    """Run an allowlisted CLI tool exactly the way the product runs it.

    Output is captured in memory and, when `log_dir` is given (the sandbox
    logs dir), also written there in full; it is never echoed to the console
    so no secret can leak through a child's output. `cwd` is the plan
    folder / repo root the tool expects.
    """
    cmd = [str(a) for a in args]
    started = time.time()
    timed_out = False
    output_bytes = b""
    returncode: Optional[int] = None
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        returncode = proc.returncode
        output_bytes = proc.stdout or b""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        output_bytes = (exc.stdout or b"") if isinstance(exc.stdout, bytes) else b""
    except OSError as exc:
        output_bytes = str(exc).encode()

    log_path: Optional[Path] = None
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = Path(log_dir) / log_name
        with open(log_path, "ab") as fh:
            fh.write(output_bytes)

    return ToolRun(
        returncode=returncode,
        output=output_bytes[-OUTPUT_TAIL:].decode("utf-8", errors="replace"),
        timed_out=timed_out,
        duration_s=time.time() - started,
        log_path=log_path,
    )


def wait_for_job(
    base_url: str,
    token: str,
    job_id: str,
    timeout: float = 300.0,
    poll: float = 0.5,
) -> dict:
    """Poll GET /api/jobs/{job_id} until a terminal state (design §5 step 5).

    Uses the public API, not the DB, so checks stay on public interfaces.
    Raises TimeoutError when no terminal state is reached within `timeout`.
    """
    url = f"{base_url}/api/jobs/{job_id}"
    deadline = time.time() + timeout
    last: Optional[dict] = None
    while time.time() < deadline:
        status, body = _http_request("GET", url, token=token)
        if status == 200:
            try:
                job = json.loads(body)
            except ValueError:
                job = {"raw": body[:200].decode("utf-8", "replace")}
            last = job
            if job.get("status") in JOB_TERMINAL_STATES:
                return job
        time.sleep(poll)
    raise TimeoutError(
        f"job {job_id} did not reach a terminal state within {timeout}s "
        f"(last observed: {last!r})"
    )


# ---------------------------------------------------------------------------
# Evidence-freshness gate (Task 3.1; design §5 step 1, Decision 4)
# ---------------------------------------------------------------------------

# The blocking reason required by the design. The harness NEVER rewrites a
# recorded hash to make a mismatch disappear; a mismatch is a defect.
STALE_EVIDENCE_REASON = (
    "stale evidence: recorded source hash does not match the demo asset bytes"
)

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")

# The demo source video every recorded source hash is bound to.
FRESHNESS_VIDEO_ASSET = "late_text_test.mp4"


def file_sha256(path) -> str:
    """SHA-256 hex digest of a file's bytes.

    Implemented in the harness itself so it never imports `agentproof`
    (the harness never imports application modules).
    """
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iter_nodes(obj, path="$"):
    """Yield (json_pointer, node) for every node of a parsed JSON doc."""
    yield path, obj
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _iter_nodes(value, f"{path}.{key}")
    elif isinstance(obj, list):
        for idx, value in enumerate(obj):
            yield from _iter_nodes(value, f"{path}[{idx}]")


def collect_review_hash_bindings(review: dict) -> dict:
    """Classify every recorded hash in a parsed review document.

    Returns {"video_bound": [(where, value), ...],
             "unverifiable": [(where, value, reason), ...]}.

    Only `source_sha256` fields are bound to a file the sandbox actually
    holds (the copied demo video). Every other recorded hash
    (frame_sha256, tsv_sha256, …) belongs to a derived artifact — an
    extracted frame, an OCR TSV, an audio stream — that is not shipped in
    the sandbox; those are documented as unverifiable rather than being
    invented or guessed at (the user's safeguard: validate hashes only
    where recorded hashes and their files genuinely exist).
    """
    video_bound: list = []
    unverifiable: list = []
    for path, node in _iter_nodes(review):
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            if not isinstance(value, str) or "sha256" not in key.lower():
                continue
            where = f"{path}.{key}"
            if key == "source_sha256":
                video_bound.append((where, value))
            else:
                unverifiable.append((
                    where, value,
                    "hash of a derived artifact not present in the sandbox",
                ))
    return {"video_bound": video_bound, "unverifiable": unverifiable}


def collect_legacy_hash_bindings(legacy: Optional[dict]) -> dict:
    """Classify recorded hashes in the legacy approval fixture.

    `files.<role>.sha256` entries whose recorded `path` is the demo clip
    are video-bound; everything else (plan/preview files, verification
    report, audio streams) references artifacts not present in the
    sandbox and is documented as unverifiable.
    """
    if not isinstance(legacy, dict):
        return {"video_bound": [], "unverifiable": []}
    video_bound: list = []
    unverifiable: list = []
    files = legacy.get("files")
    if isinstance(files, dict):
        for role, entry in files.items():
            if not isinstance(entry, dict):
                continue
            recorded_path = str(entry.get("path", ""))
            value = entry.get("sha256")
            where = f"$.files.{role}.sha256"
            if value is None:
                continue
            if recorded_path == FRESHNESS_VIDEO_ASSET or role == "source":
                video_bound.append((where, value))
            else:
                unverifiable.append((
                    where, value,
                    f"recorded path {recorded_path!r} is not a sandbox asset",
                ))
    for key, value in legacy.items():
        if (isinstance(value, str) and key.lower().endswith("sha256")
                and key != "source_sha256"):
            unverifiable.append((
                f"$.{key}", value,
                "hash of a verification artifact not present in the sandbox",
            ))
    verification = legacy.get("verification")
    if isinstance(verification, dict):
        for key, value in verification.items():
            if isinstance(value, str) and "sha256" in key.lower():
                unverifiable.append((
                    f"$.verification.{key}", value,
                    "hash of an audio stream, not a sandbox file",
                ))
    return {"video_bound": video_bound, "unverifiable": unverifiable}


def golden_manifest_hash_fields(manifest) -> list:
    """Recorded hash fields genuinely present in the golden manifest.

    Scans for any key containing 'sha256' or 'hash' (case-insensitive)
    whose value is a string. The current analysis/golden_manifest.json
    records case definitions only — no hash fields — so this returns an
    empty list for it. The harness must NOT invent hash fields: when
    none are recorded, none are verified.
    """
    fields: list = []
    for path, node in _iter_nodes(manifest):
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            if (isinstance(value, str)
                    and re.search(r"(?i)(sha256|hash)", key)):
                fields.append((f"{path}.{key}", value))
    return fields


def run_evidence_freshness(
    sandbox: SandboxState,
    spec: Optional[CheckSpec] = None,
) -> CheckResult:
    """Required `evidence-freshness` check (layer cli, runs FIRST).

    Pure direct-file verification — no API, no worker, no subprocess.
    Reads the recorded `source_sha256` values from the copied sandbox
    review.json (plus any genuinely recorded hash in the other copied
    fixtures whose referenced file the sandbox actually holds), computes
    the SHA-256 of the copied demo video bytes, and fails closed on any
    mismatch with the stale-evidence reason. Recorded hashes are NEVER
    rewritten; the positive path is not attempted on mismatch (the
    orchestrator skips it when this check fails).

    The result's detail documents exactly which hashes were verified and
    which could not be (no hash invention for the golden manifest or for
    derived artifacts).
    """
    spec = spec or next(
        s for s in build_registry() if s.id == "evidence-freshness"
    )
    started = time.time()

    video_path = sandbox.assets.get(FRESHNESS_VIDEO_ASSET)
    review_path = sandbox.assets.get("review.json")
    legacy_path = sandbox.assets.get("legacy_approval_fixture.json")
    manifest_path = sandbox.assets.get("golden_manifest.json")

    def _finish(outcome, blocking, error=None, detail=None):
        return CheckResult(
            id=spec.id,
            title=spec.title,
            layer=spec.layer,
            required=spec.required,
            outcome=outcome,
            interface=spec.interface,
            duration_s=time.time() - started,
            error_output=error,
            blocking_reason=blocking,
            detail=detail or {},
        )

    # Required demo materials missing (not copied, or absent on disk):
    # fail (required checks are never skipped), never silently proceed.
    missing = [
        name for name, path in (
            (FRESHNESS_VIDEO_ASSET, video_path),
            ("review.json", review_path),
        ) if path is None or not path.is_file()
    ]
    if missing:
        return _finish(
            CheckStatus.FAIL,
            f"required demo asset missing from sandbox: {', '.join(missing)}",
            detail={"missing_assets": missing},
        )

    # Parse the copied fixtures (sandbox copies only; originals untouched).
    with open(review_path, "r", encoding="utf-8") as fh:
        review = json.load(fh)
    legacy = None
    if legacy_path is not None:
        with open(legacy_path, "r", encoding="utf-8") as fh:
            legacy = json.load(fh)
    manifest = None
    if manifest_path is not None:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            try:
                manifest = json.load(fh)
            except ValueError:
                manifest = None

    # The recorded 5b97c578… hash is authoritative: compare the ACTUAL
    # bytes of the copied demo video against every recorded source hash.
    computed = file_sha256(video_path)

    review_bindings = collect_review_hash_bindings(review)
    legacy_bindings = collect_legacy_hash_bindings(legacy)

    verified: list[str] = []
    mismatches: list[dict] = []
    for where, value in review_bindings["video_bound"]:
        if value == computed:
            verified.append(where)
        else:
            mismatches.append({
                "where": where,
                "recorded": value,
                "computed": computed,
                "well_formed": bool(_SHA256_HEX_RE.match(value or "")),
            })
    for where, value in legacy_bindings["video_bound"]:
        if value == computed:
            verified.append(where)
        else:
            mismatches.append({
                "where": where,
                "recorded": value,
                "computed": computed,
                "well_formed": bool(_SHA256_HEX_RE.match(value or "")),
            })

    unverifiable = [
        {"where": where, "value": value, "reason": reason}
        for where, value, reason in (
            review_bindings["unverifiable"] + legacy_bindings["unverifiable"]
        )
    ]

    manifest_fields = golden_manifest_hash_fields(manifest) if manifest else []
    # Only hashes actually recorded in the manifest are compared; none are
    # invented. Hash-bearing manifest entries would need their referenced
    # asset present in the sandbox to be verifiable.
    manifest_unverifiable = [
        {"where": where, "value": value,
         "reason": "manifest hash present but referenced asset not a "
                   "sandbox copy target"}
        for where, value in manifest_fields
    ]

    detail = {
        "video_asset": FRESHNESS_VIDEO_ASSET,
        "computed_video_sha256": computed,
        "verified_hashes": verified,
        "mismatches": mismatches,
        "recorded_source_hash_count": (
            len(review_bindings["video_bound"])
            + len(legacy_bindings["video_bound"])
        ),
        "not_verified": unverifiable + manifest_unverifiable,
        "golden_manifest": {
            "hash_fields_present": len(manifest_fields),
            "note": (
                "no recorded hash fields in analysis/golden_manifest.json; "
                "nothing to verify (hashes are never invented)"
                if not manifest_fields else
                f"{len(manifest_fields)} recorded hash field(s) inspected"
            ),
        },
        "no_hash_rewriting": True,
    }

    # No recorded source hash anywhere in the copied fixtures: the
    # evidence chain is unbound, which is stale evidence, not a pass.
    if not detail["recorded_source_hash_count"]:
        return _finish(
            CheckStatus.FAIL,
            STALE_EVIDENCE_REASON,
            error="no recorded source_sha256 found in the copied review.json",
            detail=detail,
        )

    if mismatches:
        error_lines = [
            f"recorded {m['where']} = {m['recorded']!r} "
            f"but demo asset bytes hash to {m['computed']!r}"
            for m in mismatches
        ]
        return _finish(
            CheckStatus.FAIL,
            STALE_EVIDENCE_REASON,
            error="\n".join(error_lines)[:OUTPUT_TAIL],
            detail=detail,
        )

    return _finish(CheckStatus.PASS, None, detail=detail)


# ---------------------------------------------------------------------------
# Positive path (Task 4.1; design "Exercising the real worker" steps 1-8)
# ---------------------------------------------------------------------------

# The existing automated-reviewer convention (Requirement 2.3).
POSITIVE_REVIEWER = "AUTOMATED BROWSER TEST ONLY"

# The repair interval that covers the recorded narration window
# 12.006-13.109 s of the demo evidence (design section 5 step 3). Every
# later step, including the CLI defect construction, derives its window
# from the plan's OWN repairs[0] bounds read back from the API — never
# from the review's original text_start/text_end (15.0-18.0 s).
POSITIVE_PLAN_START_SEC = 12.0
POSITIVE_PLAN_END_SEC = 14.0

# Job polling bounds (design "Error Handling"; tool timeout inside
# command() is 900 s, the harness poll is 300 s per job).
RENDER_JOB_TIMEOUT_S = 300.0
APPROVAL_JOB_TIMEOUT_S = 300.0

# The only job kinds the positive path may ever queue (Requirement 2.5:
# no analysis job — no Gemini, no live ASR).
POSITIVE_ALLOWED_JOB_KINDS = ("approval", "render")


class _StepFailure(Exception):
    """A failed assertion inside a check driver. The message is already
    user-facing; `detail` updates the check's detail dict. Never escapes
    the driver (mapped to a failed CheckResult)."""

    def __init__(self, message, detail=None):
        super().__init__(message)
        self.detail = detail or {}


def multipart_file_body(field, filename, data, content_type="video/mp4"):
    """Build a one-file multipart/form-data body for the upload endpoint.

    Returns (body_bytes, content_type_header). Implemented with stdlib
    only so the harness keeps zero non-stdlib dependencies beyond the
    application's own subprocesses.
    """
    boundary = "ap-verify-" + secrets.token_hex(16)
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; '
        f'filename="{Path(filename).name}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return head + data + tail, f"multipart/form-data; boundary={boundary}"


def rewrite_source_video_paths(node, video_path) -> int:
    """Point every `source_video` path field at the sandbox upload.

    The ONLY fields changed are path fields named `source_video`; every
    `source_sha256` (and all other recorded values) stay exactly as
    recorded — the freshness gate already proved the fixture bytes hash
    to the recorded value, so they match the uploaded bytes. Returns the
    number of rewritten path fields. The node is mutated in place (it is
    the harness's own parsed copy of the sandbox fixture).
    """
    count = 0

    def walk(obj):
        nonlocal count
        if isinstance(obj, dict):
            for key, value in list(obj.items()):
                if key == "source_video" and isinstance(value, str):
                    obj[key] = str(video_path)
                    count += 1
                else:
                    walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(node)
    return count


def _api_json(base_url, token, method, path, payload=None):
    """JSON convenience wrapper over _http_request.

    Returns (status, parsed_or_None, raw_body). HTTP error statuses are
    returned, not raised, so drivers assert on them.
    """
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    status, raw = _http_request(
        method, f"{base_url}{path}", token=token, data=data, headers=headers,
    )
    parsed = None
    if raw:
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
    return status, parsed, raw


def _get_video_detail(base_url, token, video_id):
    return _api_json(base_url, token, "GET", f"/api/videos/{video_id}")


def _plan_status_from_detail(detail: dict, plan_id: str):
    for plan in detail.get("plans") or []:
        if plan.get("id") == plan_id:
            return plan.get("status")
    return None


@dataclass
class PositivePathArtifacts:
    """Reusable outputs of a successful positive path.

    Task 6's CLI checks re-render and corrupt previews in scratch COPIES
    of these materials; the production plan folder itself is never
    mutated. All paths live inside the sandbox.
    """

    video_id: str
    plan_id: str
    source_path: Path        # sandbox-uploaded source video
    plan_folder: Path        # sandbox.storage / "plans" / {plan_id}
    plan_json: Path
    review_json: Path        # the imported review written by the API
    preview: Path            # rendered preview.mp4 in the plan folder
    verification: Path       # verification.json in the plan folder
    bundle: Path             # approved_bundle.zip in the plan folder
    approval: Path           # preview.approval.json in the plan folder
    repair_start_sec: float  # actual repairs[0].start_sec from the plan
    repair_end_sec: float    # actual repairs[0].end_sec from the plan

    def make_scratch_copy(self, scratch_dir) -> Path:
        """Byte-exact COPIES of the reusable plan materials in scratch_dir.

        Never mutates the positive-path plan folder; later checks work
        only on these copies. The copied plan.json keeps its absolute
        `source_video` pointing at the sandbox upload, so the copied plan
        remains hash-bound to the same (still valid) source video.
        """
        scratch_dir = Path(scratch_dir)
        scratch_dir.mkdir(parents=True, exist_ok=True)
        copied: list[Path] = []
        for name in ("plan.json", "review.json", "preview.mp4",
                     "verification.json"):
            source = self.plan_folder / name
            if source.is_file():
                target = scratch_dir / name
                shutil.copy2(source, target)
                copied.append(target)
        if not any(p.name == "plan.json" for p in copied):
            raise FileNotFoundError(
                f"plan.json missing from {self.plan_folder}"
            )
        return scratch_dir


@dataclass
class PositivePathOutcome:
    result: CheckResult
    artifacts: Optional[PositivePathArtifacts] = None


def run_positive_path(
    sandbox: "SandboxState",
    env: Optional[dict[str, str]] = None,
    api: Optional[APIHandle] = None,
    worker: Optional[WorkerHandle] = None,
    spec: Optional[CheckSpec] = None,
    start_sec: float = POSITIVE_PLAN_START_SEC,
    end_sec: float = POSITIVE_PLAN_END_SEC,
) -> PositivePathOutcome:
    """Required `positive-path` check (api-worker layer, design section 5).

    Drives the whole valid repair through public HTTP against the real
    sandbox API and the real worker process:

      upload → import recorded review → propose (12-14 s) → render →
      verify (preview artifact + verification JSON) → approve
      (AUTOMATED BROWSER TEST ONLY) → export (bundle ZIP)

    Asserts the state sequence is exactly `proposed → verified →
    approved` (the product defines no rendered/exported states; render
    and export are evidenced by their artifacts), records the plan's
    actual repairs[0] bounds, and asserts no analysis/agent job was ever
    queued (no Gemini, no live ASR — Requirement 2.5).

    `api`/`worker` may be pre-launched handles the caller owns (the
    orchestrator's shared services); when omitted the driver launches —
    and on exit stops — its own. Any failure is returned as a failed
    CheckResult, never raised.
    """
    spec = spec or next(
        s for s in build_registry() if s.id == "positive-path"
    )
    started = time.time()
    detail: dict = {"steps": []}
    own_api = api is None
    own_worker = worker is None
    token = sandbox.token
    artifacts: Optional[PositivePathArtifacts] = None

    def note(step, **kw):
        entry = {"step": step, "duration_s": kw.pop("duration_s", None)}
        entry.update(kw)
        detail["steps"].append(entry)

    def finish(outcome, blocking=None, error=None):
        return CheckResult(
            id=spec.id,
            title=spec.title,
            layer=spec.layer,
            required=spec.required,
            outcome=outcome,
            interface=spec.interface,
            duration_s=time.time() - started,
            error_output=error,
            blocking_reason=blocking,
            detail=detail,
        )

    def fail(message, blocking=None, extra=None):
        if extra:
            detail.update(extra)
        return PositivePathOutcome(
            finish(CheckStatus.FAIL, blocking=blocking or message,
                   error=message[:OUTPUT_TAIL]),
            None,
        )

    # ---- service launch (required check: cannot run = failure) --------
    try:
        if api is None:
            api = launch_api(sandbox)
        if env is None:
            env = sandbox_env(sandbox)
        if worker is None:
            worker = launch_worker(sandbox)
    except (RuntimeError, TimeoutError, OSError) as exc:
        return fail(
            f"positive path could not run: sandbox API/worker failed to "
            f"start: {type(exc).__name__}: {exc}",
            blocking="sandbox API/worker failed to start",
        )

    try:
        base = api.base_url

        # -- step 1: upload the copied demo video (multipart) ----------
        t0 = time.time()
        video_asset = sandbox.assets.get(FRESHNESS_VIDEO_ASSET)
        review_asset = sandbox.assets.get("review.json")
        if (video_asset is None or not video_asset.is_file()
                or review_asset is None or not review_asset.is_file()):
            raise _StepFailure(
                "required demo asset missing from sandbox "
                "(late_text_test.mp4 / review.json)"
            )
        review = json.loads(review_asset.read_text())
        recorded_hash = review.get("source_sha256")
        body, ctype = multipart_file_body(
            "file", video_asset.name, video_asset.read_bytes()
        )
        status, raw = _http_request(
            "POST", f"{base}/api/videos", token=token, data=body,
            headers={"Content-Type": ctype}, timeout=120.0,
        )
        if status != 201:
            raise _StepFailure(
                f"video upload rejected: HTTP {status}: "
                f"{raw[:400].decode('utf-8', 'replace')}"
            )
        video = json.loads(raw)
        video_id = video["id"]
        if video.get("sha256") != recorded_hash:
            raise _StepFailure(
                "uploaded video hash does not match the recorded "
                "source_sha256", detail={"uploaded": video.get("sha256"),
                                          "recorded": recorded_hash}
            )
        suffix = Path(video_asset.name).suffix or ".mp4"
        source_path = sandbox.storage_dir / "videos" / video_id / f"source{suffix}"
        if (not source_path.is_file()
                or file_sha256(source_path) != recorded_hash):
            raise _StepFailure(
                f"sandbox-uploaded source missing or hash-changed at "
                f"{source_path}"
            )
        note("upload", video_id=video_id, duration_s=time.time() - t0,
             uploaded_sha256=video.get("sha256"))

        # -- step 2: import the recorded review (hashes untouched) ------
        t0 = time.time()
        report = json.loads(review_asset.read_text())
        before_paths = _collect_source_video_paths(report)
        rewritten = rewrite_source_video_paths(report, source_path)
        if not rewritten:
            raise _StepFailure("no source_video path field found to rewrite")
        status, parsed, raw = _api_json(
            base, token, "POST",
            f"/api/videos/{video_id}/review",
            payload={"report": report},
        )
        if status != 200:
            body_text = raw[:400].decode("utf-8", "replace")
            blocking = (
                STALE_EVIDENCE_REASON
                if "different source" in body_text or "hash" in body_text
                else None
            )
            raise _StepFailure(
                f"review import rejected: HTTP {status}: {body_text}",
                detail={"blocking": blocking},
            )
        findings_recorded = (parsed or {}).get("findings")
        if findings_recorded != len(report.get("findings", [])):
            raise _StepFailure(
                f"review import recorded {findings_recorded} findings, "
                f"expected {len(report.get('findings', []))}"
            )
        status, detail_video, _ = _get_video_detail(base, token, video_id)
        if status != 200 or not (detail_video or {}).get("has_review"):
            raise _StepFailure("review not recorded after import (has_review)")
        note("import-review", duration_s=time.time() - t0,
             findings=findings_recorded,
             source_video_fields_rewritten=rewritten,
             original_source_paths=before_paths)

        # -- step 3: propose the repair plan (12-14 s) ------------------
        t0 = time.time()
        status, plan_resp, raw = _api_json(
            base, token, "POST", f"/api/videos/{video_id}/plans",
            payload={"start_sec": start_sec, "end_sec": end_sec},
        )
        if status != 201:
            raise _StepFailure(
                f"plan proposal rejected: HTTP {status}: "
                f"{raw[:400].decode('utf-8', 'replace')}"
            )
        plan_id = plan_resp["id"]
        if plan_resp.get("status") != "proposed":
            raise _StepFailure(
                f"plan created with status {plan_resp.get('status')!r}, "
                f"expected 'proposed'"
            )
        plan_data = plan_resp.get("data") or {}
        repairs = plan_data.get("repairs") or []
        if not repairs:
            raise _StepFailure("plan carries no repair interval")
        repair_start = float(repairs[0]["start_sec"])
        repair_end = float(repairs[0]["end_sec"])
        # The plan's OWN bounds (never the review's text_start/text_end)
        # drive every later defect-interval derivation.
        if (repair_start, repair_end) != (float(start_sec), float(end_sec)):
            raise _StepFailure(
                f"plan repair interval is {repair_start}-{repair_end}s, "
                f"expected {start_sec}-{end_sec}s"
            )
        plan_folder = sandbox.storage_dir / "plans" / plan_id
        if not (plan_folder / "plan.json").is_file():
            raise _StepFailure(
                f"plan folder/plan.json missing at {plan_folder}"
            )
        states = ["proposed"]
        note("propose", plan_id=plan_id, duration_s=time.time() - t0,
             repair_start_sec=repair_start, repair_end_sec=repair_end,
             timing_basis=plan_data.get("timing_basis"))

        # -- step 4: render + verify through the REAL worker ------------
        t0 = time.time()
        status, parsed, raw = _api_json(
            base, token, "POST", f"/api/plans/{plan_id}/render"
        )
        if status != 202 or not (parsed or {}).get("job_id"):
            raise _StepFailure(
                f"render request not accepted: HTTP {status}: "
                f"{raw[:400].decode('utf-8', 'replace')}"
            )
        render_job_id = parsed["job_id"]
        job = wait_for_job(
            base, token, render_job_id,
            timeout=RENDER_JOB_TIMEOUT_S, poll=0.5,
        )
        if job.get("status") != "completed":
            raise _StepFailure(
                f"render job {render_job_id} ended "
                f"{job.get('status')!r}: {job.get('error')}",
                detail={"render_job": job},
            )
        status, detail_video, _ = _get_video_detail(base, token, video_id)
        plan_status = _plan_status_from_detail(detail_video or {}, plan_id)
        if plan_status != "verified":
            worker_tail = worker.tail_output() if worker else ""
            raise _StepFailure(
                f"plan status after render is {plan_status!r}, "
                f"expected 'verified'\nworker tail:\n{worker_tail}",
                detail={"render_job": job},
            )
        states.append("verified")

        # Rendering evidenced by the preview artifact + verification JSON.
        status, preview_bytes = _http_request(
            "GET", f"{base}/api/plans/{plan_id}/preview", token=token,
            timeout=60.0,
        )
        if (status != 200 or len(preview_bytes) < 2048
                or b"ftyp" not in preview_bytes[:64]):
            raise _StepFailure(
                f"preview artifact missing/invalid: HTTP {status}, "
                f"{len(preview_bytes)} bytes"
            )
        status, verification, raw = _api_json(
            base, token, "GET", f"/api/plans/{plan_id}/verification"
        )
        if status != 200 or not isinstance(verification, dict):
            raise _StepFailure(
                f"verification JSON unavailable: HTTP {status}: "
                f"{raw[:400].decode('utf-8', 'replace')}"
            )
        if verification.get("passed") is not True:
            raise _StepFailure(
                "preview verification did not record success: "
                f"passed={verification.get('passed')!r}",
                detail={"verification": {
                    k: verification.get(k) for k in
                    ("passed", "timing_matches", "audio_samples_identical")
                }},
            )
        note("render-verify", job_id=render_job_id,
             duration_s=time.time() - t0,
             preview_bytes=len(preview_bytes),
             verification_passed=True)

        # -- step 5: approve (AUTOMATED BROWSER TEST ONLY) --------------
        t0 = time.time()
        status, parsed, raw = _api_json(
            base, token, "POST", f"/api/plans/{plan_id}/approve",
            payload={"reviewer": POSITIVE_REVIEWER,
                     "confirmation": "APPROVE",
                     "reviewed_preview": True},
        )
        if status != 202 or not (parsed or {}).get("job_id"):
            raise _StepFailure(
                f"approval request not accepted: HTTP {status}: "
                f"{raw[:400].decode('utf-8', 'replace')}"
            )
        approval_job_id = parsed["job_id"]
        job = wait_for_job(
            base, token, approval_job_id,
            timeout=APPROVAL_JOB_TIMEOUT_S, poll=0.5,
        )
        if job.get("status") != "completed":
            raise _StepFailure(
                f"approval job {approval_job_id} ended "
                f"{job.get('status')!r}: {job.get('error')}",
                detail={"approval_job": job},
            )
        status, detail_video, _ = _get_video_detail(base, token, video_id)
        plan_status = _plan_status_from_detail(detail_video or {}, plan_id)
        if plan_status != "approved":
            raise _StepFailure(
                f"plan status after approval is {plan_status!r}, "
                f"expected 'approved'",
                detail={"approval_job": job},
            )
        states.append("approved")

        # Approval row + export bundle artifact.
        status, approval, raw = _api_json(
            base, token, "GET", f"/api/plans/{plan_id}/approval"
        )
        if status != 200 or not isinstance(approval, dict):
            raise _StepFailure(
                f"approval record unavailable: HTTP {status}: "
                f"{raw[:400].decode('utf-8', 'replace')}"
            )
        if (approval.get("reviewer") != POSITIVE_REVIEWER
                or approval.get("decision") != "approved"):
            raise _StepFailure(
                f"approval record shows reviewer="
                f"{approval.get('reviewer')!r}, decision="
                f"{approval.get('decision')!r}"
            )
        status, bundle_bytes = _http_request(
            "GET", f"{base}/api/plans/{plan_id}/bundle", token=token,
            timeout=60.0,
        )
        if (status != 200 or not bundle_bytes
                or bundle_bytes[:4] != b"PK\x03\x04"):
            raise _StepFailure(
                f"export bundle missing/invalid: HTTP {status}, "
                f"{len(bundle_bytes)} bytes"
            )
        note("approve-export", job_id=approval_job_id,
             duration_s=time.time() - t0,
             reviewer=POSITIVE_REVIEWER,
             bundle_bytes=len(bundle_bytes))

        # -- final assertions: state sequence + no analysis/agent -------
        status, detail_video, _ = _get_video_detail(base, token, video_id)
        jobs = (detail_video or {}).get("jobs") or []
        kinds = sorted({j.get("kind") for j in jobs})
        if kinds != sorted(POSITIVE_ALLOWED_JOB_KINDS):
            raise _StepFailure(
                f"job kinds for the positive-path video are {kinds}; only "
                f"{sorted(POSITIVE_ALLOWED_JOB_KINDS)} may ever be queued "
                f"(no analysis, no agent, no Gemini, no live ASR)",
                detail={"jobs": jobs},
            )
        unfinished = [j for j in jobs if j.get("status") != "completed"]
        if unfinished:
            raise _StepFailure(
                f"jobs not completed: {unfinished}", detail={"jobs": jobs}
            )
        if (detail_video or {}).get("agent") is not None:
            raise _StepFailure("an agent run was recorded (expected none)")
        if states != ["proposed", "verified", "approved"]:
            raise _StepFailure(
                f"observed plan state sequence {states!r} is not exactly "
                f"proposed -> verified -> approved"
            )

        artifacts = PositivePathArtifacts(
            video_id=video_id,
            plan_id=plan_id,
            source_path=source_path,
            plan_folder=plan_folder,
            plan_json=plan_folder / "plan.json",
            review_json=plan_folder / "review.json",
            preview=plan_folder / "preview.mp4",
            verification=plan_folder / "verification.json",
            bundle=plan_folder / "approved_bundle.zip",
            approval=plan_folder / "preview.approval.json",
            repair_start_sec=repair_start,
            repair_end_sec=repair_end,
        )

        detail.update({
            "video_id": video_id,
            "plan_id": plan_id,
            "state_sequence": states,
            "repair_interval": {
                "start_sec": repair_start,
                "end_sec": repair_end,
                "source": "plan.repairs[0] (never review text_start/text_end)",
            },
            "jobs": [{"id": j.get("id"), "kind": j.get("kind"),
                      "status": j.get("status")} for j in jobs],
            "no_analysis_or_agent_jobs": True,
            "artifacts": {
                "plan_folder": str(plan_folder),
                "source_path": str(source_path),
                "preview": str(artifacts.preview),
                "verification": str(artifacts.verification),
                "bundle": str(artifacts.bundle),
                "approval": str(artifacts.approval),
                "scratch_copy_note": "later CLI checks use byte-exact "
                "copies via make_scratch_copy; the plan folder is never "
                "mutated in place",
            },
            "reviewer": POSITIVE_REVIEWER,
        })

        return PositivePathOutcome(
            finish(CheckStatus.PASS), artifacts,
        )

    except _StepFailure as exc:
        detail.update(exc.detail)
        blocking = detail.pop("blocking", None)
        return PositivePathOutcome(
            finish(CheckStatus.FAIL, blocking=blocking or str(exc),
                   error=str(exc)[:OUTPUT_TAIL]),
            None,
        )
    except TimeoutError as exc:
        return PositivePathOutcome(
            finish(CheckStatus.FAIL, blocking="timeout", error=str(exc)),
            None,
        )
    finally:
        # Stop only what this driver started; caller-owned services
        # (the orchestrator's shared API/worker) keep running.
        if own_worker and worker is not None:
            worker.stop()
        if own_api and api is not None:
            api.stop()


def _collect_source_video_paths(node) -> list:
    """Record the original source_video path values (for the report)."""
    paths: list = []

    def walk(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                if key == "source_video" and isinstance(value, str):
                    paths.append(value)
                else:
                    walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(node)
    return paths


# ---------------------------------------------------------------------------
# Orchestration (execution drivers wired in by later tasks)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Completed release checks. Existing product modules are not imported here.
# ---------------------------------------------------------------------------
def scrub_output(value, tokens=()):
    """Scrub generated credentials and named credential assignments recursively."""
    if isinstance(value, dict):
        return {str(k): scrub_output(v, tokens) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_output(v, tokens) for v in value]
    if not isinstance(value, str):
        return value
    for token in tokens:
        if token:
            value = value.replace(token, '[REDACTED]')
    return re.sub(r'(?i)((?:api[_-]?key|token|password)\s*[=:]\s*)[^\s,;"\'}]+',
                  r'\1[REDACTED]', value)


def result_for(spec, started, detail=None, error=None, skipped=False):
    return CheckResult(spec.id, spec.title, spec.layer, spec.required,
                       CheckStatus.SKIPPED if skipped else CheckStatus.FAIL if error else CheckStatus.PASS,
                       spec.interface, round(time.monotonic() - started, 3),
                       str(error)[-OUTPUT_TAIL:] if error and not skipped else None,
                       str(error) if error else None, detail or {})


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


def fresh_record(sandbox, api, make_plan=False):
    body, content_type = multipart_file_body('file', 'fixture.mp4', sandbox.assets['late_text_test.mp4'].read_bytes())
    status, raw = _http_request('POST', api.base_url + '/api/videos', token=sandbox.token,
                                data=body, headers={'Content-Type': content_type})
    expect(status == 201, f'Upload failed: HTTP {status}: {raw[:500]!r}')
    video = json.loads(raw)
    source = sandbox.storage_dir / 'videos' / video['id'] / 'source.mp4'
    review = json.loads(sandbox.assets['review.json'].read_text())
    expect(video['sha256'] == review['source_sha256'], 'Recorded evidence no longer matches fixture')
    rewrite_source_video_paths(review, source)
    status, _, raw = _api_json(api.base_url, sandbox.token, 'POST',
                             f"/api/videos/{video['id']}/review", {'report': review})
    expect(status == 200, f'Review import failed: {status}: {raw[:500]!r}')
    plan = None
    if make_plan:
        status, plan, raw = _api_json(api.base_url, sandbox.token, 'POST',
                                    f"/api/videos/{video['id']}/plans", {'start_sec': 12, 'end_sec': 14})
        expect(status == 201, f'Plan failed: {status}: {raw[:500]!r}')
    return video, source, review, plan


def run_negative_api(spec):
    started = time.monotonic()
    with build_sandbox() as sandbox:
        api = launch_api(sandbox)
        worker = None
        try:
            vid, source, review, plan = fresh_record(sandbox, api, spec.id in {
                'negative-approval-guard', 'negative-worker-source-failure'})
            base, token, video_id = api.base_url, sandbox.token, vid['id']
            detail = {'video_id': video_id}
            if spec.id == 'negative-integrity-hash':
                # A fresh upload without imported evidence proves rejection creates no review.
                body, ct = multipart_file_body('file', 'mismatch.mp4', sandbox.assets['late_text_test.mp4'].read_bytes())
                status, raw = _http_request('POST', base + '/api/videos', token=token, data=body,
                                             headers={'Content-Type': ct})
                expect(status == 201, 'Negative fixture upload failed')
                video_id = json.loads(raw)['id']
                detail['video_id'] = video_id
                review['source_sha256'] = '0' * 64
                status, _, raw = _api_json(base, token, 'POST', f'/api/videos/{video_id}/review', {'report': review})
                expect(status == 422, f'Mismatched review accepted or unexpected HTTP {status}: {raw[:300]!r}')
                _, data, _ = _get_video_detail(base, token, video_id)
                expect(not data['has_review'] and not data['plans'] and not data['jobs'], 'Rejected evidence advanced pipeline')
            elif spec.id == 'negative-integrity-stored':
                review['source_sha256'] = '0' * 64
                with sqlite3.connect(sandbox.db_path) as conn:
                    conn.execute('UPDATE videos SET report=? WHERE id=?', (json.dumps(review), video_id))
                status, _, _ = _api_json(base, token, 'POST', f'/api/videos/{video_id}/plans', {'start_sec': 12, 'end_sec': 14})
                expect(status in (409, 422), f'Tampered stored review accepted: HTTP {status}')
                _, data, _ = _get_video_detail(base, token, video_id)
                expect(not data['plans'] and not list((sandbox.storage_dir / 'plans').glob('*')), 'Tampered review produced a plan')
            elif spec.id == 'negative-integrity-source':
                replacement = sandbox.assets['aligned_text_test.mp4']
                expect(file_sha256(replacement) != file_sha256(source), 'Replacement must differ')
                shutil.copyfile(replacement, source)
                status, _ = _http_request('GET', base + f'/api/videos/{video_id}/media', token=token)
                expect(status == 409, f'Changed-source media access not rejected: {status}')
                status, _, _ = _api_json(base, token, 'POST', f'/api/videos/{video_id}/plans', {'start_sec': 12, 'end_sec': 14})
                expect(status in (409, 422), f'Changed source produced plan: {status}')
                _, data, _ = _get_video_detail(base, token, video_id)
                expect(not data['plans'] and not data['jobs'], 'Changed-source pipeline advanced')
            elif spec.id == 'negative-approval-guard':
                status, _, _ = _api_json(base, token, 'POST', f"/api/plans/{plan['id']}/approve",
                                         {'reviewer': POSITIVE_REVIEWER, 'confirmation': 'APPROVE', 'reviewed_preview': True})
                expect(status == 409, f'Unverified approval not rejected: HTTP {status}')
                status, _ = _http_request('GET', base + f"/api/plans/{plan['id']}/bundle", token=token)
                expect(status == 409, 'Unverified plan exported a bundle')
                _, data, _ = _get_video_detail(base, token, video_id)
                expect(_plan_status_from_detail(data, plan['id']) == 'proposed' and not data['jobs'], 'Approval rejection mutated state')
            elif spec.id == 'negative-worker-source-failure':
                status, job, raw = _api_json(base, token, 'POST', f"/api/plans/{plan['id']}/render")
                expect(status == 202, f'Render was not queued while source valid: {status}: {raw[:300]!r}')
                accepted = time.monotonic()
                replacement = sandbox.assets['aligned_text_test.mp4']
                expect(file_sha256(replacement) != file_sha256(source), 'Replacement must differ')
                shutil.copyfile(replacement, source)
                replaced = time.monotonic()
                worker = launch_worker(sandbox)
                worker_started = time.monotonic()
                done = wait_for_job(base, token, job['job_id'], timeout=60)
                _, data, _ = _get_video_detail(base, token, video_id)
                expect(done['status'] == 'failed' and done.get('error'), f'Worker failed to record rejection: {done}')
                expect(_plan_status_from_detail(data, plan['id']) == 'render_failed', 'Worker plan state is not render_failed')
                expect('source' in done['error'].lower() and 'changed' in done['error'].lower(), 'Failure had unrelated cause')
                detail.update({'job': done, 'order_monotonic': [accepted, replaced, worker_started]})
            return result_for(spec, started, detail)
        finally:
            if worker:
                worker.stop()
            api.stop()


def check_bundle(artifacts):
    from zipfile import ZipFile
    with ZipFile(artifacts.bundle) as archive:
        expect(archive.testzip() is None, 'Bundle CRC failed')
        approval = json.loads(archive.read('approval.json'))
        for key, name in {'source': 'original.mp4', 'plan': 'repair_plan.json', 'preview': 'reviewed_preview.mp4'}.items():
            expect(hashlib.sha256(archive.read(name)).hexdigest() == approval['files'][key]['sha256'], f'Bundle hash mismatch: {name}')
        plan = json.loads(archive.read('repair_plan.json'))
        review_bytes = archive.read('review_report.json')
        expect(hashlib.sha256(review_bytes).hexdigest() == plan['review_report_sha256'], 'Exported review hash mismatch')
        review = json.loads(review_bytes)
        expect(json.loads(archive.read('transcript_snapshot.json')) == review['speech_evidence'], 'Transcript snapshot mismatch')
        expect(json.loads(archive.read('caption_snapshot.json')) == review['caption_evidence'], 'Caption snapshot mismatch')
        expect(json.loads(archive.read('verification.json')) == approval['verification'], 'Exported verification mismatch')
        return {'entries': archive.namelist(), 'approved_hashes_match': True}


def run_preview_negative(spec, sandbox, artifacts):
    started = time.monotonic()
    expect(artifacts is not None, 'Positive path artifacts unavailable')
    folder = artifacts.make_scratch_copy(sandbox.root / spec.id)
    plan = json.loads((folder / 'plan.json').read_text())
    repair = plan['repairs'][0]
    start, end = repair['start_sec'], repair['end_sec']
    env = sandbox_env(sandbox)
    variants = []
    if spec.id == 'cli-negative-preview-decode':
        for label, content in [('garbage', b'not-a-media-container' * 64),
                               ('truncated', artifacts.preview.read_bytes()[:32])]:
            path = folder / (label + '.mp4'); path.write_bytes(content)
            variants.append((label, path))
    else:
        # These defects are restricted to the actual repair interval, never the old caption interval.
        dimensions = run_tool(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                               '-show_entries', 'stream=width,height', '-of', 'json', artifacts.preview], env, folder)
        expect(dimensions.returncode == 0, 'Cannot inspect valid preview dimensions')
        frame_height = json.loads(dimensions.output)['streams'][0]['height']
        band_height = max(60, frame_height // 5)
        for label, y, height in [('caption', frame_height - band_height, band_height),
                                  ('protected_region', 0, frame_height // 2)]:
            target = folder / (label + '.mp4')
            filt = f"drawbox=x=0:y={y}:w=iw:h={height}:color=white:t=fill:enable='gte(t,{start})*lt(t,{end})'"
            generated = run_tool(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-i', artifacts.preview,
                                  '-vf', filt, '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p',
                                  '-c:a', 'copy', target], env, folder)
            expect(generated.returncode == 0, f'Defect generation failed: {generated.output}')
            probe = run_tool(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', target], env, folder)
            expect(probe.returncode == 0, 'Content-defect fixture is not playable')
            variants.append((label, target))
    detail = {'repair_interval': [start, end], 'variants': []}
    for label, path in variants:
        report = folder / (label + '.verification.json')
        run = run_tool([sys.executable, REPO_ROOT / 'verify_preview.py', path, folder / 'plan.json', report], env, folder)
        expect(not run.timed_out and run.returncode not in (None, 0), f'Damaged preview was not rejected: {label}: {run.output}')
        verification = json.loads(report.read_text()) if report.exists() else None
        if spec.id == 'cli-negative-preview-content':
            expect(verification is not None and verification.get('passed') is False, f'Expected content-verification failure, got tool error: {run.output}')
            expect(verification.get('timing_matches') and verification.get('audio_samples_identical'), 'Defect also changed timing/audio')
            checks = verification.get('outside_frame_checks', [])
            if label == 'caption':
                expect(any(not item['passed'] for item in verification.get('frame_checks', [])), 'Caption defect not caught by OCR')
            else:
                expect(any(not item['passed'] and item.get('region') == 'above_caption_band' for item in checks), 'Protected-region defect not caught')
        else:
            expect(verification is None, 'Decoder failure unexpectedly produced a content report')
        detail['variants'].append({'label': label, 'exit_code': run.returncode, 'verification_passed': verification.get('passed') if verification else None})
    return result_for(spec, started, detail)


def parse_pytest_report(path):
    import xml.etree.ElementTree as ET
    tree = ET.parse(path)
    suites = list(tree.getroot().iter('testsuite'))
    result = {key: sum(int(s.get(key, '0')) for s in suites) for key in ('tests', 'failures', 'errors', 'skipped')}
    result['passed'] = result['tests'] - result['failures'] - result['errors'] - result['skipped']
    expect(result['tests'] > 0, 'Required suite collected zero tests')
    return result


def run_suite(spec):
    started = time.monotonic()
    with build_sandbox() as sandbox:
        env = sandbox_env(sandbox)
        # All suite-created temporary work, including golden reports, stays below this sandbox.
        temp_root = sandbox.root / 'suite-tmp'; temp_root.mkdir()
        for name in _TEMP_ENV_NAMES:
            env[name] = str(temp_root.resolve())
        junit = sandbox.root / 'results.xml'
        if spec.id == 'suite-golden':
            cmd = [sys.executable, str(REPO_ROOT / 'analysis/run_golden.py')]
        else:
            target = 'tests/' if spec.id == 'suite-application' else 'test_review_corrections.py'
            cmd = [sys.executable, '-m', 'pytest', target, '-q', f'--junitxml={junit}']
        run = run_tool(cmd, env, REPO_ROOT, timeout=900, log_dir=sandbox.root, log_name='suite.log')
        if spec.id == 'suite-golden':
            logs = (sandbox.root / 'suite.log').read_text(errors='replace')
            match = re.search(r'Evaluation report: (.+)', logs)
            expect(match is not None, f'Golden report path missing: {run.output}')
            report_path = Path(match[1].strip()).resolve()
            expect(report_path.is_relative_to(temp_root.resolve()), 'Golden report escaped sandbox')
            report = json.loads(report_path.read_text())
            counts = {key: report[key] for key in ('passed', 'failed', 'false_passes')}
            counts['tests'] = len(report['cases'])
            expect(counts['tests'] > 0, 'Golden suite collected zero cases')
        else:
            expect(junit.exists(), f'Test report missing: {run.output}')
            counts = parse_pytest_report(junit)
        failed = (run.returncode != 0 or run.timed_out
                  or counts.get('failures', 0) or counts.get('errors', 0)
                  or counts.get('failed', 0) or counts.get('false_passes', 0))
        return result_for(spec, started, {'counts': counts, 'command': [str(a) for a in cmd]},
                          error=f'Suite failed: {run.output}' if failed else None)


def collect_environment_versions():
    values = {'python': sys.version.split()[0], 'sqlite': sqlite3.sqlite_version}
    # No inherited credentials and no application imports for version probes either.
    with build_sandbox() as sb:
        env = sandbox_env(sb)
        for tool in ('ffmpeg', 'ffprobe', 'tesseract', 'node'):
            run = run_tool([tool, '--version' if tool in ('node', 'tesseract') else '-version'], env, REPO_ROOT, timeout=10)
            values[tool] = run.output.splitlines()[0] if run.returncode == 0 and run.output else 'unavailable'
    return values


def snapshot_protected_files():
    result = {}
    for base in (REPO_ROOT / 'fixtures', REPO_ROOT / 'storage'):
        if base.exists():
            for path in sorted(base.rglob('*')):
                if path.is_file() and not path.is_symlink():
                    result[str(path.relative_to(REPO_ROOT))] = file_sha256(path)
    for name in ('risk_caption.png', 'analysis/golden_manifest.json'):
        path = REPO_ROOT / name
        if path.is_file():
            result[name] = file_sha256(path)
    return result


def write_release_report(args, registry, results, versions, tokens, started, extra=None):
    from datetime import datetime, timezone
    directory = Path(args.report_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    identity = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    destination = directory / f'release-report-{identity}.json'
    all_registered = {s.id for s in registry} <= {r.id for r in results}
    passed = all_registered and all(r.outcome == CheckStatus.PASS for r in results if r.required) and not any(r.outcome == CheckStatus.FAIL for r in results)
    data = {'generated_at_utc': datetime.now(timezone.utc).isoformat(), 'status': 'pass' if passed else 'fail',
            'scope_note': SCOPE_NOTE, 'environment_versions': versions,
            'duration_s': round(time.monotonic() - started, 3),
            'checks': [r.to_dict() for r in results],
            'executed_in_this_run': [r.to_dict() for r in results if r.outcome != CheckStatus.SKIPPED],
            'proposed_or_deferred': [{'check': r.id, 'reason': r.blocking_reason} for r in results if r.outcome == CheckStatus.SKIPPED],
            'limitations': ['Saved speech evidence only; no live ASR or Gemini in this harness.',
                            'SQLite sandbox; this run does not verify PostgreSQL deployment.',
                            'No transcript-accuracy or regulatory-compliance determination.'],
            **(extra or {})}
    data = scrub_output(data, tokens)
    encoded = json.dumps(data, indent=2, allow_nan=False) + '\n'
    temporary = destination.with_suffix('.tmp'); temporary.write_text(encoded); temporary.replace(destination)
    rows = ['# AgentProof release verification', '', f"Result: **{data['status']}**", '', SCOPE_NOTE, '',
            '| Check | Layer | Outcome | Seconds |', '|---|---|---|---|']
    rows += [f"| {r.id} | {r.layer} | {r.outcome} | {r.duration_s:.2f} |" for r in results]
    rows += ['', 'See the JSON report for actual counts, errors and unassessed scope.']
    destination.with_suffix('.md').write_text('\n'.join(rows) + '\n')
    print(f'Release report: {destination}')
    return destination


def run_optional_browser(spec, args):
    started = time.monotonic()
    if args.skip_browser:
        return result_for(spec, started, error='skipped by explicit --skip-browser option', skipped=True)
    if not (REPO_ROOT / 'frontend/dist/index.html').is_file():
        return result_for(spec, started, error='frontend build unavailable; run npm ci and npm run build in frontend', skipped=True)
    with build_sandbox() as sandbox:
        env = sandbox_env(sandbox)
        probe = run_tool(['node', '--input-type=module', '-e',
                         "import {chromium} from '@playwright/test'; import fs from 'node:fs'; process.exit(fs.existsSync(chromium.executablePath())?0:3)"],
                         env, REPO_ROOT / 'frontend', timeout=30)
        if probe.returncode != 0:
            return result_for(spec, started, error='Playwright or its Chromium browser unavailable', skipped=True)
        api = launch_api(sandbox); worker = None
        try:
            worker = launch_worker(sandbox)
            env['APP_URL'] = api.base_url
            run = run_tool(['node', 'frontend/e2e.mjs'], env, REPO_ROOT, timeout=360)
            expect(run.returncode == 0 and not run.timed_out, f'Browser E2E failed: {run.output}')
            return result_for(spec, started, {'exit_code': run.returncode})
        finally:
            if worker: worker.stop()
            api.stop()


def run_checks(registry: list[CheckSpec], args: argparse.Namespace) -> list[CheckResult]:
    started = time.monotonic()
    results = []
    tokens = []
    versions = collect_environment_versions()
    before = snapshot_protected_files()
    error = None
    try:
        with build_sandbox(keep=args.keep) as sandbox:
            tokens.append(sandbox.token)
            artifacts = None
            fresh = False
            for spec in registry:
                print(f'RUN: {spec.id}', flush=True)
                check_started = time.monotonic()
                try:
                    if spec.id == 'evidence-freshness':
                        result = run_evidence_freshness(sandbox, spec)
                        fresh = result.outcome == CheckStatus.PASS
                    elif spec.id == 'positive-path':
                        expect(fresh, 'Evidence freshness failed; positive path blocked')
                        outcome = run_positive_path(sandbox, spec=spec)
                        result, artifacts = outcome.result, outcome.artifacts
                        if result.outcome == CheckStatus.PASS:
                            result.detail['bundle_integrity'] = check_bundle(artifacts)
                    elif spec.id.startswith('negative-'):
                        expect(fresh, 'Evidence freshness failed; scenario blocked')
                        result = run_negative_api(spec)
                    elif spec.id.startswith('cli-negative-'):
                        result = run_preview_negative(spec, sandbox, artifacts)
                    elif spec.id.startswith('suite-'):
                        result = run_suite(spec)
                    elif spec.id == 'optional-browser-e2e':
                        result = run_optional_browser(spec, args)
                    else:
                        raise ValueError('Unrecognized check: ' + spec.id)
                except Exception as exc:
                    result = result_for(spec, check_started, error=f'{type(exc).__name__}: {exc}')
                results.append(result)
                print(f'{result.outcome.upper()}: {spec.id}', flush=True)
            after = snapshot_protected_files()
            # A running application may legitimately write storage concurrently. This
            # conservative comparison fails rather than silently claiming isolation.
            expect(before == after, 'Protected fixture/storage files changed during verification')
            write_release_report(args, registry, results, versions, tokens, started,
                                 {'protected_files_unchanged': True,
                                  'retained_sandbox': str(sandbox.root) if args.keep else None})
    except BaseException as exc:
        error = exc
        remaining = [s for s in registry if s.id not in {r.id for r in results}]
        for spec in remaining:
            results.append(result_for(spec, time.monotonic(), error=f'Could not run: {type(exc).__name__}: {exc}'))
        if not remaining:
            results.append(CheckResult('harness-safety', 'Sandbox/report lifecycle', 'cli', True,
                                       CheckStatus.FAIL, 'orchestration', 0, str(exc), str(exc), {}))
        write_release_report(args, registry, results, versions, tokens, started,
                             {'harness_error': str(exc), 'protected_files_unchanged': before == snapshot_protected_files()})
    if isinstance(error, KeyboardInterrupt):
        raise error
    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_release.py",
        description=(
            "AgentProof release verification harness. Runs the full "
            "review → plan → render/verify → approve → export workflow "
            "against controlled demo assets in an isolated sandbox and "
            "emits a pass/fail Release Report. "
            + SCOPE_NOTE
            + "."
        ),
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="retain the sandbox temp tree for debugging (path is printed and recorded in the report)",
    )
    parser.add_argument(
        "--report-dir",
        default="./release-reports/",
        help="directory for the Release Report (default: ./release-reports/)",
    )
    parser.add_argument(
        "--skip-browser",
        action="store_true",
        help="record the optional browser e2e check as skipped-by-request",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    started = time.time()

    # Registry designation happens before any execution (Req 1.6).
    registry = build_registry()

    try:
        results = run_checks(registry, args)
    except NotImplementedError as exc:
        # Harness-level wiring absent: exit 2, never mistaken for a product
        # failure, and never a partial report claiming checks ran.
        print(f"harness error: {exc}", file=sys.stderr)
        return EXIT_HARNESS_ERROR
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"harness setup error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_HARNESS_ERROR
    except KeyboardInterrupt:
        print("interrupted; sandbox cleanup runs in the sandbox context manager",
              file=sys.stderr)
        return EXIT_HARNESS_ERROR

    missing = {s.id for s in registry if s.required} - {r.id for r in results}
    if missing:
        print("verification FAILED: missing required checks: " + ", ".join(sorted(missing)), file=sys.stderr)
        return EXIT_CHECK_FAILURE

    required_failed = [
        r for r in results if r.required and r.outcome != CheckStatus.PASS
    ]
    optional_failed = [r for r in results if not r.required and r.outcome == CheckStatus.FAIL]
    if required_failed or optional_failed:
        first = (required_failed or optional_failed)[0]
        print(
            f"verification FAILED: {first.blocking_reason or first.id}",
            file=sys.stderr,
        )
        return EXIT_CHECK_FAILURE

    skipped_optional = [
        r for r in results if not r.required and r.outcome == CheckStatus.SKIPPED
    ]
    n_required = sum(1 for r in results if r.required)
    if skipped_optional:
        print(
            f"verification passed ({n_required} required checks, "
            f"{len(skipped_optional)} optional skipped)"
        )
    else:
        print(f"verification passed ({n_required} required checks)")
    print(f"total harness time: {time.time() - started:.1f}s")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
