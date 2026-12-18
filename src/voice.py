"""
Expressive Text-to-Speech via Kokoro-ONNX (82M Apache 2.0, natural human storytelling)
with scenario-based emotion holding (pre/post tension pauses, voice blending, and
emotional DSP), plus edge-tts fallback for Hindi/Hinglish (Sheru Bhai).
"""
import asyncio
import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

import edge_tts
import numpy as np
import requests
import soundfile as sf

from . import config

TICKS_PER_SECOND = 10_000_000

KOKORO_MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx"
KOKORO_VOICES_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"

_KOKORO_INSTANCE = None

# Scenario-based emotion holding: voice blend, speed, pre/post silence holds (seconds)
EMOTION_HOLD_CONFIG = {
    "whisper": {
        "voice_a": "am_onyx", "voice_b": "bm_george", "mix": 0.60,
        "speed": 0.86, "pre_hold": 0.10, "post_hold": 0.35,
    },
    "tense": {
        "voice_a": "am_onyx", "voice_b": "am_adam", "mix": 0.75,
        "speed": 0.95, "pre_hold": 0.05, "post_hold": 0.25,
    },
    "intense": {
        "voice_a": "am_michael", "voice_b": "am_onyx", "mix": 0.70,
        "speed": 1.08, "pre_hold": 0.00, "post_hold": 0.10,
    },
    "shock": {
        "voice_a": "am_michael", "voice_b": "am_adam", "mix": 0.65,
        "speed": 1.02, "pre_hold": 0.26, "post_hold": 0.42,
    },
    "calm": {
        "voice_a": "bm_george", "voice_b": "am_onyx", "mix": 0.70,
        "speed": 0.97, "pre_hold": 0.04, "post_hold": 0.18,
    },
}

KOKORO_SPEAKER_MAP = {
    "protagonist": "am_adam",
    "antagonist": "bm_lewis",
    "mysterious": "af_heart",
}

# Fallback edge-tts presets (for Hindi/Hinglish Sheru Bhai or if Kokoro unavailable)
EMOTION_PRESETS = {
    "tense": {"rate": "+10%", "pitch": "-2Hz", "volume": "+0%"},
    "whisper": {"rate": "-6%", "pitch": "-5Hz", "volume": "-12%"},
    "intense": {"rate": "+14%", "pitch": "+4Hz", "volume": "+8%"},
    "calm": {"rate": "+2%", "pitch": "+0Hz", "volume": "+0%"},
    "shock": {"rate": "+12%", "pitch": "+6Hz", "volume": "+12%"},
}

SPEAKER_TONE_OVERRIDES = {
    "sheru": {"rate": "-5%", "pitch": "-16Hz", "volume": "+8%"},
    "opponent": {"rate": "+6%", "pitch": "+2Hz", "volume": "+4%"},
}

EMOTION_DSP_FILTERS = {
    "whisper": "highpass=f=120,aecho=0.6:0.5:22:0.20,volume=0.92",
    "intense": "equalizer=f=3000:t=q:w=1.5:g=3.5,equalizer=f=110:t=q:w=1.2:g=3,acompressor=threshold=-16dB:ratio=3",
    "shock": "equalizer=f=3200:t=q:w=1.5:g=4,equalizer=f=105:t=q:w=1.2:g=4,aecho=0.7:0.6:30:0.18,acompressor=threshold=-15dB:ratio=3.5",
    "tense": "highpass=f=85,equalizer=f=210:t=q:w=1.2:g=2",
    "calm": "highpass=f=80",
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


def _get_kokoro():
    global _KOKORO_INSTANCE
    if _KOKORO_INSTANCE is not None:
        return _KOKORO_INSTANCE

    from kokoro_onnx import Kokoro
    mdir = config.DATA_DIR / "tts_models"
    mdir.mkdir(parents=True, exist_ok=True)
    model_path = mdir / "kokoro-v1.0.int8.onnx"
    voices_path = mdir / "voices-v1.0.bin"

    for dest, url in [(model_path, KOKORO_MODEL_URL), (voices_path, KOKORO_VOICES_URL)]:
        if not dest.exists() or dest.stat().st_size < 1_000_000:
            print(f"      (downloading {dest.name} for natural Kokoro narration...)")
            r = requests.get(url, stream=True, timeout=90)
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=131072):
                    if chunk:
                        f.write(chunk)

    _KOKORO_INSTANCE = Kokoro(str(model_path), str(voices_path))
    return _KOKORO_INSTANCE


