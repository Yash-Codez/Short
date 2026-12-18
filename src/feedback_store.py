"""
Persistent per-reel feedback store (data/reel_feedback.json) capturing both
AI Human Reviewer scores/fixes and user's manual feedback so Hermes Agent
and script_gen.py continuously learn from every generated Short.
"""
import json
import time
from typing import List, Optional

from . import config

FEEDBACK_FILE = config.DATA_DIR / "reel_feedback.json"


def load_feedback(limit: int = 30) -> List[dict]:
    if not FEEDBACK_FILE.exists():
        return []
    try:
        data = json.loads(FEEDBACK_FILE.read_text(encoding="utf-8"))
        return data[-limit:] if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _save_all(items: List[dict]) -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    FEEDBACK_FILE.write_text(json.dumps(items[-60:], indent=2), encoding="utf-8")


def record_ai_review(build_id: str, title: str, review: dict, topic: str = "") -> dict:
    items = load_feedback(limit=60)
    entry = next((x for x in items if x.get("build_id") == build_id), None)
    if entry is None:
        entry = {
            "build_id": build_id,
            "title": title,
            "topic": topic,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        items.append(entry)

    entry["title"] = title or entry.get("title", "")
    if topic:
        entry["topic"] = topic
    entry["ai_review"] = {
        "overall_score": review.get("overall_score"),
        "hook_0_3s_score": review.get("hook_0_3s_score"),
        "narration_feel_score": review.get("narration_feel_score"),
        "visual_sync_score": review.get("visual_sync_score"),
        "publish_ready": review.get("publish_ready"),
        "drop_off_risk": review.get("drop_off_risk", ""),
        "strengths": review.get("strengths", []),
        "fixes_needed": review.get("fixes_needed", []),
        "reviewed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _save_all(items)
    return entry


def record_human_feedback(
    build_id: str,
    title: str = "",
    rating: str = "",
    notes: str = "",
    topic: str = "",
) -> dict:
    items = load_feedback(limit=60)
    entry = next((x for x in items if x.get("build_id") == build_id), None)
    if entry is None:
        entry = {
            "build_id": build_id,
            "title": title,
            "topic": topic,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        items.append(entry)

    if title:
        entry["title"] = title
    if topic:
        entry["topic"] = topic
    entry["human_feedback"] = {
        "rating": rating.strip(),
        "notes": notes.strip(),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _save_all(items)
    return entry
