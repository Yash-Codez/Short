"""
Weekly-rotating 12-track royalty-free (CC-BY 4.0) background music engine
that selects and caches music synced to the storyline's dominant emotion/niche.

- Pool of 12 verified Incompetech tracks across 3 storyline moods (4 per mood).
- Rotates weekly by ISO calendar week so the channel's sound stays fresh.
- Rotates within the week across consecutive Shorts to avoid back-to-back repeats.
"""
import datetime
import json
import re
from pathlib import Path
from typing import List, Optional

import requests

from . import config

MUSIC_POOL = [
    # --- Dark Mystery / Psychological Thriller (Dark Manga) ---
    {
        "slug": "oppressive_gloom",
        "title": "Oppressive Gloom",
        "mood": "dark_mystery",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Oppressive%20Gloom.mp3",
    },
    {
        "slug": "unseen_horrors",
        "title": "Unseen Horrors",
        "mood": "dark_mystery",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Unseen%20Horrors.mp3",
    },
    {
        "slug": "ghost_story",
        "title": "Ghost Story",
        "mood": "dark_mystery",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Ghost%20Story.mp3",
    },
    {
        "slug": "the_descent",
        "title": "The Descent",
        "mood": "dark_mystery",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/The%20Descent.mp3",
    },
    # --- Epic Action / Mythic Clash (Untold Warrior) ---
    {
        "slug": "volatile_reaction",
        "title": "Volatile Reaction",
        "mood": "epic_action",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Volatile%20Reaction.mp3",
    },
    {
        "slug": "clash_defiant",
        "title": "Clash Defiant",
        "mood": "epic_action",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Clash%20Defiant.mp3",
    },
    {
        "slug": "steel_and_seething",
        "title": "Steel and Seething",
        "mood": "epic_action",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Steel%20and%20Seething.mp3",
    },
    {
        "slug": "crusade",
        "title": "Crusade",
        "mood": "epic_action",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Crusade.mp3",
    },
    # --- Swagger / Boss Tension / Noir (Sheru Bhai & Crime) ---
    {
        "slug": "hitman",
        "title": "Hitman",
        "mood": "swagger_noir",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Hitman.mp3",
    },
    {
        "slug": "bent_and_broken",
        "title": "Bent and Broken",
        "mood": "swagger_noir",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Bent%20and%20Broken.mp3",
    },
    {
        "slug": "hiding_your_reality",
        "title": "Hiding Your Reality",
        "mood": "swagger_noir",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Hiding%20Your%20Reality.mp3",
    },
    {
        "slug": "investigations",
        "title": "Investigations",
        "mood": "swagger_noir",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Investigations.mp3",
    },
]


def _iso_week_key() -> tuple[int, int]:
    iso = datetime.datetime.now(datetime.timezone.utc).isocalendar()
    return iso.year, iso.week


def _detect_story_mood(beat_meta: Optional[List[dict]]) -> str:
    """Infers the storyline's dominant musical mood from beat emotions & speakers."""
    if not beat_meta:
        return "dark_mystery"

    speakers = [str(b.get("speaker", "")).lower() for b in beat_meta]
    emotions = [str(b.get("emotion", "")).lower() for b in beat_meta]

    if any(s in ("sheru", "opponent") for s in speakers):
        return "swagger_noir"

    intense_count = sum(1 for e in emotions if e in ("intense", "shock"))
    mystery_count = sum(1 for e in emotions if e in ("whisper", "tense", "calm"))

    if intense_count >= max(2, mystery_count):
        return "epic_action"
    return "dark_mystery"


def _load_music_state() -> dict:
    state_file = config.DATA_DIR / "music_state.json"
    if not state_file.exists():
        return {}
    try:
        return json.loads(state_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _save_music_state(state: dict) -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (config.DATA_DIR / "music_state.json").write_text(
        json.dumps(state, indent=2), encoding="utf-8"
    )


def _download_track(track: dict) -> Optional[Path]:
    cache_dir = config.DATA_DIR / "music_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / f"{track['slug']}.mp3"
    if dest.exists() and dest.stat().st_size > 50_000:
        return dest

    try:
        r = requests.get(
            track["url"],
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=25,
            stream=True,
        )
        if r.status_code != 200:
            return None
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)
        if dest.stat().st_size > 50_000:
            return dest
        dest.unlink(missing_ok=True)
    except Exception:
        dest.unlink(missing_ok=True)
    return None


def get_storyline_music(beat_meta: Optional[List[dict]] = None) -> Optional[dict]:
    """Selects and caches a weekly-rotated track matching the storyline mood.
    Returns dict with {path, title, mood, attribution, week} or None on failure."""
    mood = _detect_story_mood(beat_meta)
    candidates = [t for t in MUSIC_POOL if t["mood"] == mood]
    if not candidates:
        candidates = MUSIC_POOL

    year, week = _iso_week_key()
    week_id = f"{year}-W{week:02d}"
    state = _load_music_state()

    # Weekly rotation: shift base index every ISO week, and advance on each Short in the week
    if state.get("week") != week_id:
        uses_this_week = 0
    else:
        uses_this_week = int(state.get("uses_this_week", 0))

    base_idx = (year * 53 + week + uses_this_week) % len(candidates)
    ordered = candidates[base_idx:] + candidates[:base_idx]

    last_slug = state.get("last_slug", "")
    if len(ordered) > 1 and ordered[0]["slug"] == last_slug:
        ordered = ordered[1:] + ordered[:1]

    for track in ordered:
        path = _download_track(track)
        if path is not None:
            _save_music_state({
                "week": week_id,
                "uses_this_week": uses_this_week + 1,
                "last_slug": track["slug"],
                "last_title": track["title"],
                "last_mood": mood,
            })
            return {
                "path": path,
                "title": track["title"],
                "mood": mood,
                "week": week_id,
                "attribution": f"Music: \"{track['title']}\" by Kevin MacLeod (incompetech.com) CC BY 4.0",
            }
    return None
