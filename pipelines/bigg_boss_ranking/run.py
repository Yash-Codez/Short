"""
Single end-to-end CLI for the Bigg Boss Ranking Shorts pipeline:
1. Scrapes 5 fresh official HD Bigg Boss 20 clips (deduped in used_clips.json).
2. Calls Gemini Multimodal to transcribe short Roman-script Hinglish captions
   and tag emotion/SFX (with a clean title-based fallback on 503/rate limits).
3. Renders a 1080x1920 30fps Short in randomized reveal order (4->2->5->3->1)
   with emotion badges, captions, flockspeech reactions, and Mixkit laughs.
4. Optionally pushes the rendered MP4 straight to Telegram storage (@aiinovators7bot)
   for one-tap PRIVATE upload to @bigg_boss-rxcn via the EC2 dispatcher.

Usage:
  python -m pipelines.bigg_boss_ranking.run --part 4 --push-telegram
"""
import argparse
import json
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List

from src import channels, config, dispatch_ledger, telegram_dispatcher, telegram_storage, youtube_upload
from . import render_captioned, scraper

IST = timezone(timedelta(hours=5, minutes=30))
LAUGH_CYCLE = ["hilarious", "guys", "teens", "crowd", "big_crowd"]
HIT_CYCLE = ["whoosh", "scratch", "boom", "boom", "boom"]
EMOTION_CYCLE = ["CUTE", "ROAST", "DRAMA", "LEGENDARY", "RIZZ"]
DEFAULT_FLOCK = {
    "ROAST": "[laugh] No way, that was brutal!",
    "DRAMA": "[breath] Oh man, that was wild!",
    "CUTE": "[laugh] Okay, that was adorable!",
    "RIZZ": "[laugh] Smooth operator, bro!",
    "LEGENDARY": "[laugh] Straight up legendary!",
}
DEFAULT_BADGE = {
    "ROAST": "NO WAY BRO!",
    "DRAMA": "FULL DRAMA!",
    "CUTE": "TOO ADORABLE!",
    "RIZZ": "SMOOTH OPERATOR!",
    "LEGENDARY": "NO.1 LEGEND!",
}


def _short_label(title: str, idx: int) -> str:
    clean = re.sub(r"\|.*$", "", title or "").strip()
    clean = re.sub(r"[^\w\s!?&'-]", "", clean).strip()
    words = clean.split()
    return " ".join(words[:3]) if words else f"BB20 Moment {idx + 1}"


