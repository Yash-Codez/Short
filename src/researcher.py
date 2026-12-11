"""
Scrapes trending topics & viral storytelling hooks from free public feeds
(Google Trends RSS + Reddit top story/anime feeds) and distills them via
Gemini into original, high-retention Shorts premises stored in
data/researched_topics.json so every video has fresh, non-repetitive context.

Run: python -m src.researcher
"""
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
    "https://www.reddit.com/r/anime/top.json?t=day&limit=6",
    "https://www.reddit.com/r/manga/top.json?t=day&limit=6",
]

TRENDS_RSS_FEEDS = [
    "https://trends.google.com/trending/rss?geo=IN",
    "https://trends.google.com/trending/rss?geo=US",
]

YT_BENCHMARK_QUERIES = [
    "manga story shorts",
    "sheru bhai shorts",
    "dark fantasy anime story explained",
]


def scrape_yt_benchmarks() -> List[dict]:
    """Scrapes real YouTube search results (channel, title, view count) for our
    niches from public ytInitialData so Hermes cites real data & channels."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    results: List[dict] = []

    for query in YT_BENCHMARK_QUERIES:
        try:
            url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}&sp=CAMSAhAB"
            r = requests.get(url, headers=headers, timeout=15)
            if r.status_code != 200:
                continue
            m = re.search(r"var ytInitialData = (\{.*?\});</script>", r.text)
            if not m:
                continue
            data = json.loads(m.group(1))
            contents = (
                data.get("contents", {})
                .get("twoColumnSearchResultsRenderer", {})
                .get("primaryContents", {})
                .get("sectionListRenderer", {})
                .get("contents", [{}])[0]
                .get("itemSectionRenderer", {})
                .get("contents", [])
            )
            count = 0
            for item in contents:
                v = item.get("videoRenderer")
                if not v:
                    continue
                title = "".join(r.get("text", "") for r in v.get("title", {}).get("runs", []))
                channel = "".join(r.get("text", "") for r in v.get("ownerText", {}).get("runs", []))
                views = v.get("viewCountText", {}).get("simpleText", "") or v.get("shortViewCountText", {}).get("simpleText", "")
                vid = v.get("videoId", "")
                if title and channel:
                    results.append({
                        "niche_query": query,
                        "channel": channel,
                        "title": title[:110],
                        "views": views,
                        "url": f"https://youtube.com/watch?v={vid}" if vid else "",
                    })
                    count += 1
                if count >= 4:
                    break
        except Exception:
            continue

    if results:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        config.COMPETITOR_BENCHMARKS_FILE.write_text(
            json.dumps({"scraped_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "benchmarks": results}, indent=2),
            encoding="utf-8",
        )
    return results


class ResearchedIdea(BaseModel):
    label: str = Field(description="2-4 word catchy topic label for the Knowledge Graph")
    niche: str = Field(description="One of: Dark Manga, Sheru Bhai, Untold Warrior")
    premise: str = Field(description="1-2 sentence original Shorts story premise inspired by crawled trends & competitor data")
    hook_style: str = Field(description="One of: forbidden_rule, paradox, countdown, betrayal, cold_open")
    trend_source: str = Field(description="Real reference channel/view fact or crawled trend signal supporting this idea")
    score: int = Field(description="Viral potential score 1-100 based on competitor views & hook strength")


class ResearchBatch(BaseModel):
    ideas: List[ResearchedIdea] = Field(description="10-12 diverse, high-retention original Shorts ideas")


def _fetch_raw_trends() -> List[str]:
    headers = {"User-Agent": "ShortResearcher/1.0 (educational automation)"}
    headlines: List[str] = []

    for url in TRENDS_RSS_FEEDS:
        try:
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code == 200:
                root = ET.fromstring(r.text)
                for item in root.findall(".//item/title")[:8]:
                    if item.text:
                        headlines.append(f"[Trend] {item.text.strip()}")
        except Exception:
            pass

    for url in REDDIT_FEEDS:
        try:
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code == 200:
                children = r.json().get("data", {}).get("children", [])
                for c in children[:6]:
                    title = c.get("data", {}).get("title", "").strip()
                    if title:
                        headlines.append(f"[StoryTrend] {title[:140]}")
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
    seeds = ["manga story", "sheru bhai", "anime what if", "scary short story"]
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

    # Add top competitor channel nodes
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
        nodes.append({"id": nid, "label": f"{ch[:18]} ({b.get('views','')})", "kind": "channel", "x": cx, "y": cy})
        hub_id = "hub_sheru" if "sheru" in b.get("niche_query", "").lower() else "hub_manga"
        edges.append({"from": hub_id, "to": nid})
        ch_idx += 1

    # Add researched topic idea nodes clustered around their niche hub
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
    bench_lines = [f"[YT Benchmark] {b['channel']} ({b['views']}): {b['title']}" for b in benchmarks[:8]]
    raw_text = "\n".join((bench_lines + yt_queries + raw)[:32]) if (bench_lines or yt_queries or raw) else "General viral dark fantasy, betrayal, and survival twists."

    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    prompt = (
        "You are the lead viral researcher for a YouTube Shorts channel targeting "
        "India + Global Gen-Z / young-adult anime & storytelling audiences.\n"
        "CHANNEL NICHES (strictly align every idea to one of these 3 niches):\n"
        "1. Original Dark-Fantasy / Psychological-Thriller Manga Stories (high-stakes twists, curses, time loops).\n"
        "2. 'Sheru Bhai' Hinglish Alpha-Boss Reels (anthropomorphic lion mafia boss, street-cinema respect/payback).\n"
        "3. Untold Warrior / Mythic Anime Action Duels (underdog training, god-slaying clashes).\n\n"
        "Using these live scraped trends and story signals as inspiration, invent 10-12 "
        "100% ORIGINAL high-retention Shorts premises tailored to our channel's audience. "
        "NEVER use copyrighted character names or copy Reddit stories verbatim.\n\n"
        f"Live scraped signals:\n{raw_text}\n\n"
        "Return JSON matching ResearchBatch."
    )
    gen_config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=ResearchBatch,
        temperature=1.1,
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
    print(f"[researcher] Added {added} new ideas (total {len(existing[:60])}) + Knowledge Graph in {config.DATA_DIR}")
    return existing[:60]


if __name__ == "__main__":
    ideas = run_research()
    for it in ideas[:5]:
        print("-", it["label"], "->", it["premise"])
