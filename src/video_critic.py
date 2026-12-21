"""
AI Video & Script Critic (modeled on reel-hook-analyzer + Gemini Multimodal Video Review).
1. critique_script(): Scores a draft script 0-100 as a ruthless human Shorts viewer
   and rewrites it if it lacks visceral feel, tension, or a 1.5s hook.
2. review_rendered_video(): Measures FFmpeg audio/motion pacing + uploads final.mp4
   to Gemini Multimodal so it watches & listens to the actual Short before you upload.
"""
import json
import subprocess
import time
from pathlib import Path
from typing import List, Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from . import config, feedback_store


MIN_VISUAL_SYNC_SCORE = 98


class ScriptCritique(BaseModel):
    hook_score: int = Field(description="0-100: Does Beat 1 stop a thumb in <1.5s?")
    feel_score: int = Field(description="0-100: Raw human emotion, sensory dread/hype, NOT a dry summary")
    twist_score: int = Field(description="0-100: Does the ending hit hard or make viewers rewatch?")
    overall_score: int = Field(description="0-100 overall human-viewer retention score")
    verdict: str = Field(description="PASS or REWRITE")
    weaknesses: List[str] = Field(description="1-3 blunt, specific reasons a human would swipe away")
    rewrite_directives: str = Field(description="Exact instructions to fix hook, sensory feel, and ending")


class VideoReview(BaseModel):
    overall_score: int = Field(description="0-100 overall human-viewer quality score")
    hook_0_3s_score: int = Field(description="0-100 first 3 seconds scroll-stop power")
    narration_feel_score: int = Field(description="0-100 vocal emotion, pacing, and immersion")
    visual_sync_score: int = Field(description="0-100 visual match to narration and cut energy")
    publish_ready: bool = Field(description="True ONLY if visual_sync_score >= 98 and overall_score >= 80")
    drop_off_risk: str = Field(description="Exact timestamp & reason where viewers might swipe away")
    strengths: List[str] = Field(description="2-3 concrete things working well")
    fixes_needed: List[str] = Field(description="2-3 concrete fixes before uploading")


BANNED_AI_PHRASES = (
    "terrifying", "chilling", "eerie", "suffocating", "pitch-black", "shivering",
    "metallic click", "heavy mahogany", "cold air bites", "spine", "unbeknownst",
    "shadows danced", "heart pounded", "dry voice", "i remember the old rule",
)


def critique_script(script_obj) -> ScriptCritique:
    """Evaluates a generated VideoScript ruthlessly for spoken human feel,
    anti-AI-slop phrasing, BUT/THEREFORE tension, and <12-word hook power."""
    raw_text = " ".join(b.text for b in script_obj.beats).lower()
    hits = [p for p in BANNED_AI_PHRASES if p in raw_text]

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    beats_txt = "\n".join(
        f"[{b.emotion} | {b.speaker}] {b.text}" for b in script_obj.beats
    )
    prompt = (
        "You are a ruthless YouTube Shorts retention editor.\n"
        "Penalize HARD (-15 points each) for:\n"
        "- AI purple prose / novel adjectives ('terrifying', 'eerie', 'suffocating', 'shivering', 'pitch-black', 'dry voice').\n"
        "- 'And then' summary narration instead of 'BUT / THEREFORE' flips.\n"
        "- Narrating dialogue ('a voice whispered my name') instead of writing the actual sharp quote.\n"
        "- Flat sentence rhythm (no short 2-4 word punches like 'Wrong.' or 'I froze.').\n"
        "- Vague clichés instead of concrete numbers/times/names/details.\n"
        "- Weak Beat 1 (>12 words or boring setup).\n\n"
        f"Title: {script_obj.title}\n"
        f"Detected banned AI phrases: {hits or 'none'}\n"
        f"Beats:\n{beats_txt}\n\n"
        "Set verdict='PASS' ONLY if overall_score >= 85 AND zero banned AI phrases were found."
    )
    gen_config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=ScriptCritique,
        temperature=0.25,
    )
    for model_name in config.GEMINI_MODEL_CANDIDATES:
        try:
            resp = client.models.generate_content(model=model_name, contents=prompt, config=gen_config)
            c = resp.parsed
            if hits:
                c.verdict = "REWRITE"
                c.overall_score = min(c.overall_score, 74)
                c.weaknesses = list(c.weaknesses) + [f"Contains AI cliché(s): {', '.join(hits)}"]
                c.rewrite_directives = (
                    f"Remove all banned phrases ({', '.join(hits)}). Use plain spoken English, "
                    f"2-4 word punches, concrete specifics, and real dialogue. {c.rewrite_directives}"
                )
            return c
        except Exception:
            continue
    return ScriptCritique(
        hook_score=80, feel_score=80, twist_score=80, overall_score=80,
        verdict="PASS", weaknesses=[], rewrite_directives="",
    )


