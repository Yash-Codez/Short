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

from . import config, feedback_store, researcher, video_critic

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
    speaker: Literal["narrator", "protagonist", "antagonist", "mysterious", "sheru", "opponent"] = Field(
        default="narrator",
        description="Use 'narrator' for narration, 'sheru'/'opponent' for Sheru Bhai videos, or character role for manga dialogue"
    )


class VideoScript(BaseModel):
    topic: str = Field(description="Short snake_case label for this story")
    hook: str = Field(description="The opening hook line (must match beat 1)")
    beats: List[StoryBeat] = Field(
        description="5-7 sequential story beats: hook, escalation, climax/twist, and brief outro"
    )
    title: str = Field(description="YouTube Shorts title under 90 chars including hook")
    description: str = Field(description="Rich, detailed 4-5 sentence YouTube story lore & episode description (setting, stakes, mystery) + #Shorts")
    tags: List[str] = Field(description="8-10 relevant YouTube tags")
    hashtags: List[str] = Field(
        description="3-5 hashtags starting with '#' (e.g. '#MangaStory', '#OriginalManga')"
    )
    scene_prompts: List[str] = Field(
        description="9-10 sequential visual prompts for fast-paced animated scenes (character, action, setting, lighting, camera). No text/speech bubbles, no copyrighted names."
    )
    cliffhanger_or_payoff: str = Field(
        default="",
        description="1-sentence summary of this video's ending cliffhanger or final payoff"
    )

    @property
    def script(self) -> str:
        return " ".join(b.text.strip() for b in self.beats if b.text.strip())


class SeriesBible(BaseModel):
    series_title: str = Field(description="Short, memorable original manga saga title (2-5 words)")
    topic: str = Field(description="Short snake_case label for this series")
    world_rules: str = Field(description="1-2 sentences defining the dark rule, curse, or setting governing all episodes")
    character_sheet: str = Field(
        description="1 compact visual description of the main character(s) (hair, outfit, distinct mark) for scenes 2+"
    )
    part_outlines: List[str] = Field(
        description="Exactly N detailed 1-2 sentence plot outlines, escalating from Episode 1 hook/mystery to Episode N twist/payoff"
    )


class SagaPart(BaseModel):
    part_number: int
    title: str = Field(description="YouTube Shorts title under 90 chars including hook")
    description: str = Field(description="2-sentence description for this part")
    tags: List[str] = Field(description="6-8 relevant YouTube tags")
    hashtags: List[str] = Field(description="3-4 hashtags starting with '#'")
    beats: List[StoryBeat] = Field(
        description="5-6 tight spoken beats (~90-120 words total) with emotion & speaker tags"
    )
    scene_prompts: List[str] = Field(
        description="9-10 chronological visual prompts using the shared character_sheet (no text/bubbles)"
    )
    cliffhanger_or_payoff: str = Field(description="1-sentence ending cliffhanger (or final payoff)")


class FullFourPartSaga(BaseModel):
    series_title: str = Field(description="Short memorable saga title (2-5 words)")
    topic: str = Field(description="Short snake_case label for this saga")
    character_sheet: str = Field(
        description="Consistent visual description of main character(s) used across all 4 parts"
    )
    parts: List[SagaPart] = Field(
        description="Exactly N sequential, tightly connected parts forming one complete storyline"
    )


