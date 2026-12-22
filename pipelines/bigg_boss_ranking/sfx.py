"""
Royalty-free synthesized comedic SFX pack + ultra-short Hinglish reaction VO
generator (via edge-tts hi-IN-MadhurNeural) for Bigg Boss Ranking Shorts.
Zero downloads, zero copyright claims.
"""
import asyncio
import subprocess
from pathlib import Path
from typing import Dict

import numpy as np
import soundfile as sf

from src import config

SR = 48000
SFX_DIR = config.DATA_DIR / "sfx"


def _write_wav(path: Path, samples: np.ndarray) -> Path:
    samples = np.asarray(samples, dtype=np.float32)
    peak = float(np.max(np.abs(samples))) if samples.size else 1.0
    if peak > 0.95:
        samples = samples * (0.92 / peak)
    sf.write(str(path), samples, SR, subtype="PCM_16")
    return path


def ensure_sfx_pack(out_dir: Path = SFX_DIR) -> Dict[str, Path]:
    """Synthesizes 4 crisp, royalty-free comedic SFX WAV files if missing."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "boom": out_dir / "vine_boom.wav",
        "pop": out_dir / "pop_ding.wav",
        "whoosh": out_dir / "whoosh.wav",
        "scratch": out_dir / "record_scratch.wav",
    }

    if not paths["boom"].exists():
        dur = 0.55
        t = np.linspace(0, dur, int(SR * dur), endpoint=False)
        freq = 92.0 * np.exp(-3.2 * t) + 34.0
        phase = 2 * np.pi * np.cumsum(freq) / SR
        env = np.exp(-5.0 * t) * np.minimum(1.0, t / 0.008)
        boom = np.tanh(1.8 * np.sin(phase) * env) * 0.92
        _write_wav(paths["boom"], boom)

    if not paths["pop"].exists():
        dur = 0.24
        t = np.linspace(0, dur, int(SR * dur), endpoint=False)
        freq = 520.0 + 480.0 * (t / dur)
        phase = 2 * np.pi * np.cumsum(freq) / SR
        env = np.exp(-16.0 * t) * np.minimum(1.0, t / 0.005)
        pop = (np.sin(phase) + 0.35 * np.sin(2.0 * phase)) * env * 0.68
        _write_wav(paths["pop"], pop)

    if not paths["whoosh"].exists():
        rng = np.random.default_rng(42)
        dur = 0.26
        n = int(SR * dur)
        t = np.linspace(0, dur, n, endpoint=False)
        noise = rng.standard_normal(n).astype(np.float32)
        # Moving-average low-pass sweep blended with bell envelope
        kernel = np.ones(18, dtype=np.float32) / 18.0
        filtered = np.convolve(noise, kernel, mode="same")
        env = np.sin(np.pi * t / dur) ** 1.4
        _write_wav(paths["whoosh"], filtered * env * 0.85)

    if not paths["scratch"].exists():
        rng = np.random.default_rng(7)
        dur = 0.32
        t = np.linspace(0, dur, int(SR * dur), endpoint=False)
        freq = 420.0 + 750.0 * np.sin(2 * np.pi * 11.0 * t) * np.exp(-2.8 * t)
        phase = 2 * np.pi * np.cumsum(freq) / SR
        env = np.sin(np.pi * t / dur) ** 0.7
        scratch = (0.7 * np.sin(phase) + 0.25 * rng.standard_normal(t.size)) * env * 0.65
        _write_wav(paths["scratch"], scratch)

    return paths


def get_laugh_pack(laughs_dir: Path = SFX_DIR / "laughs") -> Dict[str, Path]:
    """Returns downloaded royalty-free real human laughing reaction WAVs."""
    return {
        "crowd": laughs_dir / "crowd_laugh.wav",
        "teens": laughs_dir / "teens_laugh.wav",
        "hilarious": laughs_dir / "hilarious_laugh.wav",
        "guys": laughs_dir / "guys_laugh.wav",
        "big_crowd": laughs_dir / "big_crowd.wav",
    }


async def _synth_edge_vo(text: str, out_mp3: Path, voice: str, rate: str) -> None:
    import edge_tts
    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch="+4Hz")
    await comm.save(str(out_mp3))


def make_short_reaction_vo(
    text: str,
    out_wav: Path,
    voice: str = "hi-IN-MadhurNeural",
    rate: str = "+18%",
    max_sec: float = 1.35,
) -> Path:
    """Synthesizes an ultra-short punchy Hinglish reaction roast trimmed tightly
    to fit inside a short freeze-frame beat (<= max_sec)."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp3 = out_wav.with_suffix(".mp3")
    asyncio.run(_synth_edge_vo(text=text, out_mp3=tmp_mp3, voice=voice, rate=rate))

    # Trim leading/trailing silence, cap duration, resample to 48kHz stereo WAV
    af = (
        "silenceremove=start_periods=1:start_threshold=-40dB:start_silence=0.02,"
        "areverse,silenceremove=start_periods=1:start_threshold=-40dB:start_silence=0.04,areverse,"
        f"atrim=0:{max_sec:.2f},equalizer=f=3000:t=q:w=1.4:g=3,acompressor=threshold=-16dB:ratio=3"
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(tmp_mp3),
            "-af", af,
            "-ar", str(SR), "-ac", "2",
            str(out_wav),
        ],
        check=True,
        capture_output=True,
    )
    try:
        tmp_mp3.unlink(missing_ok=True)
    except Exception:
        pass
    return out_wav