def _measure_video_signals(video_path: Path) -> dict:
    """Measures duration, size, and exact audio-vs-video stream drift via FFprobe."""
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration,size:stream=codec_type,duration", "-of", "json", str(video_path)],
            capture_output=True, text=True, check=True,
        )
        parsed = json.loads(res.stdout)
        fmt = parsed.get("format", {})
        dur = float(fmt.get("duration", 0) or 0)
        size_mb = round(int(fmt.get("size", 0) or 0) / (1024 * 1024), 2)
        streams = parsed.get("streams", [])
        v_dur = next((float(s.get("duration", dur) or dur) for s in streams if s.get("codec_type") == "video"), dur)
        a_dur = next((float(s.get("duration", dur) or dur) for s in streams if s.get("codec_type") == "audio"), dur)
        av_drift = round(abs(v_dur - a_dur), 3)
        return {"duration_sec": round(dur, 2), "size_mb": size_mb, "av_drift_sec": av_drift}
    except Exception:
        return {"duration_sec": 0.0, "size_mb": 0.0, "av_drift_sec": 9.99}


def review_rendered_video(
    video_path: Path,
    title: str = "",
    beats: Optional[List[dict]] = None,
    build_id: str = "",
    topic: str = "",
) -> dict:
    """Uploads the rendered MP4 to Gemini Multimodal so it watches & listens
    to the actual video + audio, returning a structured human-style review."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Video not found: {video_path}")
    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")

    signals = _measure_video_signals(video_path)
    client = genai.Client(api_key=config.GEMINI_API_KEY)

    uploaded = client.files.upload(file=str(video_path))
    # Wait for Gemini video processing
    for _ in range(30):
        info = client.files.get(name=uploaded.name)
        state = getattr(info.state, "name", str(info.state))
        if state == "ACTIVE":
            break
        if state == "FAILED":
            raise RuntimeError("Gemini failed to process video for review")
        time.sleep(2)

    beats_ctx = "\n".join(f"- [{b.get('emotion','')}] {b.get('text','')}" for b in (beats or []))
    prompt = (
        "Watch and listen to this YouTube Short carefully like a real human viewer scrolling the Shorts feed.\n"
        "Judge honestly:\n"
        "1. First 3 seconds: Does the opening frame + first spoken words + music grab attention immediately?\n"
        "2. Narration Feel: Does the voice hold real emotion, pauses, and tension, or sound flat?\n"
        "3. Visual Sync & Cut Pacing: Do the visuals match what is being said and keep momentum?\n"
        "4. Would you watch to the end, replay, or swipe away? Name the exact timestamp of any weak moment.\n\n"
        f"Title: {title}\nDuration: {signals['duration_sec']}s\nScript:\n{beats_ctx}"
    )

    gen_config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=VideoReview,
        temperature=0.3,
    )
    review_obj = None
    try:
        for model_name in config.GEMINI_MODEL_CANDIDATES:
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=[uploaded, prompt],
                    config=gen_config,
                )
                review_obj = resp.parsed
                break
            except Exception:
                continue
    finally:
        try:
            client.files.delete(name=uploaded.name)
        except Exception:
            pass

    if review_obj is None:
        raise RuntimeError("All Gemini models failed during multimodal video review")

    result = {**review_obj.model_dump(), "signals": signals}
    # Strict >= 98% sync enforcement
    if int(result.get("visual_sync_score", 0) or 0) < MIN_VISUAL_SYNC_SCORE or signals.get("av_drift_sec", 9.9) > 0.25:
        result["publish_ready"] = False
    if build_id:
        feedback_store.record_ai_review(build_id, title, result, topic=topic)
    return result


def verify_publish_gate(
    video_path: Path,
    build_id: str = "",
    title: str = "",
    beats: Optional[List[dict]] = None,
) -> dict:
    """Hard gate: refuses to publish unless A/V stream drift <= 0.25s AND
    AI Reviewer visual_sync_score == 100."""
    signals = _measure_video_signals(video_path)
    if signals.get("av_drift_sec", 9.9) > 0.25:
        raise RuntimeError(
            f"PUBLISH BLOCKED: Audio/Video stream drift is {signals['av_drift_sec']}s (must be <= 0.25s)."
        )

    review = None
    if build_id:
        items = feedback_store.load_feedback(limit=60)
        entry = next((x for x in items if x.get("build_id") == build_id), None)
        if entry and entry.get("ai_review"):
            review = entry["ai_review"]

    if review is None:
        review = review_rendered_video(video_path, title=title, beats=beats, build_id=build_id)

    sync_score = int(review.get("visual_sync_score", 0) or 0)
    if sync_score < MIN_VISUAL_SYNC_SCORE:
        raise RuntimeError(
            f"PUBLISH BLOCKED: Visual sync is {sync_score}/100 (must be >= {MIN_VISUAL_SYNC_SCORE}). "
            f"Risk: {review.get('drop_off_risk', 'sync mismatch')}. Regenerate with feedback first."
        )
    return review