def _estimate_word_timings(text: str, speech_dur: float, pre_hold: float) -> List[WordTiming]:
    """Distributes word timings proportionally across Kokoro speech audio."""
    words = [w for w in text.split() if w.strip()]
    if not words:
        return []
    weights = []
    for w in words:
        base = max(2, len(re.sub(r"[^A-Za-z0-9]", "", w)))
        if w.endswith((".", "!", "?", "...")):
            base += 4
        elif w.endswith((",", ";", ":", "—")):
            base += 2
        weights.append(float(base))
    total_w = sum(weights) or 1.0

    out: List[WordTiming] = []
    cursor = pre_hold
    for w, wt in zip(words, weights):
        dur = max(0.08, speech_dur * (wt / total_w))
        out.append(WordTiming(text=w, start=cursor, duration=dur))
        cursor += dur
    return out


def _synthesize_kokoro_beat(
    text: str,
    raw_wav_path: Path,
    emotion: str,
    speaker: str,
    emotions_on: bool,
    dialogue_on: bool,
) -> tuple[List[WordTiming], float, float]:
    kokoro = _get_kokoro()
    cfg = EMOTION_HOLD_CONFIG.get(emotion, EMOTION_HOLD_CONFIG["calm"])

    if dialogue_on and speaker in KOKORO_SPEAKER_MAP:
        voice_spec = KOKORO_SPEAKER_MAP[speaker]
    elif emotions_on:
        va = kokoro.get_voice_style(cfg["voice_a"])
        vb = kokoro.get_voice_style(cfg["voice_b"])
        m = cfg["mix"]
        voice_spec = va * m + vb * (1.0 - m)
    else:
        voice_spec = "am_onyx"

    speed = cfg["speed"] if emotions_on else 1.0
    pre_hold = cfg["pre_hold"] if emotions_on else 0.0
    post_hold = cfg["post_hold"] if emotions_on else 0.08

    samples, sr = kokoro.create(text, voice=voice_spec, speed=speed, lang="en-us")
    samples = np.asarray(samples, dtype=np.float32)
    speech_dur = len(samples) / float(sr)

    # Pad scenario-based emotion holding silence cleanly before & after speech
    pre_pad = np.zeros(int(pre_hold * sr), dtype=np.float32)
    post_pad = np.zeros(int(post_hold * sr), dtype=np.float32)
    padded = np.concatenate([pre_pad, samples, post_pad])
    sf.write(str(raw_wav_path), padded, sr)

    timings = _estimate_word_timings(text, speech_dur, pre_hold)
    return timings, pre_hold, post_hold


async def _synthesize_segment(
    text: str,
    audio_path: Path,
    voice_name: str,
    rate: str,
    pitch: str,
    volume: str = "+0%",
) -> List[WordTiming]:
    communicate = edge_tts.Communicate(
        text,
        voice_name,
        rate=rate,
        pitch=pitch,
        volume=volume,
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
    timings, _ = synthesize_beats_detailed(
        [{"text": text, "emotion": "tense", "speaker": "narrator"}],
        audio_path,
        narrator_voice=voice_name,
    )
    return timings


def _apply_emotion_dsp(raw_path: Path, out_path: Path, emotion: str, speaker: str) -> None:
    """Applies per-beat emotional EQ/reverb/compression via FFmpeg."""
    if speaker == "sheru":
        af = "equalizer=f=95:t=q:w=1.2:g=5,aecho=0.8:0.7:35:0.16,acompressor=threshold=-16dB:ratio=3"
    else:
        af = EMOTION_DSP_FILTERS.get(emotion, "highpass=f=80")
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(raw_path), "-af", af, "-c:a", "libmp3lame", "-q:a", "2", str(out_path)],
        capture_output=True, text=True, check=True,
    )


