import math

def validate_time(value,name):
    if isinstance(value,bool) or not isinstance(value,(int,float)):
        raise ValueError(f"{name} must be a number.")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or value < 0:
        raise ValueError(f"{name} must be finite and non-negative.")

def validate_case(case):
    if not isinstance(case,dict):
        raise ValueError("the case must be a JSON object.")
    #Check BOTH text fields before checking timing.
    for name in ("expected_text","observed_text"):
        if not isinstance(case.get(name),str):
            raise ValueError(f"{name} must be text.")
    if not case["expected_text"].strip():
        raise ValueError('expected_text must not be empty.')
    if "narration_windows" in case:
        windows = case["narration_windows"]
    else:
        windows = [[
            case.get("narration_start"),
            case.get("narration_end"),
        ]]
    if not isinstance(windows, list) or not windows:
        raise ValueError("At  least one narration window is required.")

    previous_end = None

    for index,window in enumerate(windows):
        if not isinstance(window,(list,tuple)) or len(window) != 2:
            raise ValueError(
                f"Narration window {index} needs two timestampls."
            )
        start, end = window
        validate_time(start,f"Narration window {index} start")
        validate_time(end, f"Narration window {index} end")

        if end <= start:
            raise ValueError(
                "Each narration window must end after it starts."
            )
        if previous_end is not None and start < previous_end:
            raise ValueError("Narration windows must be ordered and separate.")
        previous_end = end

    if "text_start" not in case or "text_end" not in case:
        raise ValueError("text_start and text_end are required.")
    start = case["text_start"]
    end = case["text_end"]

    # unknown caption timing is allowed after validating other fields.
    if start is None and end is None:
        return

    validate_time(start, "text_start")
    validate_time(end,"text_end")

    if end <= start:
        raise ValueError("Caption timing must end after it starts.")

    