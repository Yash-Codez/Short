"""
Multi-channel profile isolation for YouTube Shorts.
Each channel gets its own directory under channels/<slug>/ with its own
profile.json, youtube_token.json, and used_topics.json so channels never mix.
"""
import json
import re
from pathlib import Path
from typing import List, Optional

from . import config

CHANNELS_DIR = config.ROOT_DIR / "channels"

DEFAULT_PROFILES = [
    {
        "slug": "healthy_haldi",
        "name": "@healthy_haldi (Original Manga & Sheru)",
        "mode": "ai_saga",
        "use_root_files": True,
    },
    {
        "slug": "manhwa_recap",
        "name": "Manhwa Recap Channel (Clipouts)",
        "mode": "manhwa_clipouts",
        "use_root_files": False,
    },
    {
        "slug": "bigg_boss_ranking",
        "name": "@bigg_boss-rxcn (Bigg Boss Ranking)",
        "mode": "bigg_boss_ranking",
        "use_root_files": False,
    },
]


def _ensure_defaults() -> None:
    CHANNELS_DIR.mkdir(parents=True, exist_ok=True)
    for prof in DEFAULT_PROFILES:
        cdir = CHANNELS_DIR / prof["slug"]
        cdir.mkdir(parents=True, exist_ok=True)
        pfile = cdir / "profile.json"
        if not pfile.exists():
            pfile.write_text(json.dumps(prof, indent=2), encoding="utf-8")


def list_channels() -> List[dict]:
    _ensure_defaults()
    out: List[dict] = []
    for pfile in sorted(CHANNELS_DIR.glob("*/profile.json")):
        try:
            d = json.loads(pfile.read_text(encoding="utf-8"))
            if d.get("use_root_files"):
                d["has_token"] = bool(config.YT_REFRESH_TOKEN)
            else:
                d["has_token"] = get_token_path(d["slug"]).exists()
            out.append(d)
        except Exception:
            continue
    return out


def create_channel(name: str, mode: str = "manhwa_clipouts") -> dict:
    _ensure_defaults()
    slug = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_") or "channel"
    cdir = CHANNELS_DIR / slug
    cdir.mkdir(parents=True, exist_ok=True)
    prof = {
        "slug": slug,
        "name": name.strip() or slug,
        "mode": mode,
        "use_root_files": False,
    }
    (cdir / "profile.json").write_text(json.dumps(prof, indent=2), encoding="utf-8")
    prof["has_token"] = False
    return prof


def get_channel(slug: str) -> dict:
    _ensure_defaults()
    pfile = CHANNELS_DIR / (slug or "healthy_haldi") / "profile.json"
    if pfile.exists():
        return json.loads(pfile.read_text(encoding="utf-8"))
    return DEFAULT_PROFILES[0]


def get_token_path(slug: str) -> Optional[Path]:
    prof = get_channel(slug)
    if prof.get("use_root_files"):
        return None
    return CHANNELS_DIR / prof["slug"] / "youtube_token.json"


def get_used_topics_path(slug: str) -> Path:
    prof = get_channel(slug)
    if prof.get("use_root_files"):
        return config.USED_TOPICS_FILE
    return CHANNELS_DIR / prof["slug"] / "used_topics.json"
