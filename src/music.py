"""
Weekly-rotating 12-track royalty-free (CC-BY 4.0) anime & Japanese-inspired
background music engine synced to the storyline's dominant emotion/niche.

- 12 verified Incompetech tracks across 4 anime moods (3 per mood):
  1. anime_lore: Japanese shakuhachi, koto & East Asian cinematic (Dark Manga / Mystery)
  2. anime_battle: High-energy shonen boss & action (Untold Warrior / Intense Clash)
  3. anime_dark_thriller: Psychological suspense, cyberpunk & tragic flashback
  4. anime_swagger_trap: Modern guzheng trap, street bass & fast boss drops (Sheru Bhai)
- Rotates weekly by ISO calendar week and avoids back-to-back repeats.
"""
import datetime
import json
from pathlib import Path
from typing import List, Optional

import requests

from . import config

MUSIC_POOL = [
    # --- Anime Lore / Japanese Shakuhachi & Koto (Mystery / Whisper) ---
    {
        "slug": "ishikari_lore",
        "title": "Ishikari Lore",
        "mood": "anime_lore",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Ishikari%20Lore.mp3",
    },
    {
        "slug": "senbazuru",
        "title": "Senbazuru",
        "mood": "anime_lore",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Senbazuru.mp3",
    },
    {
        "slug": "eastern_thought",
        "title": "Eastern Thought",
        "mood": "anime_lore",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Eastern%20Thought.mp3",
    },
    # --- Anime Boss Battle / Shonen Climax (Intense / Shock) ---
    {
        "slug": "black_vortex",
        "title": "Black Vortex",
        "mood": "anime_battle",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Black%20Vortex.mp3",
    },
    {
        "slug": "controlled_chaos",
        "title": "Controlled Chaos",
        "mood": "anime_battle",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Controlled%20Chaos.mp3",
    },
    {
        "slug": "heroic_age",
        "title": "Heroic Age",
        "mood": "anime_battle",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Heroic%20Age.mp3",
    },
    # --- Anime Dark Thriller / Cyberpunk / Emotional Flashback (Tense) ---
    {
        "slug": "the_escalation",
        "title": "The Escalation",
        "mood": "anime_dark_thriller",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/The%20Escalation.mp3",
    },
    {
        "slug": "crypto",
        "title": "Crypto",
        "mood": "anime_dark_thriller",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Crypto.mp3",
    },
    {
        "slug": "mourning_song",
        "title": "Mourning Song",
        "mood": "anime_dark_thriller",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Mourning%20Song.mp3",
    },
    # --- Trendy Anime Edit Trap / Guzheng Bass / Street Boss (Sheru Bhai) ---
    {
        "slug": "guzheng_city",
        "title": "Guzheng City",
        "mood": "anime_swagger_trap",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Guzheng%20City.mp3",
    },
    {
        "slug": "district_four",
        "title": "District Four",
        "mood": "anime_swagger_trap",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/District%20Four.mp3",
    },
    {
        "slug": "volatile_reaction",
        "title": "Volatile Reaction",
        "mood": "anime_swagger_trap",
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Volatile%20Reaction.mp3",
    },
]


def _iso_week_key() -> tuple[int, int]:
    iso = datetime.datetime.now(datetime.timezone.utc).isocalendar()
    return iso.year, iso.week


def _detect_story_mood(beat_meta: Optional[List[dict]]) -> str:
    """Infers the storyline's dominant anime musical mood from beat emotions & speakers."""
    if not beat_meta:
        return "anime_lore"

    speakers = [str(b.get("speaker", "")).lower() for b in beat_meta]
    emotions = [str(b.get("emotion", "")).lower() for b in beat_meta]

    if any(s in ("sheru", "opponent") for s in speakers):
        return "anime_swagger_trap"

    intense_count = sum(1 for e in emotions if e in ("intense", "shock"))
    tense_count = sum(1 for e in emotions if e == "tense")
    lore_count = sum(1 for e in emotions if e in ("whisper", "calm"))

    if intense_count >= max(2, tense_count, lore_count):
        return "anime_battle"
    if tense_count > lore_count:
        return "anime_dark_thriller"
    return "anime_lore"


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
    """Selects and caches a weekly-rotated anime track matching the storyline mood."""
    mood = _detect_story_mood(beat_meta)
    candidates = [t for t in MUSIC_POOL if t["mood"] == mood]
    if not candidates:
        candidates = MUSIC_POOL

    year, week = _iso_week_key()
    week_id = f"{year}-W{week:02d}"
    state = _load_music_state()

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
