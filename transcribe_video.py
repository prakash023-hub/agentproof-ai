import sys
import hashlib
import json
import subprocess
import numpy as np
from pathlib import Path
from faster_whisper import WhisperModel

def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter ( lambda:handle.read(1024 * 1024),b""):
            digest.update(chunk)
    return digest.hexdigest()
def main():
    if len(sys.argv) != 2:
        raise SystemExit(
            "Usage: python transcribe_video.py VIDEO"
        )
    video = Path(sys.argv[1])

    if not video.is_file():
        raise SystemExit(f"Video not found: {video}")
    source_hash = file_sha256(video)
    print("Loading speech model...")
    model = WhisperModel(
        "base.en",
        device="cpu",
        compute_type="int8",
    )
    print("Decoding audio with FFmpeg...")
    decoded = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin",
            "-i", str(video),
            "-map", "0:a:0",
            "-ac", "1",
            "-ar", "16000",
            "-f", "f32le",
            "-",
        ],
        capture_output=True,
        check=True,
        timeout=120,
    )

    audio = np.frombuffer(decoded.stdout, dtype="<f4").copy()

    if audio.size == 0:
        raise SystemExit("No audio samples were decoded.")
    segments, info = model.transcribe(
        audio,
        language="en",
        beam_size=5,
        word_timestamps=True,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    found_speech = False
    transcript_segments = []
    for segment in segments:
        found_speech = True
        transcript_segments.append({
            "start_sec": segment.start,
            "end_sec": segment.end,
            "text": segment.text.strip(),
            "words":[
                {
                    "start_sec": word.start,
                    "end_sec": word.end,
                    "text": word.word.strip(),
                    "probability": word.probability
                }
                for word in segment.words or []
            ],
        })
        print(
            f"{segment.start:.3f}s to {segment.end:.3f}s:"
            f"{segment.text.strip()}"
        )
        for word in segment.words or []:
            print(
                f" {word.start:.3f}s to {word.end:.3f}s: "
                f"{word.word.strip()}"
            )
    output_path = video.with_name(video.stem + ".transcript.json")

    if file_sha256(video) != source_hash:
        raise SystemExit("Source video changed during transcription.")
    report = {
        "schema_version": "1.0",
        "source_video": str(video.resolve()),
        "model": "base.en",
        "language": info.language,
        "timing_method":"Whisper estimated word timestamps",
        "review_status": "unreviewed",
        "segments": transcript_segments,
        "source_sha256": source_hash,
    }
    with output_path.open("x", encoding="utf-8") as handle:
        json.dump(report,handle,indent=2,allow_nan=False)

    print(f"Transcript saved :{output_path}")
    if not found_speech:
        print("No speech was detected.")

if __name__ == "__main__":
    main()