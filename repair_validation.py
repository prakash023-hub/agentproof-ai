import json
import sys
from pathlib import Path

from case_validation import validate_time

def validate_repair_plan(plan,duration):
    validate_time(duration,"Video duration")

    if duration <= 0:
        raise ValueError("Video duration must be positive.")

    if not isinstance(plan,dict):
        raise ValueError("Repair plan must be a JSON object.")
    if plan.get("schema_version") != "1.0":
        raise ValueError("Unsupported schema version.")
    if plan.get("status") != "proposed":
        raise ValueError("This validator expects a proposed plan.")
    source = plan.get("source_video")
    if not isinstance(source,str) or not source.strip():
        raise ValueError("source_video must containa filename.")

    findings = plan.get("findings")
    repairs = plan.get("repairs")

    if not isinstance(findings,list) or not findings:
        raise ValueError("At least one finding is required.")
    if not isinstance(repairs,list) or not repairs:
        raise ValueError("At least one repair is required.")

    finding_ids = set()
    for finding in findings:
        if not isinstance(finding,dict):
            raise ValueError("Each finding must be an object.")

        finding_id = finding.get("id")

        if not isinstance(finding_id,str) or not finding_id.strip():
            raise ValueError("Each finding needs an ID.")
        if finding_id in finding_ids:
            raise ValueError("Finding IDs must be unique.")
        finding_ids.add(finding_id)

    repair_ids = set()

    for repair in repairs:
        if not isinstance(repair,dict):
            raise ValueError("Each repair must be an object.")

        repair_id = repair.get("id")

        if not isinstance(repair_id,str) or not repair_id.strip():
            raise ValueError("Each repair needs an ID.")
        if repair_id in repair_ids:
            raise ValueError("Repair IDs must be unique.")

        repair_ids.add(repair_id)

        finding_id = repair.get("finding_id")
        if not isinstance(finding_id,str) or finding_id not in finding_ids:
            raise ValueError("Repair must reference an existing finding.")
        if repair.get("operation") != "add_caption_overlay":
            raise ValueError("Unsupported repair operation.")
        start = repair.get("start_sec")
        end = repair.get("end_sec")

        validate_time(start, "Repair start")
        validate_time(end, "Repair end")

        if end <= start or end > duration:
            raise ValueError("Repair timing must fit inside the video.")
        text = repair.get("text")
        if not isinstance(text,str) or not text.strip():
            raise ValueError("Caption text must not be empty.")
        if repair.get("placement") != "bottom":
            raise ValueError("Unsupported caption placement.")
        if repair.get("style") != "white_on_black":
            raise ValueError("Unsupported caption style.")

def main():
    if len(sys.argv) != 3:
        raise SystemExit(
            "Usage: python3 repair_validation.py PLAn.json DURATION_SECONDS"
        )
    try:
        plan = json.loads(
            Path(sys.argv[1]).read_text(encoding="utf-8")
        )
        duration = float(sys.argv[2])
        validate_repair_plan(plan,duration)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Invalid repair plan: {error}")

    print("Repair plan is valid. No video was changed.")

if __name__ == "__main__":
    main()
