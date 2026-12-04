"""Start an isolated, local test workspace using AgentProof's real app."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-open", action="store_true", help="Do not open a browser")
    flags = parser.parse_args()
    missing = [name for name in ("ffmpeg", "ffprobe", "tesseract") if not shutil.which(name)]
    if missing:
        parser.exit(1, "Install these commands first: " + ", ".join(missing) + "\n")
    frontend = ROOT / "frontend"
    ui_archive = ROOT / "judge-ui.zip"
    if not (frontend / "dist/index.html").is_file() and ui_archive.is_file():
        shutil.unpack_archive(ui_archive, frontend)
    if not (frontend / "dist/index.html").is_file():
        parser.exit(1, "Use the packaged test build, or run npm --prefix frontend ci and npm --prefix frontend run build first.\n")
    # Resolve aliases such as /var and /tmp before starting the OCR tools.
    temp_root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix="agentproof-judge-", dir=temp_root) as workspace:
        sandbox = Path(workspace).resolve()
        tool_temp = sandbox / "tmp"
        tool_temp.mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        token = secrets.token_urlsafe(32)
        env = {k:v for k,v in os.environ.items() if k in {"PATH", "HOME", "SYSTEMROOT", "LANG"} or k.startswith("LC_")}
        env.update(APP_TOKEN=token, APP_URL=url, DATABASE_URL=f"sqlite:///{sandbox / 'review.sqlite3'}",
                   STORAGE_DIR=str(sandbox / "media"), PYTHONDONTWRITEBYTECODE="1",
                   TMPDIR=str(tool_temp), TEMP=str(tool_temp), TMP=str(tool_temp))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        children = []
        def launch(*args):
            process = subprocess.Popen([sys.executable, *args], cwd=ROOT, env=env)
            children.append(process)
            return process
        try:
            api = launch("-m", "uvicorn", "agentproof.api:create_app", "--factory",
                         "--host", "127.0.0.1", "--port", str(port), "--no-access-log")
            for _ in range(100):
                if api.poll() is not None:
                    raise RuntimeError("API did not start. See the error above.")
                try:
                    with opener.open(url + "/api/health", timeout=1) as response:
                        json.load(response)
                    break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.2)
            else:
                raise RuntimeError("API did not become ready.")
            subprocess.run([sys.executable, "scripts/seed_demo.py"], cwd=ROOT, env=env, check=True)
            worker = launch("-m", "agentproof.worker")
            print(f"\nAgentProof demo: {url}\nTemporary workspace token: {token}\n"
                  "Paste it into Workspace token → Connect. Press Ctrl+C here when done.\n", flush=True)
            if not flags.no_open:
                try:
                    webbrowser.open(url)
                except webbrowser.Error:
                    pass
            while worker.poll() is None and api.poll() is None:
                time.sleep(0.5)
            raise RuntimeError("API or worker stopped unexpectedly.")
        except KeyboardInterrupt:
            print("\nClosing disposable demo workspace. Downloaded files are not removed.", flush=True)
        finally:
            for child in reversed(children):
                if child.poll() is None:
                    child.terminate()
            for child in reversed(children):
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == "__main__":
    main()
