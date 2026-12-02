def calculate_coverage(narration_windows,caption_start,caption_end):
    total_duration = 0
    total_overlap = 0

    for start, end in narration_windows:
        total_duration += end - start

        overlap_start = max(start,caption_start)
        overlap_end = min(end,caption_end)
        total_overlap += max(0,overlap_end - overlap_start)

    if total_duration <= 0:
        raise ValueError("Total narration duration must be positive.")

    return (total_overlap /total_duration) * 100
narration_windows =[
    (12.0,14.0),
    (16.0,18.0),
]

coverage = calculate_coverage(narration_windows, 12.0,17.0)
print(f"Total narration coverage: {coverage:.1f}%")

assert calculate_coverage(narration_windows, 12.0,18.0) == 100.0
assert calculate_coverage(narration_windows,12.0,17.0) == 75.0
assert calculate_coverage(narration_windows,20.0,22.0) == 0.0

print("All 3 coverage tests passed.")