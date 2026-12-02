import copy
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    project = Path(__file__).resolve().parent

    transcript = json.loads(
        (project / "late_text_test.transcript.json").read_text(
            encoding="utf-8"
        )
    )
    case_path = project / "late_case.json"

    tests = []

    missing = copy.deepcopy(transcript)
    missing["segments"] = []
    tests.append((
        "missing phrase",
        missing,
        "Expected exactly one matching speech segment",
    ))

    repeated = copy.deepcopy(transcript)
    repeated["segments"].append(
        copy.deepcopy(repeated["segments"][0])
    )
    tests.append((
        "repeated phrase",
        repeated,
        "Expected exactly one matching speech segment",
    ))

    invalid = copy.deepcopy(transcript)
    invalid["segments"][0]["start_sec"] = -1
    tests.append((
        "negative timestamp",
        invalid,
        "Invalid speech timestamp",
    ))

    reversed_time = copy.deepcopy(transcript)
    segment = reversed_time["segments"][0]
    segment["end_sec"] = segment["start_sec"]
    tests.append((
        "zero-duration speech",
        reversed_time,
        "Speech must end after it starts",
    ))

    with TemporaryDirectory(prefix="ccn-speech-tests-") as folder:
        for index, (name, changed, expected_error) in enumerate(tests):
            path = Path(folder) / f"transcript_{index}.json"
            path.write_text(
                json.dumps(changed, allow_nan=False),
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(project / "compare_speech_caption.py"),
                    str(path),
                    str(case_path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )

            if (
                result.returncode == 0
                or expected_error not in result.stderr
            ):
                raise AssertionError(
                    f"{name}: unexpected result.\n"
                    f"{result.stdout}\n{result.stderr}"
                )

            print(f"PASS: {name} rejected.")

    print("All 4 speech-comparison rejection tests passed.")


if __name__ == "__main__":
    main()