SYSTEM_INSTRUCTION = (
    "You write viral, spoken-word 30-second YouTube Shorts scripts (dark horror, analog mysteries, manhwa thrillers). "
    "Write like a real human storyteller talking fast to a friend at 2 AM — NEVER like an AI novel.\n\n"
    "HARD RULES (violating ANY rule fails the script):\n"
    "1. ZERO AI PURPLE PROSE. NEVER use: 'terrifying', 'chilling', 'eerie', 'suffocating', 'pitch-black', "
    "'shivering', 'metallic click', 'heavy mahogany', 'cold air bites', 'spine', 'void', 'abyss', 'unbeknownst', "
    "'shattered', 'gasp', 'echoed', 'shadows danced', 'heart pounded', 'dry voice', 'i remember the old rule'. "
    "Use plain, sharp, everyday spoken English.\n"
    "2. SPOKEN RHYTHM (Long -> Short -> Punch): Alternate 8-12 word tension lines with 2-4 word punches "
    "('I froze.', 'Wrong.', 'It wasn't locked.', 'Nobody answered.').\n"
    "3. 'BUT / THEREFORE' ESCALATION: Never string 'and then' events. Every beat must flip the previous beat "
    "or raise the cost.\n"
    "4. CONCRETE SPECIFICS OVER ADJECTIVES: Never say 'a weird message' or 'my ID'. Say the exact number, "
    "exact time, or exact quote ('Badge 409. You clocked in twice.').\n"
    "5. SHOW REAL DIALOGUE: When someone speaks, tag speaker='mysterious'/'antagonist'/'protagonist' and write "
    "the actual creepy/blunt quote—never narrate 'a voice whispered my name'.\n"
    "6. HOOK (<12 words, Beat 1): Start at the exact impossible/dangerous moment. Zero setup, zero greetings, "
    "zero 'welcome back'.\n"
    "7. ENDING: Deliver a specific mind-bend or rewatch-loop line that forces comments ('Wait—so who is...?').\n"
    "8. ORIGINALITY: 100% original plots, names, and worlds. Zero emojis, zero asterisks, zero stage directions.\n"
    "9. FIRST FRAME RULE (scene_prompts[0]): MUST depict ONE dark-red themed attractive, iconic object ONLY "
    "(NO people, NO faces, NO hands) in deep charcoal-black with glowing crimson-red lighting matching Beat 1.\n"
    "10. scene_prompts: 8-9 chronological visual prompts synced to the beats (no text/speech bubbles)."
)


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


def _load_hermes_learnings() -> str:
    """Loads compact self-learned rules from Hermes Agent's YT stats analysis + reel feedback."""
    parts = []
    try:
        if config.HERMES_LEARNINGS_FILE.exists():
            d = json.loads(config.HERMES_LEARNINGS_FILE.read_text(encoding="utf-8"))
            if d.get("winning_hooks"):
                parts.append("Winning hooks: " + "; ".join(d["winning_hooks"][:3]))
            if d.get("title_formulas"):
                parts.append("Title formulas: " + "; ".join(d["title_formulas"][:3]))
            if d.get("winning_hashtags"):
                parts.append("Use hashtags: " + " ".join(d["winning_hashtags"][:5]))
            if d.get("prompt_rules"):
                parts.append("Rules: " + "; ".join(d["prompt_rules"][:3]))
            if d.get("avoid_patterns"):
                parts.append("Avoid: " + "; ".join(d["avoid_patterns"][:2]))
        recent_fb = feedback_store.load_feedback(limit=3)
        fb_notes = []
        for fb in reversed(recent_fb):
            hf = fb.get("human_feedback", {})
            if hf.get("notes"):
                fb_notes.append(f"Human({hf.get('rating','') or 'note'}): {hf['notes']}")
            ar = fb.get("ai_review", {})
            if ar.get("fixes_needed"):
                fb_notes.append("AI Fix: " + ar["fixes_needed"][0])
        if fb_notes:
            parts.append("Recent reel feedback to apply: " + " | ".join(fb_notes[:4]))
        return "\n".join(parts)
    except Exception:
        return "\n".join(parts)


CHARACTER_BIBLES = {
    "dark_manga": (
        "Protagonist lock: Kaelen, lean young man with sharp messy ash-grey hair, "
        "pale scarred left knuckle, dark high-collar trench coat, glowing amber eyes."
    ),
    "sheru": (
        "Protagonist lock: Sheru Bhai, muscular anthropomorphic lion boss wearing a tailored "
        "charcoal suit, dark aviator sunglasses, heavy gold chain, intense calm expression."
    ),
    "warrior": (
        "Protagonist lock: Vajra, battle-scarred young warrior with spiked black hair, "
        "tattered crimson sash, twin cracked obsidian blades, fierce golden aura."
    ),
}


def _pick_character_lock(angle: str) -> str:
    low = (angle or "").lower()
    if "sheru" in low or "lion" in low:
        return CHARACTER_BIBLES["sheru"]
    if "warrior" in low or "god" in low or "duel" in low:
        return CHARACTER_BIBLES["warrior"]
    return CHARACTER_BIBLES["dark_manga"]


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
    learnings = _load_hermes_learnings()
    learn_block = f"\nSelf-learned YT performance rules:\n{learnings}" if learnings else ""
    char_lock = _pick_character_lock(f"{angle} {custom_premise or ''}")

    return (
        f"Genre: {angle}\n"
        f"Hook style: {hook_rule}\n"
        f"Target total spoken words: {target_words}{premise_block}{learn_block}\n"
        f"{char_lock} (use this character appearance in scenes 2+ ONLY — NEVER put a person/face in scene 1).\n"
        f"Write dialogue-first conflict (short 5-10 word lines, zero slow exposition) and a provocative 4-7 word title hook.\n"
        f"Avoid repeating these topics: {avoid_line}\n"
        f"Return JSON matching the schema."
    )