def synthesize_beats_detailed(
    beats: Iterable,
    audio_path: Path,
    narrator_voice: Optional[str] = None,
    use_emotions: Optional[bool] = None,
    use_dialogue_voices: Optional[bool] = None,
) -> tuple[List[WordTiming], List[dict]]:
    """Synthesizes a sequence of StoryBeat objects (or dicts) using Kokoro-ONNX
    with scenario-based emotion holding (or edge-tts for Hindi/Hinglish),
    and returns (word_timings, beat_meta)."""
    beats_list = list(beats)
    if not beats_list:
        raise ValueError("Cannot synthesize empty beats list")

    emotions_on = config.ENABLE_VOICE_EMOTIONS if use_emotions is None else use_emotions
    dialogue_on = config.ENABLE_DIALOGUE_VOICES if use_dialogue_voices is None else use_dialogue_voices
    base_narrator = narrator_voice or config.TTS_VOICE
    use_edge_only = base_narrator.startswith("hi-IN") or base_narrator.startswith("en-IN")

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

            seg_path = tmp_dir / f"seg_{idx:02d}.mp3"
            seg_timings = None

            if not use_edge_only and speaker not in ("sheru", "opponent"):
                try:
                    raw_wav = tmp_dir / f"raw_{idx:02d}.wav"
                    seg_timings, _, _ = _synthesize_kokoro_beat(
                        text, raw_wav, emotion, speaker, emotions_on, dialogue_on
                    )
                    if emotions_on:
                        _apply_emotion_dsp(raw_wav, seg_path, emotion, speaker)
                    else:
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(raw_wav), "-c:a", "libmp3lame", "-q:a", "2", str(seg_path)],
                            capture_output=True, text=True, check=True,
                        )
                except Exception as exc:
                    print(f"      (Kokoro fallback to edge-tts on beat {idx + 1}: {exc})")
                    seg_timings = None

            if seg_timings is None:
                voice_name = (
                    config.DIALOGUE_VOICE_MAP.get(speaker, base_narrator)
                    if (dialogue_on and speaker != "narrator")
                    else base_narrator
                )
                preset = EMOTION_PRESETS.get(emotion, EMOTION_PRESETS["calm"])
                if dialogue_on and speaker in SPEAKER_TONE_OVERRIDES:
                    override = SPEAKER_TONE_OVERRIDES[speaker]
                    rate, pitch, volume = override["rate"], override["pitch"], override["volume"]
                else:
                    rate = preset["rate"] if emotions_on else config.TTS_RATE
                    pitch = preset["pitch"] if emotions_on else "+0Hz"
                    volume = preset["volume"] if emotions_on else "+0%"

                raw_seg_path = tmp_dir / f"raw_{idx:02d}.mp3"
                for tts_attempt in range(4):
                    try:
                        seg_timings = asyncio.run(
                            _synthesize_segment(text, raw_seg_path, voice_name, rate, pitch, volume)
                        )
                        break
                    except Exception as exc:
                        if tts_attempt == 3:
                            raise
                        wait = [3, 6, 12][tts_attempt]
                        print(f"      (edge-tts transient error on beat {idx + 1}: {exc} — retrying in {wait}s)")
                        time.sleep(wait)
                if emotions_on:
                    _apply_emotion_dsp(raw_seg_path, seg_path, emotion, speaker)
                else:
                    seg_path = raw_seg_path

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
                "start": cumulative_offset,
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

    # Lock Short narration duration cleanly inside 29.0s - 31.0s (30s ± 1s)
    min_sec = getattr(config, "TARGET_SHORT_MIN_SEC", 29.0)
    max_sec = getattr(config, "TARGET_SHORT_MAX_SEC", 31.0)
    cur_dur = _probe_duration(audio_path)
    if cur_dur > max_sec:
        factor = min(1.35, cur_dur / 30.0)
        tmp_fit = audio_path.with_suffix(".fit.mp3")
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(audio_path), "-af", f"atempo={factor:.4f}", "-c:a", "libmp3lame", "-q:a", "2", str(tmp_fit)],
            capture_output=True, text=True, check=True,
        )
        tmp_fit.replace(audio_path)
        for wt in all_timings:
            wt.start /= factor
            wt.duration /= factor
        for bm in beat_meta:
            bm["start"] /= factor
            bm["duration"] /= factor
    elif cur_dur < min_sec:
        # Gently slow down up to 0.88x, then pad any remaining gap as cliffhanger hold
        factor = max(0.88, cur_dur / 29.5)
        tmp_fit = audio_path.with_suffix(".fit.mp3")
        af = f"atempo={factor:.4f},apad=whole_dur=29.5"
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(audio_path), "-af", af, "-t", "29.5", "-c:a", "libmp3lame", "-q:a", "2", str(tmp_fit)],
            capture_output=True, text=True, check=True,
        )
        tmp_fit.replace(audio_path)
        for wt in all_timings:
            wt.start /= factor
            wt.duration /= factor
        for bm in beat_meta:
            bm["start"] /= factor
            bm["duration"] /= factor
        new_dur = _probe_duration(audio_path)
        if beat_meta and new_dur > (beat_meta[-1]["start"] + beat_meta[-1]["duration"]):
            beat_meta[-1]["duration"] = new_dur - beat_meta[-1]["start"]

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
