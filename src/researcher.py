"""
Scrapes REAL viral YouTube Shorts (titles, view counts, durations, and spoken
transcripts/opening hooks) + YouTube Autocomplete + niche Reddit story feeds,
and distills them via Gemini into original, high-retention Shorts premises in
data/researched_topics.json + data/competitor_benchmarks.json.

Run: python -m src.researcher
"""
import html
import json
import random
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import List, Optional

import requests
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from . import config

REDDIT_FEEDS = [
    "https://www.reddit.com/r/WritingPrompts/top.json?t=day&limit=8",
    "https://www.reddit.com/r/nosleep/top.json?t=week&limit=6",
    "https://www.reddit.com/r/manga/top.json?t=week&limit=6",
]

# Primary competitor channel(s) tracked directly on every research run
COMPETITOR_CHANNELS = [
    ("Primary Competitor (@s6ayxx9)", "https://www.youtube.com/@s6ayxx9/shorts"),
]

# (niche_bucket, search_query, sp_filter)
# EgIYAQ%3D%3D = Short (<4 min), EgQIAxgB = This week, EgQIBBgB = This month
YT_SHORTS_QUERIES = [
    ("Dark Manga", "manga recap #shorts", "EgIYAQ%3D%3D"),
    ("Dark Manga", "dark manga story #shorts", "EgIYAQ%3D%3D"),
    ("Dark Manga", "manhwa story explained #shorts", "EgQIAxgB"),
    ("Sheru Bhai", "sheru bhai #shorts", "EgIYAQ%3D%3D"),
    ("Sheru Bhai", "ai animal story hindi #shorts", "EgIYAQ%3D%3D"),
    ("Untold Warrior", "anime what if #shorts", "EgIYAQ%3D%3D"),
    ("Untold Warrior", "untold warrior story #shorts", "EgIYAQ%3D%3D"),
]

NOISE_KEYWORDS = ("tv serial", "full episode", "episode ", "live stream", "reaction mashup", "trailer")


def _parse_card_views(text: str) -> int:
    m = re.search(r"([\d,.]+)\s*(thousand|million|billion|[KMB])?\s*views?", text, re.IGNORECASE)
    if not m:
        return 0
    num = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").lower()
    mult = {
        "k": 1_000, "thousand": 1_000,
        "m": 1_000_000, "million": 1_000_000,
        "b": 1_000_000_000, "billion": 1_000_000_000,
    }.get(unit, 1)
    return int(num * mult)


def _clean_card_title(acc: str) -> str:
    # Strip trailing ", 11 thousand views - play Short"
    cleaned = re.sub(r",\s*(?:[\d,.]+\s*(?:thousand|million|billion|[KMB])?\s*views?|no views).*$", "", acc, flags=re.IGNORECASE)
    return cleaned.strip()[:110]


