"""
Scrapes real Bigg Boss funny moment clips via yt-dlp, deduplicates them in
channels/bigg_boss_ranking/used_clips.json, and slices 5 crisp 8-10s highlight clips.
"""
import json
import random
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from src import config

RANKING_DIR = config.ROOT_DIR / "channels" / "bigg_boss_ranking"
USED_CLIPS_FILE = RANKING_DIR / "used_clips.json"


def _load_used_ids() -> set:
    if not USED_CLIPS_FILE.exists():
        return set()
    try:
        return set(json.loads(USED_CLIPS_FILE.read_text(encoding="utf-8")))
    except Exception:
        return set()


def _save_used_ids(used: set) -> None:
    RANKING_DIR.mkdir(parents=True, exist_ok=True)
    USED_CLIPS_FILE.write_text(json.dumps(sorted(used), indent=2), encoding="utf-8")


def _probe_duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(json.loads(r.stdout)["format"]["duration"])


OFFICIAL_CHANNEL_KEYWORDS = ("jiohotstar", "colors", "viacom", "endemol", "bigg boss")


def search_and_slice_clips(
    out_dir: Path,
    query: str = "bigg boss 20 funny moments jiohotstar",
    count: int = 5,
    clip_len: float = 4.6,
    official_only: bool = True,
) -> List[dict]:
    """Downloads short vertical Bigg Boss funny moment candidates via yt-dlp
    and trims them into crisp 4-10s highlight clips. When official_only=True,
    prefers official JioHotstar / Colors HD uploads with no fan-edit watermarks."""
    out_dir.mkdir(parents=True, exist_ok=True)
    used = _load_used_ids()

    # Fetch search candidates using yt-dlp flat JSON (fast, zero download)
    meta_cmd = [
        sys.executable, "-m", "yt_dlp",
        f"ytsearch25:{query}",
        "--flat-playlist",
        "--dump-single-json",
        "--no-warnings",
    ]
    proc = subprocess.run(meta_cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp search failed: {proc.stderr[-400:]}")
    entries = json.loads(proc.stdout).get("entries", [])

    candidates = []
    fallback = []
    for e in entries:
        vid = e.get("id")
        dur = float(e.get("duration") or 0)
        title = (e.get("title") or "").strip()
        channel = (e.get("channel") or e.get("uploader") or "").strip()
        if not vid or vid in used:
            continue
        ch_low = channel.lower()
        is_official = any(k in ch_low for k in ("jiohotstar", "colors", "viacom", "endemol"))
        item = {"id": vid, "title": title, "channel": channel, "duration": dur, "is_official": is_official}
        if 12 <= dur <= 120:
            if is_official:
                candidates.append(item)
            elif not official_only:
                fallback.append(item)
    if not official_only and len(candidates) < count:
        candidates.extend(fallback)
    if len(candidates) < count:
        for e in entries:
            vid = e.get("id")
            channel = (e.get("channel") or e.get("uploader") or "").strip()
            is_official = any(k in channel.lower() for k in ("jiohotstar", "colors", "viacom", "endemol"))
            if official_only and not is_official:
                continue
            if vid and vid not in used and not any(c["id"] == vid for c in candidates):
                candidates.append({
                    "id": vid,
                    "title": (e.get("title") or "").strip(),
                    "channel": channel,
                    "duration": float(e.get("duration") or 30),
                    "is_official": is_official,
                })

    if len(candidates) == 0:
        print(f"      [scraper] 0 candidates matched query='{query}' (entries={len(entries)}, official_only={official_only})", flush=True)

    selected: List[dict] = []
    for idx, c in enumerate(candidates):
        if len(selected) >= count:
            break
        raw_path = out_dir / f"raw_{idx:02d}_{c['id']}.mp4"
        clip_path = out_dir / f"clip_{len(selected):02d}.mp4"
        dl_cmd = [
            sys.executable, "-m", "yt_dlp",
            f"https://www.youtube.com/watch?v={c['id']}",
            "--extractor-args", "youtube:player_client=android,ios,web",
            "-f", "bestvideo[height<=1280][ext=mp4]+bestaudio[ext=m4a]/best[height<=1280][ext=mp4]/best",
            "--merge-output-format", "mp4",
            "--no-playlist",
            "--no-warnings",
            "-o", str(raw_path),
        ]
        try:
            dl = subprocess.run(dl_cmd, capture_output=True, text=True, timeout=90)
        except subprocess.TimeoutExpired:
            print(f"      [scraper] timeout downloading {c['id']}", flush=True)
            continue
        if dl.returncode != 0 or not raw_path.exists() or raw_path.stat().st_size < 50_000:
            err_tail = (dl.stderr or "").strip().splitlines()
            print(f"      [scraper] skip {c['id']} rc={dl.returncode}: {err_tail[-1] if err_tail else 'small/missing file'}", flush=True)
            continue

        try:
            full_dur = _probe_duration(raw_path)
        except Exception:
            continue

        target_len = min(clip_len, max(6.0, full_dur - 1.0))
        # Skip first 0.5s-1.5s to jump right into action/dialogue
        start_sec = 0.8 if full_dur <= 18 else min(max(1.5, full_dur * 0.22), max(0.0, full_dur - target_len - 0.5))

        trim_cmd = [
            "ffmpeg", "-y",
            "-ss", f"{start_sec:.2f}",
            "-t", f"{target_len:.2f}",
            "-i", str(raw_path),
            "-vf", "fps=30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            str(clip_path),
        ]
        tr = subprocess.run(trim_cmd, capture_output=True, text=True)
        if tr.returncode != 0 or not clip_path.exists():
            continue

        used.add(c["id"])
        selected.append({
            "video_id": c["id"],
            "title": c["title"],
            "channel": c.get("channel", ""),
            "path": clip_path,
            "duration": round(target_len, 2),
        })

    if selected:
        _save_used_ids(used)
    return selected
