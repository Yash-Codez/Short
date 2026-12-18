"""
Collects YouTube channel & video performance stats (views, likes, comments)
for Hermes Agent's self-learning loop.

Uses YouTube Data API v3 (`youtube.readonly` scope if authorized) and
falls back to public YouTube watch-page metadata for public videos so it
works even before re-authorizing `youtube.readonly`.

Run: python -m src.analytics
"""
import json
import re
import time
from typing import List

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from . import config, series_manager

READONLY_SCOPES = ["https://www.googleapis.com/auth/youtube.readonly"]


def _try_api_stats() -> dict:
    """Attempts to fetch channel + recent uploaded video stats via YouTube Data API v3."""
    if not (config.YT_CLIENT_ID and config.YT_CLIENT_SECRET and config.YT_REFRESH_TOKEN):
        return {"api_status": "missing_credentials", "videos": []}

    creds = Credentials(
        token=None,
        refresh_token=config.YT_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=config.YT_CLIENT_ID,
        client_secret=config.YT_CLIENT_SECRET,
        scopes=READONLY_SCOPES,
    )
    try:
        yt = build("youtube", "v3", credentials=creds)
        ch_resp = yt.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
        items = ch_resp.get("items", [])
        if not items:
            return {"api_status": "no_channel", "videos": []}

        ch = items[0]
        uploads_pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_resp = yt.playlistItems().list(part="contentDetails", playlistId=uploads_pl, maxResults=25).execute()
        vid_ids = [x["contentDetails"]["videoId"] for x in pl_resp.get("items", [])]

        videos = []
        if vid_ids:
            v_resp = yt.videos().list(part="snippet,statistics,status", id=",".join(vid_ids)).execute()
            for v in v_resp.get("items", []):
                st = v.get("statistics", {})
                videos.append({
                    "video_id": v["id"],
                    "title": v["snippet"]["title"],
                    "published_at": v["snippet"]["publishedAt"],
                    "privacy": v.get("status", {}).get("privacyStatus", "unknown"),
                    "views": int(st.get("viewCount", 0)),
                    "likes": int(st.get("likeCount", 0)),
                    "comments": int(st.get("commentCount", 0)),
                })

        return {
            "api_status": "ok",
            "channel": {
                "title": ch["snippet"]["title"],
                "subscribers": int(ch["statistics"].get("subscriberCount", 0)),
                "total_views": int(ch["statistics"].get("viewCount", 0)),
                "video_count": int(ch["statistics"].get("videoCount", 0)),
            },
            "videos": videos,
        }
    except Exception as exc:
        msg = str(exc)
        if "insufficient" in msg.lower() or "invalid_scope" in msg.lower() or "403" in msg:
            return {"api_status": "needs_readonly_reauth", "videos": []}
        return {"api_status": f"error: {msg[:160]}", "videos": []}


def _scrape_public_video_stats(video_id: str) -> dict:
    """Fetches public view count / title for a video ID without API scope."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code != 200:
            return {"video_id": video_id, "privacy": "private_or_unavailable", "views": 0}
        html = r.text
        views_m = re.search(r'"viewCount":"(\d+)"', html)
        title_m = re.search(r'"title":"([^"]+)"', html)
        return {
            "video_id": video_id,
            "title": title_m.group(1) if title_m else "",
            "privacy": "public_or_unlisted" if views_m else "private_or_unavailable",
            "views": int(views_m.group(1)) if views_m else 0,
        }
    except Exception:
        return {"video_id": video_id, "privacy": "error", "views": 0}


def _parse_views_text(text: str) -> int:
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


def _scrape_channel_shorts(handle: str = "healthy_haldi", limit: int = 15) -> List[dict]:
    """Scrapes public Shorts titles & view counts from @healthy_haldi/shorts without OAuth."""
    url = f"https://www.youtube.com/@{handle.lstrip('@')}/shorts"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "CONSENT=YES+cb; SOCS=CAESHAgBEhJnd3NfMjAyMzA4MTAtMF9SQzIaAmVuIAEaBgiA_LyaBg",
    }
    try:
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code != 200:
            return []
        m = re.search(r"var ytInitialData = (\{.*?\});</script>", r.text)
        if not m:
            return []
        data = json.loads(m.group(1))
        videos: List[dict] = []
        seen = set()

        def walk(obj):
            if len(videos) >= limit:
                return
            if isinstance(obj, dict):
                if "shortsLockupViewModel" in obj:
                    s = obj["shortsLockupViewModel"]
                    vid = s.get("onTap", {}).get("innertubeCommand", {}).get("reelWatchEndpoint", {}).get("videoId", "")
                    acc = s.get("accessibilityText", "")
                    if vid and vid not in seen:
                        seen.add(vid)
                        videos.append({
                            "video_id": vid,
                            "title": acc.split(",")[0][:110],
                            "privacy": "public",
                            "views": _parse_views_text(acc),
                            "url": f"https://youtube.com/shorts/{vid}",
                        })
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        walk(data)
        return videos
    except Exception:
        return []


def collect_stats() -> dict:
    api_data = _try_api_stats()
    videos: List[dict] = api_data.get("videos", [])

    # Fallback: scrape public Shorts from @healthy_haldi, plus active_series.json uploads
    if not videos:
        videos = _scrape_channel_shorts("healthy_haldi", limit=15)
        if not videos:
            s_state = series_manager.load_series() or {}
            for u in s_state.get("uploads", []):
                vid = u.get("video_id")
                if vid:
                    st = _scrape_public_video_stats(vid)
                    st.setdefault("title", u.get("title", ""))
                    videos.append(st)

    payload = {
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "api_status": api_data.get("api_status") if api_data.get("videos") else "public_channel_scrape (@healthy_haldi)",
        "channel": api_data.get("channel") or {"handle": "@healthy_haldi"},
        "videos": videos,
    }
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.YT_STATS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"[analytics] Saved stats for {len(videos)} videos (api_status={payload['api_status']})")
    return payload


if __name__ == "__main__":
    print(json.dumps(collect_stats(), indent=2))
