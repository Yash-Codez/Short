"""
Global single-use dispatch ledger (SQLite WAL) for multi-channel YouTube Shorts.

Guarantees:
1. Content uniqueness: SHA-256 UNIQUE constraint prevents the same video file
   from being queued or uploaded twice.
2. Atomic cross-channel lock: BEGIN IMMEDIATE + conditional UPDATE guarantees
   that once a Short is claimed/uploaded by ANY channel, it can NEVER be shared
   to another channel or uploaded again.
3. Per-channel IST daily cap: enforces MAX_PER_CHANNEL_DAY (default 3) per
   channel in Asia/Kolkata calendar date.
"""
import contextlib
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from . import config

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_LEDGER_PATH = config.DATA_DIR / "dispatch_ledger.db"
DEFAULT_MAX_PER_CHANNEL_DAY = 3


class AlreadyClaimedError(RuntimeError):
    pass


class DailyQuotaExceededError(RuntimeError):
    pass


def ist_today() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def _now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class DispatchLedger:
    def __init__(self, db_path: Path = DEFAULT_LEDGER_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS shorts (
                    short_id            TEXT PRIMARY KEY,
                    sha256              TEXT UNIQUE NOT NULL,
                    title               TEXT NOT NULL,
                    description         TEXT NOT NULL DEFAULT '',
                    tags_json           TEXT NOT NULL DEFAULT '[]',
                    hashtags_json       TEXT NOT NULL DEFAULT '[]',
                    niche               TEXT NOT NULL DEFAULT 'general',
                    tg_chat_id          TEXT,
                    tg_message_id       INTEGER,
                    tg_file_id          TEXT,
                    status              TEXT NOT NULL CHECK (status IN ('queued','uploading','published','failed')),
                    claimed_by_channel  TEXT,
                    yt_video_id         TEXT,
                    yt_url              TEXT,
                    last_error          TEXT,
                    published_ist_date  TEXT,
                    created_at          TEXT NOT NULL,
                    updated_at          TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_shorts_channel_day "
                "ON shorts(claimed_by_channel, published_ist_date, status);"
            )

    def register_queued(
        self,
        short_id: str,
        video_sha256: str,
        title: str,
        description: str,
        tags: List[str],
        hashtags: List[str],
        niche: str,
        tg_chat_id: str,
        tg_message_id: int,
        tg_file_id: str,
    ) -> dict:
        now = _now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM shorts WHERE short_id = ? OR sha256 = ?",
                (short_id, video_sha256),
            ).fetchone()
            if existing:
                conn.execute("COMMIT")
                return dict(existing)
            conn.execute(
                """
                INSERT INTO shorts (
                    short_id, sha256, title, description, tags_json, hashtags_json,
                    niche, tg_chat_id, tg_message_id, tg_file_id, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (
                    short_id,
                    video_sha256,
                    title,
                    description,
                    json.dumps(tags),
                    json.dumps(hashtags),
                    niche,
                    str(tg_chat_id),
                    int(tg_message_id),
                    tg_file_id,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM shorts WHERE short_id = ?", (short_id,)).fetchone()
            conn.execute("COMMIT")
            return dict(row)

    def count_channel_today(self, channel_slug: str, day: Optional[str] = None) -> int:
        day = day or ist_today()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM shorts
                WHERE claimed_by_channel = ?
                  AND published_ist_date = ?
                  AND status IN ('uploading', 'published')
                """,
                (channel_slug, day),
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def claim_for_upload(
        self,
        short_id: str,
        channel_slug: str,
        max_per_day: int = DEFAULT_MAX_PER_CHANNEL_DAY,
    ) -> dict:
        """Atomically locks a queued Short for a single channel and enforces
        the IST per-channel daily cap. Raises on duplicate or quota exceeded."""
        today = ist_today()
        now = _now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM shorts WHERE short_id = ?", (short_id,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise KeyError(f"Short '{short_id}' not found in ledger.")
            if row["status"] != "queued":
                owner = row["claimed_by_channel"] or "unknown"
                conn.execute("ROLLBACK")
                raise AlreadyClaimedError(
                    f"LOCKED: '{short_id}' is already '{row['status']}' (channel={owner}). "
                    "Cannot reuse or re-upload."
                )

            used_today = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM shorts
                WHERE claimed_by_channel = ?
                  AND published_ist_date = ?
                  AND status IN ('uploading', 'published')
                """,
                (channel_slug, today),
            ).fetchone()["cnt"]
            if used_today >= max_per_day:
                conn.execute("ROLLBACK")
                raise DailyQuotaExceededError(
                    f"Channel '{channel_slug}' already used {used_today}/{max_per_day} uploads today ({today} IST)."
                )

            cur = conn.execute(
                """
                UPDATE shorts
                SET status = 'uploading',
                    claimed_by_channel = ?,
                    published_ist_date = ?,
                    last_error = NULL,
                    updated_at = ?
                WHERE short_id = ? AND status = 'queued'
                """,
                (channel_slug, today, now, short_id),
            )
            if cur.rowcount != 1:
                conn.execute("ROLLBACK")
                raise AlreadyClaimedError(f"Race condition: '{short_id}' was already claimed.")
            updated = conn.execute("SELECT * FROM shorts WHERE short_id = ?", (short_id,)).fetchone()
            conn.execute("COMMIT")
            return dict(updated)

    def mark_published(self, short_id: str, yt_video_id: str) -> dict:
        yt_url = f"https://youtube.com/shorts/{yt_video_id}"
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE shorts
                SET status = 'published',
                    yt_video_id = ?,
                    yt_url = ?,
                    last_error = NULL,
                    updated_at = ?
                WHERE short_id = ?
                """,
                (yt_video_id, yt_url, now, short_id),
            )
            return dict(conn.execute("SELECT * FROM shorts WHERE short_id = ?", (short_id,)).fetchone())

    def mark_failed(self, short_id: str, error: str, release_lock: bool = True) -> dict:
        now = _now_iso()
        new_status = "queued" if release_lock else "failed"
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE shorts
                SET status = ?,
                    claimed_by_channel = CASE WHEN ? THEN NULL ELSE claimed_by_channel END,
                    published_ist_date = CASE WHEN ? THEN NULL ELSE published_ist_date END,
                    last_error = ?,
                    updated_at = ?
                WHERE short_id = ?
                """,
                (new_status, 1 if release_lock else 0, 1 if release_lock else 0, error[:500], now, short_id),
            )
            return dict(conn.execute("SELECT * FROM shorts WHERE short_id = ?", (short_id,)).fetchone())

    def get_short(self, short_id: str) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM shorts WHERE short_id = ?", (short_id,)).fetchone()
            return dict(row) if row else None

    def list_shorts(self, status: Optional[str] = None, limit: int = 30) -> List[dict]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM shorts WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM shorts ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def summary(self, channels: List[str], max_per_day: int = DEFAULT_MAX_PER_CHANNEL_DAY) -> Dict:
        today = ist_today()
        with self._connect() as conn:
            counts = {
                r["status"]: int(r["cnt"])
                for r in conn.execute("SELECT status, COUNT(*) AS cnt FROM shorts GROUP BY status").fetchall()
            }
        per_channel = {ch: f"{self.count_channel_today(ch, today)}/{max_per_day}" for ch in channels}
        return {"ist_date": today, "counts": counts, "channel_quota_today": per_channel}
