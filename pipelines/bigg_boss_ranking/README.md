# Bigg Boss Ranking Pipeline (`@bigg_boss-rxcn`)

Self-contained pipeline isolated from `@healthy_haldi` and `@manhwa_recap`.

## Structure
- `scraper.py` — Official HD `yt-dlp` clip scraper (`JioHotstar Reality` / `Colors TV`), timeout-safe, deduped via `channels/bigg_boss_ranking/used_clips.json`.
- `render_basic.py` — `@tatroxranking18` layout renderer (`1080×1920`, `30fps`, black multi-color header + progressive left-edge `1.`–`5.` reveal).
- `render_captioned.py` — Full-context (`9.5s`/clip) renderer with timed Roman-script Hinglish captions, color-coded emotion badges, `flockspeech` `Goldfinch` reactions, and Mixkit real human laugh SFX.
- `sfx.py` — Synthesized royalty-free SFX (`vine_boom`, `pop_ding`, `whoosh`, `record_scratch`) + Mixkit laugh pack loader.
- `emotional_tts.py` — Offline CPU `flockspeech` `Goldfinch` ONNX wrapper (`[laugh]`, `[sigh]`, `[breath]`).
- `run.py` — Single end-to-end CLI (scrape → Gemini caption/emotion tag → render → push to Telegram queue).

## Quick Run
```powershell
python -m pipelines.bigg_boss_ranking.run --part 4 --push-telegram
```

Shared infrastructure reused from `src/`:
- `src/dispatch_ledger.py` (global SQLite single-use lock + IST per-channel daily cap)
- `src/telegram_storage.py` & `src/telegram_dispatcher.py` (24/7 EC2 bot)
- `src/youtube_upload.py` & `src/channels.py` (isolated OAuth token routing)
