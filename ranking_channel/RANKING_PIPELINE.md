# Bigg Boss Ranking Shorts — Automated Pipeline Architecture

> End-to-end blueprint to scrape, clip, randomly rank, overlay, caption, review, and publish **`@tatroxranking18`-style** Bigg Boss Ranking Shorts on an **isolated channel profile** (`channels/bigg_boss_ranking/`).

---

## Architecture Overview

```mermaid
flowchart LR
    A["1. Trend & Source Scraper\n(yt-dlp search: last 24-72h)"] --> B["2. Candidate Filter & Dedup\n(used_clips.json)"]
    B --> C["3. Highlight Moment Slicer\n(Audio energy / laughter peaks\n7-11s clips)"]
    C --> D["4. Random Ranker & Labels\n(Shuffle 1..5 reveal order +\nGemini short Hinglish label)"]
    D --> E["5. 9:16 Ranking Compositor\n(FFmpeg + Pillow sidebar 1..5,\ntop banner, zoom crop, SFX)"]
    E --> F["6. Caption & Audio Polish\n(whisper/transcript Hinglish subs\n+ loudnorm I=-14)"]
    F --> G["7. Quality & Sync Gate\n(ffprobe checks + AI review)"]
    G --> H["8. Isolated Upload\n(channels/bigg_boss_ranking/\nprivacy: private first)"]
```

---

## Directory Layout (Clean Multi-Channel Isolation)

```text
Short/
├── channels/
│   └── bigg_boss_ranking/
│       ├── profile.json           # Channel niche, default title template, hashtags
│       ├── youtube_token.json     # Isolated OAuth token for ranking channel only
│       ├── used_clips.json        # Deduplication ledger (source video_id + start/end)
│       └── series_state.json      # Tracks PART 1, PART 2, PART 3... counter
├── ranking_channel/
│   ├── RANKING_SKILLS.md          # Skills, rules & @tatroxranking18 benchmarks
│   ├── RANKING_PIPELINE.md        # This pipeline specification
│   └── assets/
│       ├── sfx/                   # pop.wav, whoosh.wav, vine_boom.wav
│       └── fonts/                 # Bold condensed sans font for ranking UI
└── src/
    ├── ranking_scraper.py         # Step 1–3: yt-dlp discovery + peak highlight slicing
    ├── ranking_render.py          # Step 4–6: 9:16 leaderboard overlay + captions + SFX
    └── ranking_run.py             # Orchestrator CLI + Control Studio integration
```

---

## Step-by-Step Pipeline

### Step 1 — Source Discovery (`ranking_scraper.py`)
1. Query YouTube via `yt-dlp` (`ytsearch15:...` with `--dateafter now-7days` or recent filter):
   - `"bigg boss 20 funny moments"`, `"bigg boss 20 promo"`, `"bigg boss 20 comedy roast"`, `"bigg boss 20 weekend ka vaar funny"`.
2. Exclude:
   - Live streams, full 45-min episodes, low-res `<480p`, videos already logged in `used_clips.json`.
3. Download metadata (`id`, `title`, `duration`, `view_count`, `heatmap` if available).
   - **Bonus (YouTube Most-Replayed Heatmap):** If `yt-dlp` returns `heatmap` intensity segments, automatically pick the **top replay peak timestamps**!

### Step 2 — Highlight Moment Detection & Slicing
For each candidate video (downloading lightweight `≤720p` MP4 via `yt-dlp`):
1. **Primary Method — Heatmap Peaks:** Slice `[peak_start - 2s, peak_start + 8s]` around top `Most Replayed` spikes.
2. **Fallback Method — Audio Energy Peaks (FFmpeg `astats` / RMS):** Scan 1-second RMS windows to locate sudden laughter/shouting/applause bursts after quiet setup lines.
3. Trim strictly to **`7.0s – 11.0s`** with `-ss` / `-t` frame-accurate re-encode (`30fps`).
4. Score & reject clips with silence > `1.5s`, blurry static frames, or watermarks covering the center.

