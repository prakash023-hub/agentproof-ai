import json
import sys
from pathlib import Path

from caption_text import normalize_text
from case_validation import validate_case
if len(sys.argv) > 1:
    case_path = Path(sys.argv[1])
else:
    case_path = Path(__file__).with_name("sample.json")

try:
    case = json.loads(case_path.read_text(encoding="utf-8"))
except FileNotFoundError:
    raise SystemExit(f"Case file not found:{case_path}")
except json.JSONDecodeError as error:
    raise SystemExit (f"Invalid JSON in {case_path} on line {error.lineno}.")
try:
    validate_case(case)
except ValueError as error:
    raise SystemExit(f"Invalid case: {error}")
if 'narration_windows' in case:
    narration_windows = case["narration_windows"]
else:
    narration_windows = [
        [case["narration_start"],case["narration_end"]]
    ]
narration_start = narration_windows[0][0]
narration_end = narration_windows[-1][1]
text_start = case["text_start"]
text_end = case["text_end"]

if narration_end <= narration_start:
    raise SystemExit ("narraton must end after it starts.")

def calculate_overlap(narration_start,narration_end,text_start,text_end):
    overlap_start = max(narration_start,text_start)
    overlap_end = min(narration_end,text_end)
    return max(0,overlap_end - overlap_start)

def calculate_total_overlap(windows,text_start,text_end):
    total_duration = 0
    total_overlap = 0
    previous_end = None
    for start,end in windows:
        if start <0 or end <= start:
            raise ValueError("Each narration segment needs valid start and end times.")
        if previous_end is not None and start < previous_end:
            raise ValueError("Narration segments must be ordered and separate.")
        total_duration += end - start
        total_overlap += calculate_overlap(start,end,text_start,text_end)
        previous_end = end
    if total_duration <= 0:
        raise ValueError("At least one narration segment is required.")
    return total_overlap,total_duration
timing_known = text_start is not None and text_end is not None
if not timing_known:
    print("Caption coverage is unknown because the frame boundaries could not be established.")
else:
    if text_end <= text_start:
        raise SystemExit ("On-screen text must end after its starts.")

    start_delay = text_start -narration_start

    if start_delay > 0:
        print(f"On-screen text starts {start_delay:.3f} second late.")
    elif start_delay == 0:
        print("On-screen text starts at the same time as narration.")
    else:
        print(f"On-screen text starts {-start_delay:.3f} seconds before narration.")

    end_gap = narration_end - text_end

    if text_start >= narration_end:
        print("On-screen text appears after narration has finished.")
    elif end_gap > 0:
        print(f"On-screen text disappears {end_gap:.1f} seconds before narration ends.")
    else:
        print("On-screen text is visible through the end of narration.")

    overlap_seconds,narration_duration = calculate_total_overlap(
        narration_windows,text_start,text_end
    )
    print(
        f"Narration and on-screen text overlap for"
        f"{overlap_seconds:.3f} seconds."
    )

    coverage_percent = (overlap_seconds/narration_duration) * 100
    print(f"On-screen text covers { coverage_percent:.1f}% of narration")

expected_text = case["expected_text"]
observed_text = case["observed_text"]

def summary_status(expected,observed,overlap,duration):
    wording_matches = normalize_text(expected) == normalize_text(observed)
    full_coverage = overlap == duration

    if wording_matches and full_coverage:
        return "Wording matches and text covers the full narration."
    return "Needs review. Check wording and timing."

if timing_known:
    status = summary_status(expected_text, observed_text, overlap_seconds, narration_duration)
else:
    status = "Needs review. Caption timing is uncertain."
print(f"Summary:{status}")

assert summary_status("May cause dizziness","may cause dizziness",8,8).startswith(
    "Wording matches"
)
assert summary_status("May cause dizziness","may cause dizziness",3,8).startswith(
    "Needs review"
)
assert summary_status("May cause dizziness","May cause",8,8).startswith(
    "Needs review"
)

print("All 3 summary tests passed.")

assert calculate_overlap(12,20,15,18) == 3
assert calculate_overlap(12,20,12,20) == 8
assert calculate_overlap(12,20,21,24) == 0

print("All 3 timing tests passed.")

test_windows = [(12,14),(16,18)]

assert calculate_total_overlap(test_windows,12,17) == (3,4)
assert calculate_total_overlap (test_windows,12,18) == (4,4)
assert calculate_total_overlap(test_windows,20,22) == (0,4)

print("All 3 multiple-segment test passed.")
