"""
Free Manga/Manhwa Scraper & Auto-Panel Clipper (MangaDex Public API, zero key).
Downloads chapter pages and slices them along white/black panel gutters into
clean individual panel clipouts for 30-35s Manhwa Force-style recap Shorts.
"""
import sys
from pathlib import Path
from typing import List, Optional

import requests
from PIL import Image, ImageStat

from . import config

KUMIKO_DIR = config.ROOT_DIR / "third_party" / "kumiko_repo"

MANGADEX_API = "https://api.mangadex.org"
HEADERS = {"User-Agent": "ShortMangaRecap/1.0 (educational-recap-studio)"}


def search_manga(query: str, limit: int = 8) -> List[dict]:
    """Searches MangaDex for manga/manhwa titles and returns clean metadata."""
    r = requests.get(
        f"{MANGADEX_API}/manga",
        params={
            "title": query.strip(),
            "limit": limit,
            "order[followedCount]": "desc",
            "availableTranslatedLanguage[]": ["en"],
            "hasAvailableChapters": "true",
            "contentRating[]": ["safe", "suggestive"],
        },
        headers=HEADERS,
        timeout=15,
    )
    r.raise_for_status()
    out: List[dict] = []
    for item in r.json().get("data", []):
        attr = item.get("attributes", {})
        titles = attr.get("title", {})
        title = titles.get("en") or next(iter(titles.values()), "Unknown")
        descs = attr.get("description", {})
        desc = descs.get("en") or next(iter(descs.values()), "")
        tags = [
            t.get("attributes", {}).get("name", {}).get("en", "")
            for t in attr.get("tags", [])
        ]
        out.append({
            "id": item["id"],
            "title": title,
            "description": desc[:600],
            "tags": [t for t in tags if t][:6],
            "demographic": attr.get("publicationDemographic") or "action",
        })
    return out


def fetch_chapter_pages(
    manga_id: str,
    out_dir: Path,
    chapter_index: int = 0,
    max_pages: int = 8,
) -> List[Path]:
    """Fetches English chapter pages from MangaDex@Home (data-saver for speed)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    feed = requests.get(
        f"{MANGADEX_API}/manga/{manga_id}/feed",
        params={
            "translatedLanguage[]": ["en"],
            "order[chapter]": "asc",
            "limit": 20,
            "contentRating[]": ["safe", "suggestive"],
        },
        headers=HEADERS,
        timeout=15,
    )
    feed.raise_for_status()
    chapters = [c for c in feed.json().get("data", []) if int(c.get("attributes", {}).get("pages", 0) or 0) > 0]
    if not chapters:
        raise RuntimeError("No readable English chapters found on MangaDex for this title.")

    chosen = chapters[min(chapter_index, len(chapters) - 1)]
    chap_id = chosen["id"]

    srv = requests.get(f"{MANGADEX_API}/at-home/server/{chap_id}", headers=HEADERS, timeout=15)
    srv.raise_for_status()
    sdata = srv.json()
    base_url = sdata["baseUrl"]
    ch_hash = sdata["chapter"]["hash"]
    files = sdata["chapter"].get("dataSaver") or sdata["chapter"].get("data") or []
    quality = "data-saver" if sdata["chapter"].get("dataSaver") else "data"

    saved: List[Path] = []
    for idx, fname in enumerate(files[:max_pages]):
        img_url = f"{base_url}/{quality}/{ch_hash}/{fname}"
        dest = out_dir / f"page_{idx:02d}{Path(fname).suffix or '.jpg'}"
        resp = requests.get(img_url, headers=HEADERS, timeout=20)
        if resp.status_code == 200 and len(resp.content) > 5000:
            dest.write_bytes(resp.content)
            saved.append(dest)
    return saved


def slice_panels_from_pages(
    page_paths: List[Path],
    out_dir: Path,
    target_count: int = 14,
) -> List[Path]:
    """Uses njean42/kumiko (OpenCV contour & LSD segment panel detection) to
    extract clean, reading-order manga/manhwa panel cutouts."""
    out_dir.mkdir(parents=True, exist_ok=True)
    panels: List[Path] = []

    if str(KUMIKO_DIR) not in sys.path:
        sys.path.insert(0, str(KUMIKO_DIR))
    from kumikolib import Kumiko

    for page_path in page_paths:
        if len(panels) >= target_count:
            break
        try:
            kumiko = Kumiko({"min_panel_size_ratio": 0.12, "panel_expansion": False})
            kumiko.parse_images([str(page_path)])
            infos = kumiko.get_infos()
            bboxes = infos[-1].get("panels", []) if infos else []
            with Image.open(page_path) as im:
                rgb = im.convert("RGB")
                pw, ph = rgb.size
        except Exception:
            continue

        if not bboxes:
            bboxes = [[0, 0, pw, ph]]

        for x, y, w, h in bboxes:
            if len(panels) >= target_count:
                break
            if w < 240 or h < 240:
                continue
            crop = rgb.crop((x, y, x + w, y + h))
            if max(ImageStat.Stat(crop).stddev) < 16.0:
                continue

            # For very tall vertical webtoon panels, split into 2 overlapping 9:16-friendly cutouts
            if h > w * 1.95 and len(panels) + 1 < target_count:
                win_h = int(w * 1.45)
                for y_off in (0, max(0, h - win_h)):
                    sub = crop.crop((0, y_off, w, min(h, y_off + win_h)))
                    dest = out_dir / f"panel_{len(panels):02d}.png"
                    sub.save(dest, format="PNG")
                    panels.append(dest)
            else:
                dest = out_dir / f"panel_{len(panels):02d}.png"
                crop.save(dest, format="PNG")
                panels.append(dest)

    if not panels and page_paths:
        for idx, p in enumerate(page_paths[:target_count]):
            dest = out_dir / f"panel_{idx:02d}.png"
            with Image.open(p) as im:
                im.convert("RGB").save(dest, format="PNG")
            panels.append(dest)

    return panels
