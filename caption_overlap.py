from case_validation import validate_time


def find_caption_overlaps(captions):
    ordered = []

    for index, caption in enumerate(captions):
        start = caption["start_sec"]
        end = caption["end_sec"]

        validate_time(start, "Caption start")
        validate_time(end, "Caption end")

        if end <= start:
            raise ValueError("Caption must end after it starts.")

        ordered.append((start, end, index))

    ordered.sort()
    overlaps = []

    for position, (start, end, index) in enumerate(ordered):
        for other_start, other_end, other_index in ordered[position + 1:]:
            if other_start >= end:
                break

            overlaps.append({
                "caption_indexes": [index, other_index],
                "start_sec": other_start,
                "end_sec": min(end, other_end),
            })

    return overlaps


if __name__ == "__main__":
    assert find_caption_overlaps([
        {"start_sec": 12, "end_sec": 14},
        {"start_sec": 14, "end_sec": 16},
    ]) == []

    assert find_caption_overlaps([
        {"start_sec": 12, "end_sec": 15},
        {"start_sec": 14, "end_sec": 16},
    ]) == [{
        "caption_indexes": [0, 1],
        "start_sec": 14,
        "end_sec": 15,
    }]

    assert len(find_caption_overlaps([
        {"start_sec": 10, "end_sec": 20},
        {"start_sec": 12, "end_sec": 14},
        {"start_sec": 16, "end_sec": 18},
    ])) == 2

    print("All 3 caption-overlap tests passed.")