def _analyze_clip_gemini(clip_path: Path, label: str, fallback_idx: int) -> dict:
    """Uses Gemini Multimodal when available; falls back cleanly to a
    title-based caption set so cloud jobs never stall on temporary 503 spikes."""
    emo = EMOTION_CYCLE[fallback_idx % len(EMOTION_CYCLE)]
    fallback = {
        "emotion": emo,
        "laugh_sfx": LAUGH_CYCLE[fallback_idx % len(LAUGH_CYCLE)],
        "hit_sfx": HIT_CYCLE[fallback_idx % len(HIT_CYCLE)],
        "reaction_badge": DEFAULT_BADGE[emo],
        "emotional_line": DEFAULT_FLOCK[emo],
        "captions": [
            {"start": 0.0, "end": 3.0, "text": label},
            {"start": 3.0, "end": 6.5, "text": "WAIT FOR IT..."},
            {"start": 6.5, "end": 9.5, "text": DEFAULT_BADGE[emo]},
        ],
    }
    if not config.GEMINI_API_KEY:
        return fallback

    try:
        from google import genai
        from google.genai import types
        from pydantic import BaseModel, Field

        class CapLine(BaseModel):
            start: float
            end: float
            text: str

        class ClipMeta(BaseModel):
            emotion: str = Field(description="ROAST, DRAMA, CUTE, RIZZ, or LEGENDARY")
            reaction_badge: str = Field(description="2-3 uppercase words reaction badge")
            captions: List[CapLine]

        client = genai.Client(api_key=config.GEMINI_API_KEY)
        up = client.files.upload(file=str(clip_path))
        while up.state.name == "PROCESSING":
            time.sleep(2)
            up = client.files.get(name=up.name)
        if up.state.name != "ACTIVE":
            return fallback

        prompt = (
            "Listen to this 9.5s Bigg Boss Hindi clip. Output: "
            "1) emotion (one of: ROAST, DRAMA, CUTE, RIZZ, LEGENDARY), "
            "2) reaction_badge (2-3 crisp uppercase English/Hinglish words), "
            "3) captions (3-5 short Roman-script Hinglish lines, 2-5 words each, NO Devanagari, accurate timestamps 0.0-9.5s)."
        )
        cfg = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ClipMeta,
            temperature=0.2,
        )
        parsed = None
        for m in config.GEMINI_MODEL_CANDIDATES:
            try:
                resp = client.models.generate_content(model=m, contents=[up, prompt], config=cfg)
                parsed = resp.parsed.model_dump()
                break
            except Exception:
                continue
        try:
            client.files.delete(name=up.name)
        except Exception:
            pass
        if not parsed:
            return fallback
        emo_key = parsed.get("emotion", emo).upper()
        if emo_key not in DEFAULT_FLOCK:
            emo_key = emo
        return {
            "emotion": emo_key,
            "laugh_sfx": LAUGH_CYCLE[fallback_idx % len(LAUGH_CYCLE)],
            "hit_sfx": HIT_CYCLE[fallback_idx % len(HIT_CYCLE)],
            "reaction_badge": (parsed.get("reaction_badge") or DEFAULT_BADGE[emo_key]).upper()[:22],
            "emotional_line": DEFAULT_FLOCK[emo_key],
            "captions": parsed.get("captions") or fallback["captions"],
        }
    except Exception:
        return fallback