def _extract_yt_short_cards(query_or_url: str, sp: str = "", limit: int = 5) -> List[dict]:
    """Extracts Short IDs + fallback card metadata from YouTube search or channel /shorts."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "CONSENT=YES+cb; SOCS=CAESHAgBEhJnd3NfMjAyMzA4MTAtMF9SQzIaAmVuIAEaBgiA_LyaBg",
    }
    if query_or_url.startswith("http"):
        url = query_or_url
    else:
        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query_or_url)}&sp={sp}"
    r = requests.get(url, headers=headers, timeout=15)
    if r.status_code != 200:
        return []
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", r.text)
    if not m:
        return []
    data = json.loads(m.group(1))

    cards: List[dict] = []
    seen = set()

    def walk(obj):
        if len(cards) >= limit:
            return
        if isinstance(obj, dict):
            if "shortsLockupViewModel" in obj:
                s = obj["shortsLockupViewModel"]
                vid = s.get("onTap", {}).get("innertubeCommand", {}).get("reelWatchEndpoint", {}).get("videoId", "")
                acc = s.get("accessibilityText", "")
                if vid and vid not in seen:
                    seen.add(vid)
                    cards.append({
                        "video_id": vid,
                        "title": _clean_card_title(acc),
                        "views": _parse_card_views(acc),
                        "views_text": acc,
                    })
            elif "videoRenderer" in obj:
                v = obj["videoRenderer"]
                vid = v.get("videoId", "")
                title = "".join(x.get("text", "") for x in v.get("title", {}).get("runs", []))
                ch = "".join(x.get("text", "") for x in v.get("ownerText", {}).get("runs", []))
                vw = v.get("viewCountText", {}).get("simpleText", "") or v.get("shortViewCountText", {}).get("simpleText", "")
                if vid and vid not in seen and not any(k in title.lower() for k in NOISE_KEYWORDS):
                    seen.add(vid)
                    cards.append({
                        "video_id": vid,
                        "title": title[:110],
                        "channel": ch,
                        "views": _parse_card_views(vw),
                        "views_text": vw,
                    })
            for val in obj.values():
                walk(val)
        elif isinstance(obj, list):
            for val in obj:
                walk(val)

    walk(data)
    return cards[:limit]


def _fetch_short_details_and_transcript(vid: str) -> Optional[dict]:
    """Uses YouTube innertube ANDROID player API to fetch exact views, duration,
    channel, and spoken transcript/opening hook for a Short (zero API key)."""
    try:
        r = requests.post(
            "https://www.youtube.com/youtubei/v1/player",
            json={
                "context": {"client": {"clientName": "ANDROID", "clientVersion": "20.10.38"}},
                "videoId": vid,
            },
            timeout=10,
        )
        if r.status_code != 200:
            return None
        d = r.json()
        vd = d.get("videoDetails", {})
        title = vd.get("title", "").strip()
        channel = vd.get("author", "").strip()
        views = int(vd.get("viewCount", 0) or 0)
        duration = int(vd.get("lengthSeconds", 0) or 0)

        if not title or not channel:
            return None
        if duration > 150 or any(k in title.lower() for k in NOISE_KEYWORDS):
            return None

        transcript = ""
        opening_hook = ""
        caps = d.get("captions", {}).get("playerCaptionsTracklistRenderer", {}).get("captionTracks", [])
        if caps:
            track = next((c for c in caps if c.get("languageCode") in ("en", "hi")), caps[0])
            cr = requests.get(track["baseUrl"], timeout=10)
            if cr.status_code == 200 and cr.text.strip():
                try:
                    root = ET.fromstring(cr.text)
                    lines = [
                        html.unescape("".join(el.itertext())).strip()
                        for el in (root.findall(".//text") + root.findall(".//p"))
                    ]
                    transcript = re.sub(r"\s+", " ", " ".join(x for x in lines if x)).strip()
                    words = transcript.split()
                    opening_hook = " ".join(words[:22])
                except ET.ParseError:
                    pass

        return {
            "video_id": vid,
            "channel": channel,
            "title": title[:110],
            "views": views,
            "views_formatted": f"{views:,} views",
            "duration_sec": duration,
            "url": f"https://youtube.com/shorts/{vid}",
            "opening_hook": opening_hook,
            "transcript_excerpt": transcript[:550],
        }
    except Exception:
        return None


def scrape_yt_benchmarks() -> List[dict]:
    """Scrapes primary competitor @s6ayxx9 Shorts + real niche YouTube Shorts
    (channel, views, duration, opening hook & transcript)."""
    competitor_results: List[dict] = []
    niche_results: List[dict] = []
    seen_vids = set()

    # 1. Primary competitor channel (@s6ayxx9)
    for label, ch_url in COMPETITOR_CHANNELS:
        try:
            cards = _extract_yt_short_cards(ch_url, limit=10)
            for card in cards:
                vid = card["video_id"]
                if vid in seen_vids:
                    continue
                seen_vids.add(vid)
                info = _fetch_short_details_and_transcript(vid)
                if not info and card.get("title"):
                    views = int(card.get("views", 0) or 0)
                    info = {
                        "video_id": vid,
                        "channel": "@s6ayxx9",
                        "title": card["title"],
                        "views": views,
                        "views_formatted": f"{views:,} views" if views else card.get("views_text", "")[:40],
                        "duration_sec": 20,
                        "url": f"https://youtube.com/shorts/{vid}",
                        "hashtags": re.findall(r"#\w+", card["title"]),
                        "opening_hook": "",
                        "transcript_excerpt": "",
                    }
                if info:
                    info["niche"] = label
                    info["niche_query"] = ch_url
                    competitor_results.append(info)
        except Exception:
            continue

    # 2. Broad niche Shorts queries
    for niche, query, sp in YT_SHORTS_QUERIES:
        try:
            cards = _extract_yt_short_cards(query, sp, limit=4)
            for card in cards:
                vid = card["video_id"]
                if vid in seen_vids:
                    continue
                seen_vids.add(vid)
                info = _fetch_short_details_and_transcript(vid)
                if not info and card.get("title"):
                    # Fallback for datacenter IPs where player API returns LOGIN_REQUIRED
                    views = int(card.get("views", 0) or 0)
                    info = {
                        "video_id": vid,
                        "channel": card.get("channel") or f"YouTube Shorts ({niche})",
                        "title": card["title"],
                        "views": views,
                        "views_formatted": f"{views:,} views" if views else card.get("views_text", "")[:40],
                        "duration_sec": 60,
                        "url": f"https://youtube.com/shorts/{vid}",
                        "hashtags": re.findall(r"#\w+", card["title"]),
                        "opening_hook": "",
                        "transcript_excerpt": "",
                    }
                if info:
                    info["niche"] = niche
                    info["niche_query"] = query
                    niche_results.append(info)
        except Exception:
            continue

    competitor_results.sort(key=lambda x: x.get("views", 0), reverse=True)
    niche_results.sort(key=lambda x: (1 if x.get("transcript_excerpt") else 0, x.get("views", 0)), reverse=True)
    results = (competitor_results[:8] + niche_results[:12])[:20]

    if results:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        config.COMPETITOR_BENCHMARKS_FILE.write_text(
            json.dumps(
                {
                    "scraped_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "primary_competitor": "https://www.youtube.com/@s6ayxx9",
                    "benchmarks": results,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    return results


class ResearchedIdea(BaseModel):
    label: str = Field(description="2-4 word catchy topic label for the Knowledge Graph")
    niche: str = Field(description="One of: Dark Manga, Sheru Bhai, Untold Warrior")
    premise: str = Field(description="1-2 sentence original Shorts story premise inspired by real viral Shorts hooks & story signals")
    opening_line: str = Field(description="Punchy <15 word cold-open hook line modeled on top scraped Shorts transcripts")
    hook_style: str = Field(description="One of: forbidden_rule, paradox, countdown, betrayal, cold_open")
    trend_source: str = Field(description="Exact real competitor Short channel + view count or Reddit/YT signal supporting this idea")
    score: int = Field(description="Viral potential score 1-100 based on competitor views & hook strength")


class ResearchBatch(BaseModel):
    ideas: List[ResearchedIdea] = Field(description="10-12 diverse, high-retention original Shorts ideas")


def _fetch_raw_trends() -> List[str]:
    headers = {"User-Agent": "ShortResearcher/1.0 (educational automation)"}
    headlines: List[str] = []

    for url in REDDIT_FEEDS:
        try:
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code == 200:
                children = r.json().get("data", {}).get("children", [])
                for c in children[:6]:
                    title = c.get("data", {}).get("title", "").strip()
                    if title:
                        headlines.append(f"[Reddit StoryTrend] {title[:150]}")
        except Exception:
            pass

    return headlines


def load_researched_topics() -> List[dict]:
    if not config.RESEARCHED_TOPICS_FILE.exists():
        return []
    try:
        data = json.loads(config.RESEARCHED_TOPICS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_researched_topics(items: List[dict]) -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.RESEARCHED_TOPICS_FILE.write_text(
        json.dumps(items, indent=2), encoding="utf-8"
    )


def load_curated_topics() -> List[dict]:
    path = config.DATA_DIR / "curated_topics.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def pick_curated_topic(category: Optional[str] = None, mark_used: bool = True) -> Optional[dict]:
    items = load_curated_topics()
    if not items:
        return None
    pool = [x for x in items if not x.get("used")]
    if not pool:
        pool = items
    if category:
        cat_pool = [x for x in pool if category.lower() in x.get("category", "").lower()]
        if cat_pool:
            pool = cat_pool
    chosen = random.choice(pool)
    if mark_used:
        for x in items:
            if x.get("title") == chosen.get("title"):
                x["used"] = True
                break
        (config.DATA_DIR / "curated_topics.json").write_text(json.dumps(items, indent=2), encoding="utf-8")
    return chosen


def pick_random_topic(mark_used: bool = True) -> Optional[dict]:
    items = load_researched_topics()
    if not items:
        return None
    unused = [x for x in items if not x.get("used")]
    pool = unused or items
    chosen = random.choice(pool)
    if mark_used:
        for x in items:
            if x.get("label") == chosen.get("label"):
                x["used"] = True
                break
        save_researched_topics(items)
    return chosen


def _fetch_autocomplete_clusters() -> List[str]:
    """Queries Google/YouTube suggest API for real viewer search sub-questions."""
    seeds = ["manga story", "sheru bhai", "anime what if", "manhwa recap"]
    clusters: List[str] = []
    for q in seeds:
        try:
            r = requests.get(
                "https://suggestqueries.google.com/complete/search",
                params={"client": "firefox", "ds": "yt", "q": q},
                timeout=8,
            )
            if r.status_code == 200:
                suggestions = r.json()[1][:5]
                for s in suggestions:
                    clusters.append(f"[YT Search] {s}")
        except Exception:
            pass
    return clusters


def build_knowledge_graph(ideas: List[dict], benchmarks: List[dict]) -> dict:
    """Builds an InfraNodus/Obsidian-style Knowledge Graph (nodes + edges)
    linking Channel -> 3 Niche Hubs -> Competitor Channels & Researched Ideas."""
    nodes = [{"id": "root", "label": "Your Channel", "kind": "root", "x": 50, "y": 50}]
    edges = []

    niche_hubs = {
        "Dark Manga": {"id": "hub_manga", "x": 22, "y": 28},
        "Sheru Bhai": {"id": "hub_sheru", "x": 78, "y": 28},
        "Untold Warrior": {"id": "hub_warrior", "x": 50, "y": 80},
    }
    for name, meta in niche_hubs.items():
        nodes.append({"id": meta["id"], "label": name, "kind": "hub", "x": meta["x"], "y": meta["y"]})
        edges.append({"from": "root", "to": meta["id"]})

    seen_ch = set()
    ch_coords = [(10, 14), (34, 12), (66, 12), (90, 14)]
    ch_idx = 0
    for b in benchmarks:
        ch = b.get("channel", "")
        if not ch or ch in seen_ch or ch_idx >= len(ch_coords):
            continue
        seen_ch.add(ch)
        cx, cy = ch_coords[ch_idx]
        nid = f"ch_{ch_idx}"
        vw = b.get("views_formatted") or str(b.get("views", ""))
        nodes.append({"id": nid, "label": f"{ch[:18]} ({vw})", "kind": "channel", "x": cx, "y": cy})
        niche = b.get("niche", "Dark Manga")
        hub_id = niche_hubs.get(niche, niche_hubs["Dark Manga"])["id"]
        edges.append({"from": hub_id, "to": nid})
        ch_idx += 1

    offsets = [(-12, 16), (12, 16), (-14, -14), (14, -14), (0, 22)]
    hub_counts = {"hub_manga": 0, "hub_sheru": 0, "hub_warrior": 0}
    for i, it in enumerate(ideas[:10]):
        niche = it.get("niche", "Dark Manga")
        hub = niche_hubs.get(niche, niche_hubs["Dark Manga"])
        hid = hub["id"]
        idx = hub_counts[hid]
        hub_counts[hid] = idx + 1
        dx, dy = offsets[idx % len(offsets)]
        nx = max(8, min(92, hub["x"] + dx))
        ny = max(14, min(90, hub["y"] + dy))
        nid = f"idea_{i}"
        nodes.append({
            "id": nid,
            "label": it["label"],
            "kind": "idea",
            "x": nx,
            "y": ny,
            "idea_index": i,
            "score": it.get("score", 80),
        })
        edges.append({"from": hid, "to": nid})

    graph = {"nodes": nodes, "edges": edges}
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.KNOWLEDGE_GRAPH_FILE.write_text(json.dumps(graph, indent=2), encoding="utf-8")
    return graph


def run_research() -> List[dict]:
    benchmarks = scrape_yt_benchmarks()
    raw = _fetch_raw_trends()
    yt_queries = _fetch_autocomplete_clusters()

    bench_lines = []
    for b in benchmarks[:10]:
        line = f"[Real YT Short | {b['niche']}] {b['channel']} ({b['views_formatted']}, {b['duration_sec']}s): {b['title']}"
        if b.get("opening_hook"):
            line += f"\n  Opening Hook: \"{b['opening_hook']}\""
        if b.get("transcript_excerpt"):
            line += f"\n  Script Excerpt: \"{b['transcript_excerpt'][:260]}\""
        bench_lines.append(line)

    raw_text = "\n".join((bench_lines + yt_queries + raw)[:36]) if (bench_lines or yt_queries or raw) else "General viral dark fantasy, betrayal, and survival twists."

    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    prompt = (
        "You are the lead viral YouTube Shorts researcher & script strategist.\n"
        "OUR ONLY PRIMARY COMPETITOR: https://www.youtube.com/@s6ayxx9 (manhwa/anime edits, "
        "15-31s punchy ego/mindset/matchup Shorts like 'Agree Or Not', 'It's Me Vs Me', 'Bro Thinking He Is Main Character').\n"
        "CHANNEL NICHES (strictly align every idea to one of these 3 niches):\n"
        "1. Dark Manga (Original dark-fantasy / manhwa-style thriller stories, curses, betrayals, 'Agree Or Not' twists).\n"
        "2. Sheru Bhai (Hinglish anthropomorphic lion mafia/street-comedy boss reels).\n"
        "3. Untold Warrior (Mythic anime action duels, main-character energy, underdog vs god clashes).\n\n"
        "Study @s6ayxx9's top Shorts & transcripts below. Notice how winning Shorts:\n"
        "- Open in-media-res with immediate conflict, ego/mindset clash, or a shocking reversal in <12 words.\n"
        "- Use provocative, debate-sparking titles ('Agree Or Not', 'Wrong Question', 'Main Character').\n"
        "Invent 10-12 100% ORIGINAL high-retention Shorts premises + cold-open hook lines to outperform @s6ayxx9.\n"
        "NEVER use copyrighted character names or copy stories verbatim.\n\n"
        f"Live scraped @s6ayxx9 + niche Shorts signals:\n{raw_text}\n\n"
        "Return JSON matching ResearchBatch."
    )
    gen_config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=ResearchBatch,
        temperature=1.0,
    )

    resp = None
    for model_name in config.GEMINI_MODEL_CANDIDATES:
        try:
            resp = client.models.generate_content(model=model_name, contents=prompt, config=gen_config)
            break
        except Exception:
            continue
    if resp is None:
        raise RuntimeError("All Gemini models failed during research")

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    existing = load_researched_topics()
    seen = {x.get("label", "").lower() for x in existing}
    added = 0
    for idea in resp.parsed.ideas:
        if idea.label.lower() not in seen:
            existing.insert(0, {**idea.model_dump(), "used": False, "researched_at": now})
            seen.add(idea.label.lower())
            added += 1
    save_researched_topics(existing[:60])
    build_knowledge_graph(existing[:60], benchmarks)
    build_gap_analysis(benchmarks)
    print(f"[researcher] Scraped {len(benchmarks)} real Shorts, added {added} new ideas (total {len(existing[:60])}) + Knowledge Graph + Gap Analysis")
    return existing[:60]


def build_gap_analysis(benchmarks: List[dict]) -> dict:
    """Computes a strictly factual comparison between @healthy_haldi and @s6ayxx9
    so Hermes cites real numbers and extracts concrete title/hashtag/hook wins."""
    ours: List[dict] = []
    if config.YT_STATS_FILE.exists():
        try:
            ours = json.loads(config.YT_STATS_FILE.read_text(encoding="utf-8")).get("videos", [])
        except Exception:
            ours = []

    comp = [b for b in benchmarks if "@s6ayxx9" in b.get("niche", "") or "@s6ayxx9" in b.get("channel", "")]
    our_views = [int(v.get("views", 0) or 0) for v in ours]
    comp_views = [int(b.get("views", 0) or 0) for b in comp]

    tag_counts: dict = {}
    for b in comp:
        for tag in re.findall(r"#\w+", b.get("title", "")):
            tl = tag.lower()
            tag_counts[tl] = tag_counts.get(tl, 0) + 1
    top_tags = [k for k, _ in sorted(tag_counts.items(), key=lambda kv: kv[1], reverse=True)[:8]]

    gap = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "our_channel": {
            "handle": "@healthy_haldi",
            "videos_sampled": len(ours),
            "avg_views": round(sum(our_views) / max(1, len(our_views)), 1),
            "top_videos": sorted(ours, key=lambda x: int(x.get("views", 0) or 0), reverse=True)[:3],
            "lowest_videos": sorted(ours, key=lambda x: int(x.get("views", 0) or 0))[:3],
        },
        "competitor": {
            "handle": "@s6ayxx9",
            "videos_sampled": len(comp),
            "avg_views": round(sum(comp_views) / max(1, len(comp_views)), 1),
            "top_videos": sorted(comp, key=lambda x: int(x.get("views", 0) or 0), reverse=True)[:5],
            "winning_hashtags": top_tags,
        },
    }
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (config.DATA_DIR / "gap_analysis.json").write_text(json.dumps(gap, indent=2), encoding="utf-8")
    return gap


if __name__ == "__main__":
    ideas = run_research()
    for it in ideas[:5]:
        print("-", it["label"], "|", it.get("opening_line", ""), "->", it["premise"])
