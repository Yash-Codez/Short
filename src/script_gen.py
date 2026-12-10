"""
Generates one original manga-style story script with emotional/dialogue beats,
hook-style control, and scene prompts using Gemini structured JSON output,
optimized for minimal prompt & output token usage.
"""
import json
import random
import time
from difflib import SequenceMatcher
from typing import List, Literal, Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from . import config

RETRYABLE_CODES = {429, 500, 503}
MAX_RETRIES_PER_MODEL = 3
RETRY_BACKOFF_SECONDS = [15, 30, 60]

DUPLICATE_SIMILARITY_THRESHOLD = 0.6
MAX_DUPLICATE_RETRIES = 3


class StoryBeat(BaseModel):
    text: str = Field(description="1-2 punchy spoken sentences for this beat (no stage directions)")
    emotion: Literal["tense", "whisper", "intense", "calm", "shock"] = Field(
        description="Vocal emotion matching this beat's narrative context"
    )
    speaker: Literal["narrator", "protagonist", "antagonist", "mysterious"] = Field(
        description="Use 'narrator' for narration, or character role for direct spoken dialogue"
    )


class VideoScript(BaseModel):
    topic: str = Field(description="Short snake_case label for this story")
    hook: str = Field(description="The opening hook line (must match beat 1)")
    beats: List[StoryBeat] = Field(
        description="5-7 sequential story beats: hook, escalation, climax/twist, and brief outro"
    )
    title: str = Field(description="YouTube Shorts title under 90 chars including hook")
    description: str = Field(description="2-3 sentence YouTube description plus #Shorts")
    tags: List[str] = Field(description="8-10 relevant YouTube tags")
    hashtags: List[str] = Field(
        description="3-5 hashtags starting with '#' (e.g. '#MangaStory', '#OriginalManga')"
    )
    scene_prompts: List[str] = Field(
        description="6-8 sequential visual prompts for manga art (character, action, setting, lighting, camera). No text/speech bubbles, no copyrighted names."
    )

    @property
    def script(self) -> str:
        return " ".join(b.text.strip() for b in self.beats if b.text.strip())


SYSTEM_INSTRUCTION = """You write original, gripping 45-60s manga-style YouTube Shorts stories.

STRICT ORIGINALITY:
- 100% original characters, names, worlds, and plots.
- NEVER reference, adapt, or parody any existing manga, anime, comic, or game.

STORY & VOICE DESIGN:
- Beat 1 must be an instant scroll-stopping hook (no greetings or "once upon a time").
- Write 5-7 tight beats (total 110-150 spoken words) with clear emotional progression:
  whisper/calm setup -> tense escalation -> intense/shock twist -> resonant final line.
- Include 1-2 short spoken character dialogue lines tagged with speaker='protagonist',
  'antagonist', or 'mysterious' where it heightens drama; use 'narrator' otherwise.
- Write for the EAR: short sentences, zero emojis, zero asterisks or stage directions.
- scene_prompts: 6-8 chronological visual prompts matching the beats (no text/bubbles)."""


