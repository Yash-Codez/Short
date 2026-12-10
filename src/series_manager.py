"""
Manages persistent state for multi-part serialized manga stories
(data/active_series.json) so parts can be generated, built, and uploaded
sequentially across daily runs or from the Control Studio.
"""
import json
from typing import List, Optional

from . import config


def load_series() -> Optional[dict]:
    if not config.SERIES_STATE_FILE.exists():
        return None
    try:
        data = json.loads(config.SERIES_STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("series_title"):
            return None
        return data
    except (json.JSONDecodeError, OSError):
        return None


def save_series(state: dict) -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.SERIES_STATE_FILE.write_text(
        json.dumps(state, indent=2), encoding="utf-8"
    )


def clear_series() -> None:
    if config.SERIES_STATE_FILE.exists():
        config.SERIES_STATE_FILE.write_text("{}", encoding="utf-8")


def has_pending_part(state: Optional[dict]) -> bool:
    if not state:
        return False
    total = int(state.get("total_parts", 0))
    completed = int(state.get("completed_parts", 0))
    return total > 0 and completed < total


def next_part_number(state: dict) -> int:
    return int(state.get("completed_parts", 0)) + 1


def record_uploaded_part(
    state: dict,
    part_num: int,
    video_id: str,
    title: str,
    cliffhanger: str,
) -> dict:
    uploads: List[dict] = state.get("uploads", [])
    uploads.append({
        "part": part_num,
        "video_id": video_id,
        "url": f"https://youtube.com/watch?v={video_id}",
        "title": title,
    })
    state["uploads"] = uploads
    state["completed_parts"] = part_num
    state["last_cliffhanger"] = cliffhanger
    save_series(state)
    return state
