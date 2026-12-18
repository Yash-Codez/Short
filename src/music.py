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
import re
import shutil
from pathlib import Path
from typing import List, Optional

import requests

from . import config

MUSIC_POOL = [
    # --- Phonk / Drift Phonk / Hard Trap (High-Impact Anime & Manhwa Edits) ---
    {
        "slug": "moonwalk_phonk",
        "title": "Moonwalk - Low & Slow Phonk (CC-BY)",
        "mood": "anime_battle",
        "start_sec": 12.0,
        "url": "https://archive.org/download/jamendo-525521/01-2037724-Moonwalk-Low%20_amp_%20Slow%20_Phonk%20Hip-Hop%20Beat_.mp3",
    },
    {
        "slug": "soundore_tiktok_phonk",
        "title": "Soundore - TikTok Phonk",
        "mood": "anime_battle",
        "start_sec": 14.0,
        "url": "https://archive.org/download/jamendo-612712/01-2274148-Soundore-TikTok%20Phonk.mp3",
    },
    {
        "slug": "waveloom_free_phonk",
        "title": "Waveloom - Free Phonk",
        "mood": "anime_battle",
        "start_sec": 14.0,
        "url": "https://archive.org/download/jamendo-625614/08-2302005-Waveloom-Free%20Phonk.mp3",
    },
    # --- Swagger / Hard Trap / Guzheng Bass (Sheru Bhai & Aura Edits) ---
    {
        "slug": "silent_station_car_phonk",
        "title": "Silent Station - Car Phonk Hard Trap",
        "mood": "anime_swagger_trap",
        "start_sec": 10.0,
        "url": "https://archive.org/download/jamendo-547176/01-2129007-Silent%20Station-Car%20Phonk%20Hard%20Trap%20Rap%20_Versions%201_.mp3",
    },
    {
        "slug": "guzheng_city",
        "title": "Guzheng City",
        "mood": "anime_swagger_trap",
        "start_sec": 8.0,
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Guzheng%20City.mp3",
    },
    {
        "slug": "district_four",
        "title": "District Four",
        "mood": "anime_swagger_trap",
        "start_sec": 12.0,
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/District%20Four.mp3",
    },
    # --- Dark Thriller / Phonk Suspense (Psychological & Betrayal) ---
    {
        "slug": "soundore_phonk_dark",
        "title": "Soundore - Dark Phonk",
        "mood": "anime_dark_thriller",
        "start_sec": 12.0,
        "url": "https://archive.org/download/jamendo-612712/04-2274143-Soundore-Phonk%20No%20Copyright.mp3",
    },
    {
        "slug": "waveloom_phonk_bg",
        "title": "Waveloom - Phonk Background",
        "mood": "anime_dark_thriller",
        "start_sec": 12.0,
        "url": "https://archive.org/download/jamendo-625614/04-2301998-Waveloom-Phonk%20Background.mp3",
    },
    {
        "slug": "black_vortex",
        "title": "Black Vortex",
        "mood": "anime_dark_thriller",
        "start_sec": 15.0,
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Black%20Vortex.mp3",
    },
    # --- Anime Lore / Cinematic Tension (Mystery / Samurai) ---
    {
        "slug": "ishikari_lore",
        "title": "Ishikari Lore",
        "mood": "anime_lore",
        "start_sec": 10.0,
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Ishikari%20Lore.mp3",
    },
    {
        "slug": "controlled_chaos",
        "title": "Controlled Chaos",
        "mood": "anime_lore",
        "start_sec": 16.0,
        "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Controlled%20Chaos.mp3",
    },
    {
        "slug": "volatile_reaction",
        "title": "Volatile Reaction",
        "mood": "anime_lore",
        "start_sec": 8.0,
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


def _load_custom_tracks() -> List[dict]:
    custom_file = config.DATA_DIR / "custom_music.json"
    if not custom_file.exists():
        return []
    try:
        data = json.loads(custom_file.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def list_available_tracks() -> List[dict]:
    """Returns custom tracks + built-in 12 anime tracks for the Studio UI."""
    custom = _load_custom_tracks()
    return custom + MUSIC_POOL


def add_custom_track(title: str, mood: str, source: str) -> dict:
    """Adds a user-provided MP3/WAV/M4A from a URL or local file path."""
    title = (title or "").strip() or "Custom Anime Track"
    source = (source or "").strip().strip('"')
    if not source:
        raise ValueError("Provide a direct audio URL or local file path")

    slug_base = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "custom"
    slug = f"custom_{slug_base}"
    cache_dir = config.DATA_DIR / "music_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    if source.startswith(("http://", "https://")):
        ext = Path(source.split("?")[0]).suffix.lower() or ".mp3"
        if ext not in (".mp3", ".wav", ".m4a", ".ogg"):
            ext = ".mp3"
        dest = cache_dir / f"{slug}{ext}"
        r = requests.get(source, headers={"User-Agent": "Mozilla/5.0"}, timeout=30, stream=True)
        if r.status_code != 200:
            raise RuntimeError(f"Failed to download audio ({r.status_code})")
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)
    else:
        src_path = Path(source)
        if not src_path.is_file():
            raise FileNotFoundError(f"Audio file not found: {source}")
        ext = src_path.suffix.lower() or ".mp3"
        dest = cache_dir / f"{slug}{ext}"
        shutil.copy2(src_path, dest)

    if dest.stat().st_size < 10_000:
        dest.unlink(missing_ok=True)
        raise RuntimeError("Audio file is too small or invalid")

    entry = {
        "slug": slug,
        "title": title,
        "mood": mood or "anime_lore",
        "local_file": str(dest),
        "custom": True,
    }
    custom = [t for t in _load_custom_tracks() if t.get("slug") != slug]
    custom.insert(0, entry)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (config.DATA_DIR / "custom_music.json").write_text(json.dumps(custom, indent=2), encoding="utf-8")
    return entry


def _download_track(track: dict) -> Optional[Path]:
    if track.get("local_file"):
        p = Path(track["local_file"])
        if p.is_file() and p.stat().st_size > 10_000:
            return p

    cache_dir = config.DATA_DIR / "music_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / f"{track['slug']}.mp3"
    if dest.exists() and dest.stat().st_size > 50_000:
        return dest

    url = track.get("url")
    if not url:
        return None
    try:
        r = requests.get(
            url,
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


def get_storyline_music(
    beat_meta: Optional[List[dict]] = None,
    selected_slug: Optional[str] = None,
) -> Optional[dict]:
    """Selects and caches a weekly-rotated anime track matching the storyline mood,
    or a specific track selected in the Control Studio."""
    if selected_slug == "off":
        return None

    all_tracks = list_available_tracks()
    year, week = _iso_week_key()
    week_id = f"{year}-W{week:02d}"

    if selected_slug and selected_slug != "auto":
        chosen = next((t for t in all_tracks if t.get("slug") == selected_slug), None)
        if chosen:
            path = _download_track(chosen)
            if path is not None:
                return {
                    "path": path,
                    "title": chosen["title"],
                    "mood": chosen.get("mood", "custom"),
                    "start_sec": float(chosen.get("start_sec", 0.0)),
                    "week": week_id,
                    "attribution": "" if chosen.get("custom") else f"Music: \"{chosen['title']}\" (Free Royalty-Free)",
                }

    mood = _detect_story_mood(beat_meta)
    candidates = [t for t in all_tracks if t.get("mood") == mood]
    if not candidates:
        candidates = all_tracks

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
                "start_sec": float(track.get("start_sec", 0.0)),
                "week": week_id,
                "attribution": "" if track.get("custom") else f"Music: \"{track['title']}\" (Free Royalty-Free)",
            }
    return None
