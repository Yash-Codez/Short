"""
Free Manga/Manhwa Scraper & Auto-Panel Clipper (MangaDex Public API, zero key).
Downloads chapter pages and slices them along white/black panel gutters into
clean individual panel clipouts for 30-35s Manhwa Force-style recap Shorts.
"""
from pathlib import Path
from typing import List, Optional

import requests
from PIL import Image, ImageStat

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


def _split_1d_gutters(std_vals: List[float], min_span: int, var_thresh: float = 18.0) -> List[tuple[int, int]]:
    """Finds contiguous content bands separated by uniform white/black gutters."""
    bands: List[tuple[int, int]] = []
    start: Optional[int] = None
    gap = 0
    max_gap = 10  # bridge tiny linework gaps inside a single panel

    for i, val in enumerate(std_vals):
        if val > var_thresh:
            if start is None:
                start = i
            gap = 0
        else:
            if start is not None:
                gap += 1
                if gap > max_gap:
                    end = i - gap
                    if end - start >= min_span:
                        bands.append((start, end))
                    start = None
                    gap = 0
    if start is not None:
        end = len(std_vals) - 1
        if end - start >= min_span:
            bands.append((start, end))
    return bands


def _row_col_std(gray: Image.Image, horizontal: bool = True) -> List[float]:
    """Fast pure-Pillow row or column standard deviation on a downscaled grayscale image."""
    w, h = gray.size
    if horizontal:
        small = gray.resize((min(120, w), h))
        sw, sh = small.size
        px = list(small.getdata())
        out = []
        for y in range(sh):
            row = px[y * sw:(y + 1) * sw]
            mean = sum(row) / sw
            var = sum((v - mean) ** 2 for v in row) / sw
            out.append(var ** 0.5)
        return out
    else:
        small = gray.resize((w, min(120, h)))
        sw, sh = small.size
        px = list(small.getdata())
        out = []
        for x in range(sw):
            col = px[x::sw]
            mean = sum(col) / sh
            var = sum((v - mean) ** 2 for v in col) / sh
            out.append(var ** 0.5)
        return out


def slice_panels_from_pages(
    page_paths: List[Path],
    out_dir: Path,
    target_count: int = 14,
) -> List[Path]:
    """Automatically slices manga/manhwa pages along panel gutters into
    individual high-contrast panel clipouts."""
    out_dir.mkdir(parents=True, exist_ok=True)
    panels: List[Path] = []

    for page_path in page_paths:
        if len(panels) >= target_count:
            break
        try:
            with Image.open(page_path) as im:
                rgb = im.convert("RGB")
                gray = rgb.convert("L")
        except Exception:
            continue

        w, h = rgb.size
        if h < 200 or w < 200:
            continue

        row_std = _row_col_std(gray, horizontal=True)
        y_bands = _split_1d_gutters(row_std, min_span=max(140, int(h * 0.12)))
        if not y_bands:
            y_bands = [(0, h)]

        for y0, y1 in y_bands:
            if len(panels) >= target_count:
                break
            strip_gray = gray.crop((0, y0, w, y1))
            col_std = _row_col_std(strip_gray, horizontal=False)
            x_bands = _split_1d_gutters(col_std, min_span=max(140, int(w * 0.25)))
            if not x_bands:
                x_bands = [(0, w)]

            for x0, x1 in x_bands:
                if len(panels) >= target_count:
                    break
                panel = rgb.crop((x0, y0, x1, y1))
                if max(ImageStat.Stat(panel).stddev) < 16.0:
                    continue
                dest = out_dir / f"panel_{len(panels):02d}.png"
                panel.save(dest, format="PNG")
                panels.append(dest)

    # Fallback if a single page had no detectable gutters
    if not panels and page_paths:
        for idx, p in enumerate(page_paths[:target_count]):
            dest = out_dir / f"panel_{idx:02d}.png"
            with Image.open(p) as im:
                im.convert("RGB").save(dest, format="PNG")
            panels.append(dest)

    return panels
