"""
Offline expressive/paralinguistic TTS powered by flockspeech (Goldfinch 44MB ONNX).
Supports native inline emotion tags: [laugh], [sigh], [breath] on plain CPU with
zero GPU/PyTorch overhead — designed to leave EC2/Hermes untouched.
"""
import subprocess
from pathlib import Path
from typing import Dict

from src import config

SR = 48000
_GOLDFINCH = None

# Maps Bigg Boss / Shorts emotion labels to crisp English paralinguistic tags
# (Goldfinch is US-English; avoid Hindi words for clean pronunciation)
EMOTION_TAG_MAP: Dict[str, str] = {
    "ROAST":     "[laugh] No way, that was brutal!",
    "DRAMA":     "[breath] Oh my god, that was wild!",
    "CUTE":      "[laugh] Okay, that was adorable!",
    "RIZZ":      "[laugh] Smooth operator, bro!",
    "LEGENDARY": "[laugh] Straight up legendary!",
    "SHOCK":     "[breath] Wait, what just happened?",
    "AWKWARD":   "[sigh] Bro, that was awkward.",
}


def _get_goldfinch():
    global _GOLDFINCH
    if _GOLDFINCH is None:
        from flockspeech import Goldfinch
        _GOLDFINCH = Goldfinch()
    return _GOLDFINCH


def synth_emotional_line(
    text: str,
    out_wav: Path,
    emotion: str = "ROAST",
    max_sec: float = 2.6,
) -> Path:
    """Synthesizes an expressive paralinguistic English reaction line via
    flockspeech Goldfinch ONNX, trims dead silence, and normalizes to 48kHz stereo WAV.
    If text has no inline [laugh]/[sigh]/[breath] tag, automatically prepends one
    matching the emotion."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    clean_text = (text or "").strip()
    if not clean_text:
        clean_text = EMOTION_TAG_MAP.get(emotion.upper(), "[laugh] No way!")
    elif not any(tag in clean_text.lower() for tag in ("[laugh]", "[sigh]", "[breath]")):
        prefix = {
            "ROAST": "[laugh] ",
            "CUTE": "[laugh] ",
            "RIZZ": "[laugh] ",
            "LEGENDARY": "[laugh] ",
            "DRAMA": "[breath] ",
            "SHOCK": "[breath] ",
            "AWKWARD": "[sigh] ",
        }.get(emotion.upper(), "[laugh] ")
        clean_text = prefix + clean_text

    tmp_wav = out_wav.with_suffix(".raw.wav")
    model = _get_goldfinch()
    model.save(clean_text, str(tmp_wav))

    af = (
        "silenceremove=start_periods=1:start_threshold=-38dB:start_silence=0.03,"
        "areverse,silenceremove=start_periods=1:start_threshold=-38dB:start_silence=0.05,areverse,"
        f"atrim=0:{max_sec:.2f},"
        "loudnorm=I=-14:TP=-1.5:LRA=7"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(tmp_wav), "-af", af, "-ar", str(SR), "-ac", "2", str(out_wav)],
        check=True,
        capture_output=True,
    )
    tmp_wav.unlink(missing_ok=True)
    return out_wav


def probe_flockspeech_available() -> bool:
    try:
        import flockspeech  # noqa: F401
        return True
    except Exception:
        return False