def _generate_once(prompt: str, schema=VideoScript) -> tuple:
    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    gen_config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=schema,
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
    if not custom_premise:
        picked = researcher.pick_random_topic(mark_used=True)
        if picked:
            custom_premise = picked["premise"]
            if not hook_style and picked.get("hook_style"):
                hook_style = picked["hook_style"]
            print(f"      [spider-research] picked trending premise: {picked['label']}")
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

    # Auto-critique & 1-pass rewrite if script lacks human feel or hook power
    critique = video_critic.critique_script(script)
    if critique.verdict == "REWRITE" and critique.rewrite_directives:
        print(f"      [critic] score={critique.overall_score}/100 — rewriting for stronger hook & feel...")
        rewrite_prompt = (
            f"{prompt}\n\n"
            f"PREVIOUS DRAFT SCORED {critique.overall_score}/100. REJECTED FOR:\n"
            f"- {'; '.join(critique.weaknesses)}\n"
            f"MANDATORY FIXES: {critique.rewrite_directives}\n"
            f"Rewrite to hit 90+/100 human-viewer retention."
        )
        script, last_tokens = _generate_once(rewrite_prompt)
        critique = video_critic.critique_script(script)

    if last_tokens.get("total_tokens"):
        print(
            f"      tokens: {last_tokens['prompt_tokens']} in / "
            f"{last_tokens['output_tokens']} out ({last_tokens['model']}) | critic: {critique.overall_score}/100"
        )

    # Attach token & critic telemetry for Studio UI without changing Pydantic schema
    object.__setattr__(script, "_token_info", last_tokens)
    object.__setattr__(script, "_critic_info", critique.model_dump())

    if save_history:
        save_topic(script.topic, script.title)
    return script


def create_series_bible(
    angle: Optional[str] = None,
    total_parts: int = config.DEFAULT_SERIES_PARTS,
    custom_premise: Optional[str] = None,
) -> dict:
    """Generates a compact SeriesBible for an N-part original manga saga."""
    chosen_angle = angle or random.choice(config.CONTENT_ANGLES)
    if not custom_premise:
        picked = researcher.pick_random_topic(mark_used=True)
        if picked:
            custom_premise = picked["premise"]
            print(f"      [spider-research] picked trending saga premise: {picked['label']}")
    local_history = _load_recent_topics(config.LOCAL_DEDUP_LIMIT)
    avoid = [e.get("topic", "") for e in local_history[-config.TOPIC_HISTORY_LIMIT:] if e.get("topic")]
    avoid_line = ", ".join(avoid) if avoid else "none"
    premise_block = f"\nCustom premise: {custom_premise.strip()}" if custom_premise else ""

    prompt = (
        f"Create a {total_parts}-part original manga story bible.\n"
        f"Genre: {chosen_angle}{premise_block}\n"
        f"Each part must end on a gripping hook/cliffhanger except Part {total_parts}, "
        f"which delivers a shocking twist/payoff.\n"
        f"Avoid repeating topics: {avoid_line}\n"
        f"Return JSON matching SeriesBible with exactly {total_parts} part_outlines."
    )
    bible, token_info = _generate_once(prompt, schema=SeriesBible)
    outlines = list(bible.part_outlines)[:total_parts]
    while len(outlines) < total_parts:
        outlines.append(f"Part {len(outlines) + 1}: Escalate the mystery toward the climax.")

    return {
        "series_title": bible.series_title,
        "topic": bible.topic,
        "genre": chosen_angle,
        "world_rules": bible.world_rules,
        "character_sheet": bible.character_sheet,
        "total_parts": total_parts,
        "completed_parts": 0,
        "part_outlines": outlines,
        "rolling_summary": "",
        "last_cliffhanger": "",
        "uploads": [],
        "bible_tokens": token_info,
    }