def main() -> None:
    p = argparse.ArgumentParser(description="Run Bigg Boss Ranking Short pipeline end-to-end")
    p.add_argument("--part", default="", help="Optional part label (e.g. 4 for Pt.4)")
    p.add_argument("--query", default="bigg boss 20 funny moments jiohotstar")
    p.add_argument("--push-telegram", action="store_true")
    p.add_argument("--auto-upload", action="store_true", help="Directly auto-upload as PRIVATE to @bigg_boss-rxcn")
    p.add_argument("--max-per-day", type=int, default=3)
    p.add_argument("--work-dir", type=Path, default=None)
    args = p.parse_args()

    stamp = datetime.now(IST).strftime("%Y%m%d_%H%M")
    short_id = f"bb_rank_pt{args.part}_{stamp}" if args.part else f"bb_rank_{stamp}"
    work_dir = args.work_dir or (config.ROOT_DIR / "work" / "studio" / short_id)
    clips_dir = work_dir / "clips"

    print(f"[ranking] Scraping 5 fresh official HD clips -> {clips_dir}")
    clips = scraper.search_and_slice_clips(
        out_dir=clips_dir,
        query=args.query,
        count=5,
        clip_len=9.5,
        official_only=True,
    )
    if len(clips) < 5:
        extra = scraper.search_and_slice_clips(
            out_dir=clips_dir / "extra",
            query="bigg boss 20 comedy jiohotstar colors",
            count=5 - len(clips),
            clip_len=9.5,
            official_only=True,
        )
        clips.extend(extra)
    if not clips:
        raise RuntimeError("No fresh official Bigg Boss clips found.")

    # Randomized reveal order so #1 is always saved for the end
    ranks_order = [4, 2, 5, 3, 1][: len(clips)]
    random.shuffle(ranks_order[:-1])

    items = []
    for i, c in enumerate(clips):
        label = _short_label(c["title"], i)
        meta = _analyze_clip_gemini(Path(c["path"]), label, i)
        items.append({
            "rank": ranks_order[i],
            "label": label,
            "path": str(c["path"]),
            **meta,
        })
        print(f"  [{i + 1}/{len(clips)}] rank={ranks_order[i]} emotion={meta['emotion']} label='{label}'")

    pt_suffix = f" Pt.{args.part}" if args.part else ""
    line1 = [
        ("Ranking ", (255, 255, 255, 255)),
        ("The ", (235, 50, 50, 255)),
        ("Bigg Boss ", (255, 255, 255, 255)),
        ("20", (255, 224, 70, 255)),
    ]
    line2 = [("Funniest ", (60, 220, 90, 255)), ("Moments", (56, 189, 248, 255))]
    if args.part:
        line2[-1] = ("Moments ", (56, 189, 248, 255))
        line2.append((f"Pt.{args.part}", (255, 224, 70, 255)))

    out_mp4 = work_dir / "final.mp4"
    print(f"[ranking] Rendering {out_mp4} ...")
    render_captioned.render_captioned_ranking(
        items=items,
        output_path=out_mp4,
        work_dir=work_dir / "render_tmp",
        header_line1=line1,
        header_line2=line2,
    )
    print(f"[ranking] DONE {out_mp4} ({out_mp4.stat().st_size / (1024 * 1024):.2f} MB)")

    if args.auto_upload:
        title_pt = f" | PART {args.part}" if args.part else ""
        title = f"Ranking The Bigg Boss 20 Funniest Moments{title_pt} | #shorts"
        desc = (
            f"Which Bigg Boss 20 moment takes #1{pt_suffix}? Comment below!\n\n"
            "Subscribe for daily Bigg Boss 20 rankings & funny highlights."
        )
        tags = ["bigg boss 20", "bigg boss funny moments", "bigg boss ranking", "shorts", "comedy"]
        hashtags = ["#BiggBoss20", "#Shorts", "#FunnyMoments"]
        ledger = dispatch_ledger.DispatchLedger()
        sha = dispatch_ledger.file_sha256(out_mp4)
        ledger.register_queued(
            short_id=short_id,
            video_sha256=sha,
            title=title,
            description=desc,
            tags=tags,
            hashtags=hashtags,
            niche="bigg_boss_ranking",
            tg_chat_id="0",
            tg_message_id=0,
            tg_file_id="direct_auto_upload",
        )
        ledger.claim_for_upload(short_id, "bigg_boss_ranking", max_per_day=args.max_per_day)
        try:
            token_path = channels.get_token_path("bigg_boss_ranking")
            yt_id = youtube_upload.upload_short(
                video_path=out_mp4,
                title=title,
                description=desc,
                tags=tags,
                hashtags=hashtags,
                privacy_status="private",
                is_short=True,
                token_path=token_path,
            )
            pub = ledger.mark_published(short_id, yt_id)
            print(f"[ranking] AUTO_UPLOADED_PRIVATE: {pub['yt_url']}")
            try:
                telegram_storage.send_text(
                    f"Auto-uploaded PRIVATE -> @bigg_boss-rxcn\n{title}\n{pub['yt_url']}"
                )
            except Exception as te:
                print(f"[ranking] telegram notify skipped: {te}")
        except Exception as exc:
            ledger.mark_failed(short_id, str(exc), release_lock=True)
            raise
    elif args.push_telegram:
        title_pt = f" | PART {args.part}" if args.part else ""
        title = f"Ranking The Bigg Boss 20 Funniest Moments{title_pt} | #shorts"
        row = telegram_dispatcher.push_to_queue(
            video_path=out_mp4,
            short_id=short_id,
            title=title,
            description=(
                f"Which Bigg Boss 20 moment takes #1{pt_suffix}? Comment below!\n\n"
                "Subscribe for daily Bigg Boss 20 rankings & funny highlights."
            ),
            tags=["bigg boss 20", "bigg boss funny moments", "bigg boss ranking", "shorts", "comedy"],
            hashtags=["#BiggBoss20", "#Shorts", "#FunnyMoments"],
            niche="bigg_boss_ranking",
        )
        print("TELEGRAM_QUEUED:", json.dumps({k: row[k] for k in ("short_id", "status", "tg_message_id")}))


if __name__ == "__main__":
    main()