### Step 3 — Random Ranking & Micro-Labels
1. Select **`5` best unique clips** (or `6` if total runtime stays `≤ 58s`).
2. **Randomize reveal order:** e.g., assign final ranks `[1, 2, 3, 4, 5]`, then shuffle playback sequence so `#1` is **never** shown first (example play order: `Rank 4 → Rank 2 → Rank 5 → Rank 3 → Rank 1`).
3. **Generate Punchy Labels (`Gemini` — tiny ~120 token call):**
   - Feed short clip transcript/title snippet → output a **2–4 word Hinglish/English label** per rank (e.g. `"Gullu Reply 😂"`, `"Shayari Roast 💀"`).
4. Record `(source_video_id, start_sec, end_sec)` in `channels/bigg_boss_ranking/used_clips.json`.

### Step 4 — `9:16` Ranking Visual Layout (`ranking_render.py`)
Build a crisp **`1080×1920` (`30fps`)** vertical canvas matching `@tatroxranking18`'s proven readability:
1. **Background:** Blurred darkened zoom-fill of the active clip (`boxblur=25:2,eq=brightness=-0.25`) so there are zero ugly black bars.
2. **Foreground Clip:** Centered crop/fit (`1080×~1080–1250`), light sharpness + contrast bump for crisp mobile pop.
3. **Top Header Banner (`y: 90–250`):** Bold white/yellow title bar:
   `RANKING BIGG BOSS 20 FUNNIEST` (generated via Pillow PNG overlay).
4. **Persistent Left Ranking Leaderboard (`x: 35, y: 310–980`):**
   - Draws `1.` through `5.` slots in bold numbered badges (`#FFD700` gold for `1`, `#C0C0C0` silver for `2`, `#CD7F32` bronze for `3`, white for `4–5`).
   - Empty slots show blank/locked line until their clip plays; **active clip's rank badge pulses/highlights and reveals its 2–4 word label**, then stays visible for all remaining clips!
5. **Rank-Reveal Transition:** Crisp `0.15s` flash/whoosh + `pop.wav` (or `vine_boom.wav` on `#1`) right as each new clip starts.

### Step 5 — Captions & Audio Mastering
1. **Original Audio:** Keep raw Hindi dialogue/laughter intact, normalized with `highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=7`.
2. **SFX Mix:** Subtle `pop.wav` / `whoosh.wav` at rank-reveal timestamps (kept below dialogue level).
3. **Captions:** Auto-transcribe clip dialogue (existing transcript or lightweight Whisper/Gemini audio transcript) → bold ASS captions (`2–4` words/burst, yellow active highlight, thick black outline) positioned cleanly above the Shorts bottom UI (`MarginV=280`).

### Step 6 — Quality & Publish Gate
1. **FFprobe Verification:**
   - Resolution `1080×1920`, `30fps`, total duration **`45s – 59s`**, A/V stream drift `<= 0.25s`.
2. **Optional AI Human Review (`src/video_critic.py`):**
   - Check Clip #1 hook punch, caption readability, and audio balance.
3. **Save Feedback:** Log build stats + human notes to `channels/bigg_boss_ranking/reel_feedback.json`.

### Step 7 — Isolated Upload & Series Increment
1. Format title from `series_state.json`:
   `RANKING THE BIGG BOSS 20 FUNNIEST MOMENTS 😂🔥 | PART <N> |`
2. Upload via `youtube_upload.upload_short(..., token_path="channels/bigg_boss_ranking/youtube_token.json", privacy_status="private")`.
3. Increment `PART <N>` in `series_state.json`.
4. Flip from **`private → public`** manually after quick preview (recommended **1–2 Shorts/day** during channel warm-up).

---

## Suggested Implementation Order (When Ready to Build)
1. Install `yt-dlp` and create `channels/bigg_boss_ranking/` profile via `src/channels.py`.
2. Build `src/ranking_scraper.py` (search + heatmap/RMS slicer + `used_clips.json` dedup).
3. Build `src/ranking_render.py` (Pillow `1..5` progressive leaderboard overlays + FFmpeg `9:16` compositor + SFX).
4. Wire a **`Bigg Boss Ranking`** tab/mode into Control Studio (`http://127.0.0.1:8765`) with **Preview/Swap Clips** before rendering!