def _load_recent_topics(limit: int = None) -> List[dict]:
    if limit is None:
        limit = config.LOCAL_DEDUP_LIMIT
    if not config.TOPICS_LOG.exists():
        return []
    try:
        history = json.loads(config.TOPICS_LOG.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    return history[-limit:]


def save_topic(topic: str, title: str) -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    history = []
    if config.TOPICS_LOG.exists():
        try:
            history = json.loads(config.TOPICS_LOG.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            history = []
    history.append({"topic": topic, "title": title})
    config.TOPICS_LOG.write_text(json.dumps(history, indent=2), encoding="utf-8")


def _most_similar_past_entry(topic: str, title: str, history: List[dict]):
    best_entry, best_ratio = None, 0.0
    topic_l, title_l = topic.lower(), title.lower()
    for entry in history:
        t_ratio = SequenceMatcher(None, topic_l, entry.get("topic", "").lower()).ratio()
        h_ratio = SequenceMatcher(None, title_l, entry.get("title", "").lower()).ratio()
        ratio = max(t_ratio, h_ratio)
        if ratio > best_ratio:
            best_entry, best_ratio = entry, ratio
    return best_entry, best_ratio


def _build_prompt(
    angle: str,
    hook_rule: str,
    target_words: str,
    avoid_topics: List[str],
    custom_premise: Optional[str] = None,
) -> str:
    # Compact comma-separated topic labels save ~70% input tokens vs full titles.
    avoid_line = ", ".join(avoid_topics) if avoid_topics else "none"
    premise_block = f"\nCustom premise/direction: {custom_premise.strip()}" if custom_premise else ""

    return (
        f"Genre: {angle}\n"
        f"Hook style: {hook_rule}\n"
        f"Target total spoken words: {target_words}{premise_block}\n"
        f"Avoid repeating these topics: {avoid_line}\n"
        f"Return JSON matching the schema."
    )


def _generate_once(prompt: str) -> tuple[VideoScript, dict]:
    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    gen_config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=VideoScript,
        temperature=1.05,
    )

    response = None
    last_error = None
    used_model = config.GEMINI_MODEL_CANDIDATES[0]

    for model_name in config.GEMINI_MODEL_CANDIDATES:
        for attempt in range(MAX_RETRIES_PER_MODEL + 1):
            try:
                response = client.models.generate_content(
                    model=model_name, contents=prompt, config=gen_config,
                )
                used_model = model_name
                break
            except genai.errors.APIError as e:
                code = getattr(e, "code", None)
                last_error = e
                if code == 404:
                    break
                if code in RETRYABLE_CODES and attempt < MAX_RETRIES_PER_MODEL:
                    wait = RETRY_BACKOFF_SECONDS[attempt]
                    print(
                        f"      ({model_name} returned {code} — retrying in {wait}s, "
                        f"attempt {attempt + 2}/{MAX_RETRIES_PER_MODEL + 1})"
                    )
                    time.sleep(wait)
                    continue
                break
        if response is not None:
            break

    if response is None:
        raise RuntimeError(
            f"All candidate Gemini models failed ({config.GEMINI_MODEL_CANDIDATES}). "
            f"Last error: {last_error}"
        ) from last_error

    usage = getattr(response, "usage_metadata", None)
    token_info = {
        "model": used_model,
        "prompt_tokens": getattr(usage, "prompt_token_count", 0) or 0,
        "output_tokens": getattr(usage, "candidates_token_count", 0) or 0,
        "total_tokens": getattr(usage, "total_token_count", 0) or 0,
    }
    return response.parsed, token_info


def generate_script(
    angle: Optional[str] = None,
    hook_style: Optional[str] = None,
    target_words: Optional[str] = None,
    custom_premise: Optional[str] = None,
    save_history: bool = True,
) -> VideoScript:
    chosen_angle = angle or random.choice(config.CONTENT_ANGLES)
    hook_key = hook_style or random.choice(list(config.HOOK_STYLES.keys()))
    hook_rule = config.HOOK_STYLES.get(hook_key, next(iter(config.HOOK_STYLES.values())))
    words = target_words or config.TARGET_SCRIPT_WORDS

    local_history = _load_recent_topics(config.LOCAL_DEDUP_LIMIT)
    prompt_avoid = [e.get("topic", "") for e in local_history[-config.TOPIC_HISTORY_LIMIT:] if e.get("topic")]

    script = None
    last_tokens = {}

    for dup_attempt in range(MAX_DUPLICATE_RETRIES + 1):
        prompt = _build_prompt(chosen_angle, hook_rule, words, prompt_avoid, custom_premise)
        script, last_tokens = _generate_once(prompt)

        match, ratio = _most_similar_past_entry(script.topic, script.title, local_history)
        if ratio < DUPLICATE_SIMILARITY_THRESHOLD or custom_premise:
            break

        print(
            f"      (topic '{script.topic}' {ratio:.0%} similar to '{match['title']}' — "
            f"regenerating {dup_attempt + 1}/{MAX_DUPLICATE_RETRIES})"
        )
        prompt_avoid.append(script.topic)

    if last_tokens.get("total_tokens"):
        print(
            f"      tokens: {last_tokens['prompt_tokens']} in / "
            f"{last_tokens['output_tokens']} out ({last_tokens['model']})"
        )

    # Attach token telemetry for Studio UI without changing Pydantic schema
    object.__setattr__(script, "_token_info", last_tokens)

    if save_history:
        save_topic(script.topic, script.title)
    return script


if __name__ == "__main__":
    result = generate_script(save_history=False)
    print(json.dumps(result.model_dump(), indent=2))
