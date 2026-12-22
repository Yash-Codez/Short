"""
Multi-channel Telegram -> YouTube PRIVATE dispatcher.
Runs cleanly in ~30 MB RAM on EC2 (or locally) alongside Hermes.

Usage:
  python -m src.telegram_dispatcher status
  python -m src.telegram_dispatcher push <mp4> --id bb_pt3 --title "..." --niche bigg_boss_ranking
  python -m src.telegram_dispatcher upload --id bb_pt3 --channel bigg_boss_ranking
  python -m src.telegram_dispatcher bot
"""
import argparse
import json
import tempfile
import time
from pathlib import Path
from typing import List, Optional

from . import channels, dispatch_ledger, telegram_storage


def _connected_channel_slugs() -> List[str]:
    return [c["slug"] for c in channels.list_channels() if c.get("has_token")]


def push_to_queue(
    video_path: Path,
    short_id: str,
    title: str,
    description: str = "",
    tags: Optional[List[str]] = None,
    hashtags: Optional[List[str]] = None,
    niche: str = "bigg_boss_ranking",
) -> dict:
    """Uploads rendered Short to Telegram storage and registers it in the
    SQLite single-use dispatch ledger."""
    ledger = dispatch_ledger.DispatchLedger()
    sha = dispatch_ledger.file_sha256(video_path)
    slugs = _connected_channel_slugs() or ["bigg_boss_ranking", "healthy_haldi"]
    tg = telegram_storage.upload_short_to_telegram(
        video_path=video_path,
        short_id=short_id,
        title=title,
        niche=niche,
        channel_slugs=slugs,
    )
    return ledger.register_queued(
        short_id=short_id,
        video_sha256=sha,
        title=title,
        description=description,
        tags=tags or [],
        hashtags=hashtags or [],
        niche=niche,
        tg_chat_id=tg["tg_chat_id"],
        tg_message_id=tg["tg_message_id"],
        tg_file_id=tg["tg_file_id"],
    )


def dispatch_short(
    short_id: str,
    channel_slug: str,
    max_per_day: int = dispatch_ledger.DEFAULT_MAX_PER_CHANNEL_DAY,
) -> dict:
    """Atomically claims a Short, downloads it from Telegram storage, uploads
    it as PRIVATE to channel_slug, deletes the temp file, and permanently locks
    the Short so no other channel can ever reuse it."""
    ledger = dispatch_ledger.DispatchLedger()
    row = ledger.claim_for_upload(short_id=short_id, channel_slug=channel_slug, max_per_day=max_per_day)

    tmp_dir = Path(tempfile.mkdtemp(prefix="tg_yt_"))
    tmp_mp4 = tmp_dir / f"{short_id}.mp4"
    try:
        telegram_storage.download_short_from_telegram(row["tg_file_id"], tmp_mp4)
        from . import youtube_upload
        token_path = channels.get_token_path(channel_slug)
        yt_id = youtube_upload.upload_short(
            video_path=tmp_mp4,
            title=row["title"],
            description=row["description"],
            tags=json.loads(row["tags_json"] or "[]"),
            hashtags=json.loads(row["hashtags_json"] or "[]"),
            privacy_status="private",
            is_short=True,
            token_path=token_path,
        )
        pub = ledger.mark_published(short_id, yt_id)
        telegram_storage.update_telegram_caption(
            tg_chat_id=row["tg_chat_id"],
            tg_message_id=row["tg_message_id"],
            caption=(
                f"LOCKED & PUBLISHED (PRIVATE)\n"
                f"ID: {short_id}\n"
                f"Channel: @{channel_slug}\n"
                f"Title: {row['title']}\n"
                f"Link: {pub['yt_url']}"
            ),
            clear_buttons=True,
        )
        return pub
    except Exception as exc:
        ledger.mark_failed(short_id, str(exc), release_lock=True)
        raise
    finally:
        try:
            tmp_mp4.unlink(missing_ok=True)
            tmp_dir.rmdir()
        except Exception:
            pass