def generate_series_part(
    series_state: dict,
    hook_style: Optional[str] = None,
    target_words: Optional[str] = None,
) -> VideoScript:
    """Generates the next sequential part of an active multi-part series."""
    part_num = int(series_state.get("completed_parts", 0)) + 1
    total_parts = int(series_state.get("total_parts", 3))
    outlines = series_state.get("part_outlines", [])
    part_outline = outlines[part_num - 1] if part_num - 1 < len(outlines) else ""
    last_cliffhanger = series_state.get("last_cliffhanger", "")

    hook_key = hook_style or random.choice(list(config.HOOK_STYLES.keys()))
    hook_rule = config.HOOK_STYLES.get(hook_key, next(iter(config.HOOK_STYLES.values())))
    words = target_words or config.TARGET_SCRIPT_WORDS

    rolling_summary = series_state.get("rolling_summary", "")
    world_rules = series_state.get("world_rules", "")
    if part_num == 1:
        arc_rule = (
            f"Episode 1 of {total_parts}. Open with a visceral in-media-res hook, establish the dark rule, "
            f"deliver a small micro-discovery, and END on an irresistible cliffhanger for Episode 2."
        )
    elif part_num < total_parts:
        arc_rule = (
            f"Episode {part_num} of {total_parts}. NEVER say 'welcome back'. Open IMMEDIATELY off the "
            f"previous cliffhanger ('{last_cliffhanger}') with an in-media-res consequence hook, deliver a "
            f"partial micro-payoff, then flip into a bigger threat/cliffhanger for Episode {part_num + 1}."
        )
    else:
        arc_rule = (
            f"FINAL Episode ({part_num} of {total_parts}). Open immediately off '{last_cliffhanger}', "
            f"deliver the full shocking twist and emotional payoff, and end on a chilling final line."
        )

    summary_block = f"\nRolling summary so far: {rolling_summary}" if rolling_summary else ""
    rules_block = f"\nWorld rule: {world_rules}" if world_rules else ""
    prompt = (
        f"Series: {series_state['series_title']} (Genre: {series_state.get('genre', '')}){rules_block}{summary_block}\n"
        f"Character visual lock (use ONLY in scenes 2+, NEVER in scene 1): {series_state.get('character_sheet', '')}\n"
        f"Detailed outline for Episode {part_num}: {part_outline}\n"
        f"Arc & retention rule: {arc_rule}\n"
        f"Hook style: {hook_rule}\n"
        f"Target total spoken words: {words} (make every sentence rich, sensory, and detailed — NO thin 42-word summaries!).\n"
        f"Write a rich 4-5 sentence YouTube description explaining the episode's lore and stakes.\n"
        f"Return JSON matching VideoScript."
    )

    script, token_info = _generate_once(prompt, schema=VideoScript)
    critique = video_critic.critique_script(script)
    if critique.verdict == "REWRITE" and critique.rewrite_directives:
        print(f"      [critic] Ep {part_num} scored {critique.overall_score}/100 — rewriting...")
        script, token_info = _generate_once(
            f"{prompt}\n\nMANDATORY FIXES: {critique.rewrite_directives}",
            schema=VideoScript,
        )
        critique = video_critic.critique_script(script)

    # Update compact Rolling Summary (last ~420 chars) to keep token usage flat across 6-8 episodes
    ep_note = f"Ep{part_num}: {script.cliffhanger_or_payoff or part_outline[:110]}"
    updated_summary = f"{rolling_summary} | {ep_note}".strip(" |")[-420:]
    series_state["rolling_summary"] = updated_summary

    part_tag = f"(Part {part_num}/{total_parts})"
    if f"part {part_num}" not in script.title.lower():
        max_base = 90 - len(part_tag) - 1
        script.title = f"{script.title[:max_base].rstrip()} {part_tag}"

    prev_uploads = series_state.get("uploads", [])
    if prev_uploads:
        links = "\n".join(f"Part {u['part']}: {u['url']}" for u in prev_uploads)
        script.description = (
            f"{series_state['series_title']} — Episode {part_num} of {total_parts}\n\n"
            f"{script.description}\n\nPrevious episodes:\n{links}"
        )
    else:
        script.description = (
            f"{series_state['series_title']} — Episode 1 of {total_parts}\n\n{script.description}"
        )

    if token_info.get("total_tokens"):
        print(
            f"      series part {part_num}/{total_parts} tokens: "
            f"{token_info['prompt_tokens']} in / {token_info['output_tokens']} out ({token_info['model']}) | critic: {critique.overall_score}/100"
        )

    object.__setattr__(script, "_token_info", token_info)
    object.__setattr__(script, "_critic_info", critique.model_dump())
    object.__setattr__(script, "_series_part", part_num)
    return script


