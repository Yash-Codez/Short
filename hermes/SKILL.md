---
name: youtube-shorts-studio
description: Generate, preview, and upload original Manga or Sheru Bhai YouTube Shorts using the local Short pipeline.
---

# YouTube Shorts Studio Skill

Use this skill when the user asks to create, preview, or upload a YouTube Short (Manga story, multi-part series, or Sheru Bhai Hinglish Short).

## Commands (run inside the `Short/` repo directory)

0. **Research trending Shorts topics & hooks** (updates `data/researched_topics.json`):
   ```bash
   .venv/bin/python -m src.hermes_cli research
   ```

1. **Generate a script** (`standalone`, `sheru`, `series_new`, or `series_next`):
   ```bash
   .venv/bin/python -m src.hermes_cli generate --mode sheru --premise "optional premise"
   ```
   Show the user the generated `title` and beats from `work/hermes/latest_script.json` before building if they want to edit it.

2. **Build the video locally**:
   ```bash
   .venv/bin/python -m src.hermes_cli build --script-json work/hermes/latest_script.json --mode sheru --provider auto
   ```
   Send the resulting `video_path` MP4 file to the user for preview.

3. **Upload to YouTube (always default to `private` unless user explicitly says `public`)**:
   ```bash
   .venv/bin/python -m src.hermes_cli upload --build-dir <build_dir> --script-json work/hermes/latest_script.json --privacy private
   ```
