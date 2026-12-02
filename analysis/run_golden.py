"""Run CCN-Check against manually labeled fixtures in an isolated directory."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
MANIFEST = Path(__file__).with_name("golden_manifest.json")
TIMING_KEYS = ("narration_start", "narration_end", "text_start", "text_end")
CHECKS = ("All 3 summary tests passed.", "All 3 timing tests passed.")


def run(command, cwd):
    return subprocess.run(
        command, cwd=cwd, capture_output=True, text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )


def generate_clip(case, target):
    duration = case.get("duration", 20)
    start, end = case["audio"]
    # Use lossless PCM so codec priming cannot shift the labeled audio window.
    tone = f"aevalsrc='0.5*sin(2*PI*1000*t)*gte(t,{start})*lt(t,{end})':s=48000:d={duration}"
    command = [
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
        f"color=c=0x101820:s=960x540:r=40:d={duration}",
        "-f", "lavfi", "-i", tone,
    ]
    if case["captions"]:
        visible = "+".join(f"gte(t,{a})*lt(t,{b})" for a, b in case["captions"])
        command += [
            "-i", str(PROJECT / "risk_caption.png"),
            "-filter_complex", f"[0:v][2:v]overlay=0:400:enable='{visible}'[v]",
            "-map", "[v]",
        ]
    else:
        command += ["-map", "0:v"]
    command += ["-map", "1:a", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(target)]
    result = run(command, target.parent)
    if result.returncode:
        raise RuntimeError(f"Could not generate {target.name}: {result.stderr.strip()}")


def cli(script, input_name, cwd):
    result = run([sys.executable, str(PROJECT / script), str(input_name)], cwd)
    return {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}


def run_checker(path, cwd):
    log = cli("ccn_check.py", path, cwd)
    stdout = log["stdout"]
    coverage = re.search(r"On-screen text covers ([\d.]+)%", stdout)
    verdict = "checker_error"
    if log["exit_code"] == 0 and all(check in stdout for check in CHECKS):
        if "Summary:Wording matches" in stdout:
            verdict = "pass"
        elif "Summary:Needs review" in stdout:
            verdict = "needs_review"
    actual = {"verdict": verdict, "coverage": float(coverage[1]) if coverage else None}
    return actual, log


def timing_report(case, estimates, source):
    labels = dict(zip(TIMING_KEYS[:2], case.get("audio", [])))
    if len(case.get("captions", [])) == 1:
        labels.update(zip(TIMING_KEYS[2:], case["captions"][0]))
    return {
        "source": source,
        "labeled_caption_intervals_s": case.get("captions"),
        "boundaries": {
            key: {
                "label_s": label,
                "actual_s": estimates.get(key),
                "absolute_error_s": (
                    round(abs(estimates[key] - label), 6) if estimates.get(key) is not None else None
                ),
            }
            for key, label in labels.items()
        },
    }


def evaluate(case, cases_by_id, caption, root):
    cwd = root / case["id"]
    cwd.mkdir()
    generated = cwd / "video_case.json"
    estimates = {}
    logs = {}
    kind = case.get("kind", "video")
    source = "scanner output"

    if kind == "json":
        estimates = dict(zip(TIMING_KEYS, case["audio"] + case["captions"][0]))
        fixture = cwd / "fixture.json"
        fixture.write_text(json.dumps({
            **estimates, "expected_text": caption, "observed_text": case.get("observed", caption),
        }), encoding="utf-8")
        actual, logs["checker"] = run_checker(fixture.name, cwd)
        source = "exact JSON inputs (no detection)"
    else:
        if kind == "stale":
            setup_clip = cwd / "setup.mkv"
            generate_clip(cases_by_id[case["setup"]], setup_clip)
            logs["setup_scan"] = cli("scan_caption.py", setup_clip.name, cwd)
            if logs["setup_scan"]["exit_code"] != 0 or not generated.is_file():
                raise RuntimeError(f"Stale-report setup scan failed: {logs['setup_scan']}")
            video = "missing.mp4"
        elif "video" in case:
            video = case["video"]
            shutil.copyfile(PROJECT / video, cwd / video)
        else:
            video = case["id"] + ".mkv"
            generate_clip(case, cwd / video)

        logs["scanner"] = cli("scan_caption.py", video, cwd)
        scan = logs["scanner"]
        if scan["exit_code"] != 0:
            actual = {
                "verdict": "scan_error",
                "message": scan["stderr"].strip(),
                "stale_report": generated.exists(),
            }
            detected = re.search(r"Detected narration: ([\d.]+)s to ([\d.]+)s", scan["stdout"])
            if detected:
                estimates.update(zip(TIMING_KEYS[:2], map(float, detected.groups())))
                source = "scanner stdout rounded to milliseconds"
        elif generated.is_file():
            estimates = json.loads(generated.read_text(encoding="utf-8"))
            actual, logs["checker"] = run_checker(generated.name, cwd)
            actual["observed_text"] = estimates["observed_text"]
        else:
            actual = {"verdict": "missing_scan_output"}

    expected = case["expected"]
    output = "\n".join(log["stdout"] + log["stderr"] for log in logs.values())
    passed = all(actual.get(key) == value for key, value in expected.items() if key != "message")
    passed &= expected.get("message", "") in output
    if actual["verdict"] == "scan_error":
        passed &= not actual["stale_report"] and logs["scanner"]["exit_code"] == 1
        passed &= "Traceback" not in actual["message"]

    return {
        "id": case["id"], "expected": expected, "actual": actual, "passed": passed,
        "false_pass": actual["verdict"] == "pass" and expected["verdict"] != "pass",
        "timing": timing_report(case, estimates, source), "logs": logs,
    }


def main():
    for tool in ("ffmpeg", "tesseract"):
        if shutil.which(tool) is None:
            raise SystemExit(f"Required tool not found on PATH: {tool}")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    cases = manifest["cases"]
    by_id = {case["id"]: case for case in cases}
    root = Path(tempfile.mkdtemp(prefix="ccn-golden-"))
    report = root / "golden_report.json"
    print(f"Evaluation report: {report}", flush=True)
    results = []
    for case in cases:
        try:
            result = evaluate(case, by_id, manifest["caption"], root)
        except (OSError, RuntimeError, ValueError) as error:
            result = {
                "id": case["id"], "expected": case["expected"],
                "actual": {"verdict": "evaluation_error", "message": str(error)},
                "passed": False, "false_pass": False,
            }
        results.append(result)
        status = "PASS" if result["passed"] else "FALSE PASS" if result["false_pass"] else "FAIL"
        print(f"{status} {result['id']} | expected {result['expected']} | actual {result['actual']}")

    passed = sum(result["passed"] for result in results)
    report.write_text(json.dumps({
        "passed": passed, "failed": len(results) - passed,
        "false_passes": sum(result["false_pass"] for result in results), "cases": results,
    }, indent=2) + "\n", encoding="utf-8")
    print(f"{passed}/{len(results)} passed")
    return int(passed != len(results))


if __name__ == "__main__":
    sys.exit(main())