def generate_sheru_script(
    angle: Optional[str] = None,
    hook_style: Optional[str] = None,
    target_words: Optional[str] = None,
    custom_premise: Optional[str] = None,
    save_history: bool = False,
) -> VideoScript:
    """Generates a viral Hinglish (Roman script) 'Sheru Bhai' lion mafia boss Short."""
    chosen_angle = angle or random.choice(config.SHERU_ANGLES)
    hook_key = hook_style or "cold_open"
    hook_rule = config.HOOK_STYLES.get(hook_key, "")
    words = target_words or "75-105"

    local_history = _load_recent_topics(config.LOCAL_DEDUP_LIMIT)
    avoid = [e.get("topic", "") for e in local_history[-config.TOPIC_HISTORY_LIMIT:] if e.get("topic")]
    avoid_line = ", ".join(avoid) if avoid else "none"
    premise_block = f"\nCustom scenario: {custom_premise.strip()}" if custom_premise else ""
    learnings = _load_hermes_learnings()
    learn_block = f"\nSelf-learned YT rules:\n{learnings}" if learnings else ""

    prompt = (
        f"Write a gripping, cinema-grade 'Sheru Bhai' YouTube Short (6 tight beats).\n"
        f"CHARACTER: Sheru Bhai — an anthropomorphic muscular lion mafia boss in a tailored suit, "
        f"dark aviator sunglasses, and heavy gold chain. Never shouts, never loses cool, always 10 steps ahead.\n"
        f"LANGUAGE: Natural, punchy Mumbai/Delhi street-cinema Hinglish in ROMAN ALPHABET ONLY "
        f"(never Devanagari). Keep sentences short and rhythmic for TTS.\n"
        f"Scenario: {chosen_angle}{premise_block}{learn_block}\n"
        f"Hook style: {hook_rule}\n"
        f"Target total spoken words: {words}\n\n"
        f"6-BEAT STORYTELLING ARC (STRICT):\n"
        f"1. HOOK (speaker='opponent' or 'narrator', emotion='intense'): Drop straight into an insult, threat, or shocking moment in the first 2 seconds. Zero 'ek baar' or slow intro.\n"
        f"2. PERSONAL STAKES (speaker='opponent', emotion='tense'): Opponent mocks Sheru or threatens someone loyal to him (brother/driver), making viewers want payback.\n"
        f"3. CALM BEFORE STORM (speaker='narrator', emotion='whisper'): Sheru slowly adjusts his sunglasses or gold watch—dead silent, terrifyingly calm.\n"
        f"4. CLEVER POWER MOVE (speaker='narrator' or 'sheru', emotion='calm'): A specific, satisfying twist (e.g. one phone call, revealing he already owns the place, or buying the deed on the spot) that leaves the opponent frozen.\n"
        f"5. MIC-DROP PUNCHLINE (speaker='sheru', emotion='calm'): Ice-cold, quotable Hinglish one-liner using 'Bhai', 'Aukat', or 'System' naturally.\n"
        f"6. SLOW-MO EXIT (speaker='narrator', emotion='tense'): Short cinematic walk-away + subtle hook for next episode.\n\n"
        f"SCENE PROMPTS: 9-10 chronological 3D CGI prompts featuring the anthropomorphic lion boss Sheru Bhai "
        f"with varied camera angles (extreme close-up on sunglasses reflection, over-the-shoulder confrontation, "
        f"macro gold watch/phone, shocked opponent face, low-angle slow-motion walk-away). No text/bubbles.\n"
        f"Avoid repeating topics: {avoid_line}\n"
        f"Return JSON matching VideoScript."
    )

    script, token_info = _generate_once(prompt, schema=VideoScript)
    if "#sherubhai" not in " ".join(script.hashtags).lower():
        script.hashtags = ["#SheruBhai", "#Shorts"] + list(script.hashtags)[:3]

    if token_info.get("total_tokens"):
        print(
            f"      sheru tokens: {token_info['prompt_tokens']} in / "
            f"{token_info['output_tokens']} out ({token_info['model']})"
        )

    object.__setattr__(script, "_token_info", token_info)
    if save_history:
        save_topic(script.topic, script.title)
    return script


