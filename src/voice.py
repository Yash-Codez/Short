"""
Text-to-speech via edge-tts with emotion-aware pacing/pitch, character
dialogue voice switching, and exact word-level timestamps for captions.
"""
import asyncio
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

import edge_tts

from . import config

TICKS_PER_SECOND = 10_000_000  # edge-tts reports offset/duration in 100ns ticks

EMOTION_PRESETS = {
    "tense": {"rate": "+10%", "pitch": "-2Hz"},
    "whisper": {"rate": "-4%", "pitch": "-5Hz"},
    "intense": {"rate": "+14%", "pitch": "+4Hz"},
    "calm": {"rate": "+2%", "pitch": "+0Hz"},
    "shock": {"rate": "+12%", "pitch": "+6Hz"},
}

SPEAKER_TONE_OVERRIDES = {
    "sheru": {"rate": "-5%", "pitch": "-16Hz"},
    "opponent": {"rate": "+6%", "pitch": "+2Hz"},
}


@dataclass
class WordTiming:
    text: str
    start: float     # seconds
    duration: float  # seconds


def _probe_duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(json.loads(result.stdout)["format"]["duration"])


async def _synthesize_segment(
    text: str,
    audio_path: Path,
    voice_name: str,
    rate: str,
    pitch: str,
) -> List[WordTiming]:
    communicate = edge_tts.Communicate(
        text,
        voice_name,
        rate=rate,
        pitch=pitch,
        boundary="WordBoundary",
    )

    word_timings: List[WordTiming] = []
    with open(audio_path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                word_timings.append(
                    WordTiming(
                        text=chunk["text"],
                        start=chunk["offset"] / TICKS_PER_SECOND,
                        duration=chunk["duration"] / TICKS_PER_SECOND,
                    )
                )

    if not word_timings:
        raise RuntimeError(
            f"edge-tts returned no WordBoundary events for voice '{voice_name}'."
        )
    return word_timings


def synthesize(
    text: str,
    audio_path: Path,
    voice_name: Optional[str] = None,
    rate: Optional[str] = None,
    pitch: str = "+0Hz",
) -> List[WordTiming]:
    """Synthesizes a single narration string to audio_path and returns word timings."""
    return asyncio.run(
        _synthesize_segment(
            text,
            audio_path,
            voice_name or config.TTS_VOICE,
            rate or config.TTS_RATE,
            pitch,
        )
    )


def synthesize_beats_detailed(
    beats: Iterable,
    audio_path: Path,
    narrator_voice: Optional[str] = None,
    use_emotions: Optional[bool] = None,
    use_dialogue_voices: Optional[bool] = None,
) -> tuple[List[WordTiming], List[dict]]:
    """Synthesizes a sequence of StoryBeat objects (or dicts) with per-beat
    emotion presets and dialogue voice switching, concatenates them cleanly,
    and returns (word_timings, beat_meta) where each beat_meta entry holds
    duration, emotion, and speaker for beat-synced scene cuts."""
    beats_list = list(beats)
    if not beats_list:
        raise ValueError("Cannot synthesize empty beats list")

    emotions_on = config.ENABLE_VOICE_EMOTIONS if use_emotions is None else use_emotions
    dialogue_on = config.ENABLE_DIALOGUE_VOICES if use_dialogue_voices is None else use_dialogue_voices
    base_narrator = narrator_voice or config.TTS_VOICE

    all_timings: List[WordTiming] = []
    beat_meta: List[dict] = []

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp_dir = Path(tmp_str)
        seg_paths: List[Path] = []
        cumulative_offset = 0.0

        for idx, beat in enumerate(beats_list):
            text = (beat.get("text") if isinstance(beat, dict) else beat.text).strip()
            if not text:
                continue
            emotion = (beat.get("emotion") if isinstance(beat, dict) else beat.emotion) or "calm"
            speaker = (beat.get("speaker") if isinstance(beat, dict) else beat.speaker) or "narrator"

            if dialogue_on and speaker != "narrator":
                voice_name = config.DIALOGUE_VOICE_MAP.get(speaker, base_narrator)
            else:
                voice_name = base_narrator

            preset = EMOTION_PRESETS.get(emotion, EMOTION_PRESETS["calm"])
            if dialogue_on and speaker in SPEAKER_TONE_OVERRIDES:
                override = SPEAKER_TONE_OVERRIDES[speaker]
                rate = override["rate"]
                pitch = override["pitch"]
            else:
                rate = preset["rate"] if emotions_on else config.TTS_RATE
                pitch = preset["pitch"] if emotions_on else "+0Hz"

            seg_path = tmp_dir / f"seg_{idx:02d}.mp3"
            seg_timings = asyncio.run(
                _synthesize_segment(text, seg_path, voice_name, rate, pitch)
            )
            seg_duration = _probe_duration(seg_path)

            for wt in seg_timings:
                all_timings.append(
                    WordTiming(
                        text=wt.text,
                        start=wt.start + cumulative_offset,
                        duration=wt.duration,
                    )
                )

            seg_paths.append(seg_path)
            beat_meta.append({
                "duration": seg_duration,
                "emotion": emotion,
                "speaker": speaker,
            })
            cumulative_offset += seg_duration

        if len(seg_paths) == 1:
            audio_path.write_bytes(seg_paths[0].read_bytes())
        else:
            concat_file = tmp_dir / "concat.txt"
            concat_file.write_text(
                "\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_paths),
                encoding="utf-8",
            )
            subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                    "-i", str(concat_file),
                    "-c:a", "libmp3lame", "-q:a", "2",
                    str(audio_path),
                ],
                capture_output=True, text=True, check=True,
            )

    return all_timings, beat_meta


def synthesize_beats(
    beats: Iterable,
    audio_path: Path,
    narrator_voice: Optional[str] = None,
    use_emotions: Optional[bool] = None,
    use_dialogue_voices: Optional[bool] = None,
) -> List[WordTiming]:
    """Backward-compatible wrapper returning only WordTiming objects."""
    timings, _ = synthesize_beats_detailed(
        beats,
        audio_path,
        narrator_voice=narrator_voice,
        use_emotions=use_emotions,
        use_dialogue_voices=use_dialogue_voices,
    )
    return timings


if __name__ == "__main__":
    timings = synthesize("This is a short test of the voice pipeline.", Path("test_audio.mp3"))
    print(f"{len(timings)} words, ends at {timings[-1].start + timings[-1].duration:.2f}s")
