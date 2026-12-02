import math


def extract_sound_windows(events,duration):
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Video duration must be positive and finite")

    windows = []
    sound_start = 0.0
    previous_time = 0.0
    in_silence = False

    for event,timestamp in events:
        timestamp = float(timestamp)

        if not math.isfinite(timestamp):
            raise ValueError("Event timestamps must be finite.")
        if (
            event == "end"
            and in_silence
            and duration < timestamp <= duration + 0.05
        ):
            timestamp = duration
        if timestamp < previous_time or timestamp > duration:
            raise ValueError(
                "Events timestamps must be ordered and within the video."
            )
        if event == "start":
            if in_silence:
                raise ValueError("Silence started twice without ending.")

            if timestamp > sound_start:
                windows.append((sound_start,timestamp))
            in_silence = True
        elif event == "end":
            if not in_silence:
                raise ValueError("Silence ended without starting.")
            sound_start = timestamp
            in_silence = False
        else:
            raise ValueError(f"Unknown silence event:{event}")
        previous_time = timestamp
    if not in_silence and sound_start < duration:
        windows.append((sound_start,duration))
    return windows

if __name__ == "__main__":
    #Sound begins at the beginning of the video.
    assert extract_sound_windows(
        [("start","2"),("end","5")],5
    ) == [(0.0,2.0)]

    # Sound continues through the end of the video
    assert extract_sound_windows(
        [("start","0"),("end","2")],5
    ) == [(2.0,5)]

    # no detected silence: the full video is audible.
    assert extract_sound_windows([],5) == [(0.0,5)]
    # The entire video is silent.
    assert extract_sound_windows(
        [("start","0"),('end','5')],5
    ) == []
    # Two separate sound windows.
    assert extract_sound_windows(
        [
            ("start","0"),
            ("end","12"),
            ("start","14"),
            ("end","16"),
            ('start','18'),
            ("end","25"),
        ],
        25,
    ) == [(12.0,14.0),(16.0,18.0)]

    print("All 5 sound-window tests passed.")
    