def create_full_four_part_saga(
    angle: Optional[str] = None,
    num_parts: int = config.DEFAULT_SERIES_PARTS,
    custom_premise: Optional[str] = None,
) -> dict:
    """Generates ALL parts of a single cohesive storyline + all scene prompts
    in ONE Gemini call so foreshadowing, character visuals, and cliffhangers
    stay 100% unified across all 4 compiled Shorts."""
    chosen_angle = angle or random.choice(config.CONTENT_ANGLES)
    if not custom_premise:
        picked = researcher.pick_random_topic(mark_used=True)
        if picked:
            custom_premise = picked["premise"]
            print(f"      [spider-research] picked trending saga premise: {picked['label']}")
    local_history = _load_recent_topics(config.LOCAL_DEDUP_LIMIT)
    avoid = [e.get("topic", "") for e in local_history[-config.TOPIC_HISTORY_LIMIT:] if e.get("topic")]
    avoid_line = ", ".join(avoid) if avoid else "none"
    premise_block = f"\nCustom premise: {custom_premise.strip()}" if custom_premise else ""
    learnings = _load_hermes_learnings()
    learn_block = f"\nSelf-learned YT rules:\n{learnings}" if learnings else ""

    prompt = (
        f"Create ONE complete, cohesive {num_parts}-part original manga storyline.\n"
        f"Genre: {chosen_angle}{premise_block}{learn_block}\n"
        f"Generate ALL {num_parts} parts together in one unified arc:\n"
        f"- Part 1: Scroll-stopping hook + mystery setup + sharp cliffhanger.\n"
        f"- Middle parts: Open directly off the previous cliffhanger, escalate stakes, end on a sharper cliffhanger.\n"
        f"- Final Part {num_parts}: Open off the cliffhanger, deliver the shocking twist & full payoff.\n"
        f"Each part must have 5-6 spoken beats (~90-120 words, ~35-45s) and 9-10 chronological scene_prompts "
        f"that reuse the exact same character_sheet appearance.\n"
        f"Avoid repeating topics: {avoid_line}\n"
        f"Return JSON matching FullFourPartSaga with exactly {num_parts} parts."
    )
    saga, token_info = _generate_once(prompt, schema=FullFourPartSaga)
    if token_info.get("total_tokens"):
        print(
            f"      full {num_parts}-part saga tokens: "
            f"{token_info['prompt_tokens']} in / {token_info['output_tokens']} out ({token_info['model']})"
        )

    parts_dicts = [p.model_dump() for p in saga.parts[:num_parts]]
    return {
        "series_title": saga.series_title,
        "topic": saga.topic,
        "genre": chosen_angle,
        "character_sheet": saga.character_sheet,
        "total_parts": len(parts_dicts),
        "completed_parts": 0,
        "parts": parts_dicts,
        "part_outlines": [p.get("cliffhanger_or_payoff", "") for p in parts_dicts],
        "last_cliffhanger": "",
        "uploads": [],
        "saga_tokens": token_info,
    }


def get_pregenerated_part(series_state: dict, part_num: int) -> Optional[VideoScript]:
    """Returns a VideoScript for a pre-generated part stored in active_series.json."""
    parts = series_state.get("parts") or []
    idx = part_num - 1
    if idx < 0 or idx >= len(parts):
        return None
    p = parts[idx]
    total_parts = int(series_state.get("total_parts", len(parts)))

    title = p["title"]
    part_tag = f"(Part {part_num}/{total_parts})"
    if f"part {part_num}" not in title.lower():
        max_base = 90 - len(part_tag) - 1
        title = f"{title[:max_base].rstrip()} {part_tag}"

    desc = f"{series_state['series_title']} — Part {part_num} of {total_parts}\n\n{p['description']}"
    prev_uploads = series_state.get("uploads", [])
    if prev_uploads:
        links = "\n".join(f"Part {u['part']}: {u['url']}" for u in prev_uploads)
        desc += f"\n\nPrevious parts:\n{links}"

    beats = [StoryBeat(**b) for b in p["beats"]]
    script = VideoScript(
        topic=f"{series_state['topic']}_part_{part_num}",
        hook=beats[0].text if beats else "",
        beats=beats,
        title=title,
        description=desc,
        tags=p.get("tags", []),
        hashtags=p.get("hashtags", []),
        scene_prompts=p.get("scene_prompts", []),
        cliffhanger_or_payoff=p.get("cliffhanger_or_payoff", ""),
    )
    object.__setattr__(script, "_series_part", part_num)
    object.__setattr__(script, "_token_info", series_state.get("saga_tokens", {}))
    return script