def run_bot(max_per_day: int = dispatch_ledger.DEFAULT_MAX_PER_CHANNEL_DAY) -> None:
    """Lightweight Telegram callback polling bot (~30 MB RAM) for EC2."""
    print(f"[dispatcher] Bot listening (max {max_per_day}/channel/day IST, private only)...", flush=True)
    offset = 0
    while True:
        try:
            updates = telegram_storage.get_updates(offset=offset, timeout=30)
            for upd in updates:
                offset = max(offset, int(upd["update_id"]) + 1)
                cb = upd.get("callback_query")
                if cb:
                    cb_id = cb["id"]
                    data = cb.get("data", "")
                    parts = data.split("|")
                    if len(parts) == 3 and parts[0] == "up":
                        _, short_id, channel_slug = parts
                        telegram_storage.answer_callback(cb_id, f"Locking & uploading to @{channel_slug}...")
                        try:
                            # Auto-register videos pushed directly from GitHub Actions runners
                            ledger = dispatch_ledger.DispatchLedger()
                            if not ledger.get_short(short_id):
                                cb_msg = cb.get("message") or {}
                                vid_obj = cb_msg.get("video") or cb_msg.get("document") or {}
                                cap = cb_msg.get("caption") or ""
                                title_line = next(
                                    (ln.split("Title:", 1)[1].strip() for ln in cap.splitlines() if ln.startswith("Title:")),
                                    f"Ranking The Bigg Boss 20 Funniest Moments | #shorts",
                                )
                                niche_line = next(
                                    (ln.split("Niche:", 1)[1].strip() for ln in cap.splitlines() if ln.startswith("Niche:")),
                                    "bigg_boss_ranking",
                                )
                                if vid_obj.get("file_id"):
                                    ledger.register_queued(
                                        short_id=short_id,
                                        video_sha256=f"tg:{vid_obj['file_id']}",
                                        title=title_line,
                                        description="Comment your #1 rank below!\n\nSubscribe for daily Bigg Boss 20 rankings.",
                                        tags=["bigg boss 20", "bigg boss funny moments", "bigg boss ranking", "shorts", "comedy"],
                                        hashtags=["#BiggBoss20", "#Shorts", "#FunnyMoments"],
                                        niche=niche_line,
                                        tg_chat_id=str(cb_msg.get("chat", {}).get("id", "")),
                                        tg_message_id=int(cb_msg.get("message_id", 0)),
                                        tg_file_id=str(vid_obj["file_id"]),
                                    )
                            pub = dispatch_short(short_id, channel_slug, max_per_day=max_per_day)
                            telegram_storage.send_text(
                                f"Uploaded PRIVATE to @{channel_slug}\n{pub['title']}\n{pub['yt_url']}"
                            )
                        except (dispatch_ledger.AlreadyClaimedError, dispatch_ledger.DailyQuotaExceededError) as e:
                            telegram_storage.send_text(f"Blocked: {e}")
                        except Exception as e:
                            telegram_storage.send_text(f"Upload error for {short_id}: {e}")
                    continue

                msg = upd.get("message") or {}
                txt = (msg.get("text") or "").strip().lower()
                if txt in ("/status", "status"):
                    ledger = dispatch_ledger.DispatchLedger()
                    summary = ledger.summary(_connected_channel_slugs(), max_per_day=max_per_day)
                    telegram_storage.send_text(json.dumps(summary, indent=2), chat_id=str(msg["chat"]["id"]))
        except Exception as e:
            print(f"[dispatcher] poll error: {e}", flush=True)
            time.sleep(5)


def main() -> None:
    p = argparse.ArgumentParser(description="Telegram storage + single-use multi-channel YouTube dispatcher")
    sub = p.add_subparsers(dest="cmd", required=True)

    s_stat = sub.add_parser("status")
    s_stat.add_argument("--max-per-day", type=int, default=dispatch_ledger.DEFAULT_MAX_PER_CHANNEL_DAY)

    s_push = sub.add_parser("push")
    s_push.add_argument("video", type=Path)
    s_push.add_argument("--id", required=True)
    s_push.add_argument("--title", required=True)
    s_push.add_argument("--desc", default="")
    s_push.add_argument("--niche", default="bigg_boss_ranking")

    s_up = sub.add_parser("upload")
    s_up.add_argument("--id", required=True)
    s_up.add_argument("--channel", required=True)
    s_up.add_argument("--max-per-day", type=int, default=dispatch_ledger.DEFAULT_MAX_PER_CHANNEL_DAY)

    s_bot = sub.add_parser("bot")
    s_bot.add_argument("--max-per-day", type=int, default=dispatch_ledger.DEFAULT_MAX_PER_CHANNEL_DAY)

    args = p.parse_args()
    if args.cmd == "status":
        ledger = dispatch_ledger.DispatchLedger()
        print(json.dumps(ledger.summary(_connected_channel_slugs(), max_per_day=args.max_per_day), indent=2))
    elif args.cmd == "push":
        row = push_to_queue(args.video, args.id, args.title, description=args.desc, niche=args.niche)
        print(json.dumps(row, indent=2))
    elif args.cmd == "upload":
        row = dispatch_short(args.id, args.channel, max_per_day=args.max_per_day)
        print(json.dumps(row, indent=2))
    elif args.cmd == "bot":
        run_bot(max_per_day=args.max_per_day)


if __name__ == "__main__":
    main()