def generate_manhwa_recap_script(
    manga_title: str,
    synopsis: str,
    chapter_num: int = 1,
    panel_count: int = 14,
) -> VideoScript:
    """Generates a 30-35s (~85-100 word) Manhwa Force-style recap script
    paired with scraped manga/manhwa panel clipouts."""
    prompt = (
        f"You are writing a viral 33-second YouTube Shorts manhwa recap in the exact pacing style "
        f"of Manhwa Force ('He Trained His Whole Life For Revenge But It Was Already Over..').\n"
        f"Manga/Manhwa Title: {manga_title}\n"
        f"Chapter: {chapter_num}\n"
        f"Synopsis: {synopsis[:500]}\n"
        f"Rules:\n"
        f"- Total spoken words across 4-5 beats: 80-100 words (~30-35 seconds).\n"
        f"- Beat 1 MUST start with a punchy 'This guy...' or 'He...' hook under 14 words.\n"
        f"- Use narrator speaker with high-retention emotion shifts (tense -> intense -> shock).\n"
        f"- Title under 85 chars summarizing the twist (NO 'Part 1/4' suffix).\n"
        f"- Hashtags: ['#manhwa', '#manhwarecap', '#webtoon', '#mangaedit'].\n"
        f"- Provide {panel_count} brief scene_prompts describing what panel moment matches each beat.\n"
        f"Return JSON matching VideoScript."
    )
    script, token_info = _generate_once(prompt, schema=VideoScript)
    if f"Title: {manga_title}" not in script.description:
        script.description = f"Title: {manga_title} (Ch. {chapter_num})\n\n{script.description}"
    object.__setattr__(script, "_token_info", token_info)
    return script


def regenerate_with_feedback(
    title: str,
    beats: List[dict],
    scene_prompts: List[str],
    human_notes: str = "",
    human_rating: str = "",
    ai_review: Optional[dict] = None,
) -> VideoScript:
    """Rewrites beats & scene alignment using human + AI review feedback so
    narration audio, emotion holds, and frame transitions sync tightly."""
    fb_lines = []
    if human_notes:
        fb_lines.append(f"Human feedback ({human_rating or 'note'}): {human_notes}")
    if ai_review:
        if ai_review.get("drop_off_risk"):
            fb_lines.append(f"AI drop-off risk: {ai_review['drop_off_risk']}")
        if ai_review.get("fixes_needed"):
            fb_lines.append("AI fixes needed: " + "; ".join(ai_review["fixes_needed"]))
    fb_block = "\n".join(fb_lines) or "Make the opening hook sharper, emotion holds stronger, and frame sync tighter."

    beats_txt = "\n".join(f"[{b.get('emotion','tense')}|{b.get('speaker','narrator')}] {b.get('text','')}" for b in beats)
    scenes_txt = "\n".join(f"{i+1}. {p}" for i, p in enumerate(scene_prompts))
    prompt = (
        f"Rewrite and tighten this 30-second YouTube Short script so the narration audio has deeper emotional feel "
        f"and every beat aligns 1-to-1 with the visual scenes.\n\n"
        f"Current Title: {title}\n"
        f"Current Beats:\n{beats_txt}\n\n"
        f"Current Scene Prompts (keep Frame 1 as dark-red iconic object, NO faces in scene 1):\n{scenes_txt}\n\n"
        f"MANDATORY FEEDBACK TO APPLY:\n{fb_block}\n\n"
        f"Target spoken words: {config.TARGET_SCRIPT_WORDS} (fits 30s ± 1s).\n"
        f"Return JSON matching VideoScript."
    )
    script, token_info = _generate_once(prompt, schema=VideoScript)
    critique = video_critic.critique_script(script)
    object.__setattr__(script, "_token_info", token_info)
    object.__setattr__(script, "_critic_info", critique.model_dump())
    return script


if __name__ == "__main__":
    result = generate_script(save_history=False)
    print(json.dumps(result.model_dump(), indent=2))
