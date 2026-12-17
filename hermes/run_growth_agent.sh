#!/usr/bin/env bash
set -euo pipefail

cd /home/ubuntu/Short
set -a
[ -f /home/ubuntu/.hermes/.env ] && source /home/ubuntu/.hermes/.env
[ -f /home/ubuntu/Short/.env ] && source /home/ubuntu/Short/.env
set +a

PROMPT="Run your autonomous YouTube Self-Learning & Growth loop using the youtube-shorts-studio skill:
1. Run .venv/bin/python -m src.hermes_cli stats to pull YouTube performance stats into data/yt_stats.json.
2. Run .venv/bin/python -m src.hermes_cli research to scrape our primary competitor https://www.youtube.com/@s6ayxx9 and niche Shorts (into data/competitor_benchmarks.json) and refresh data/researched_topics.json.
3. Read data/competitor_benchmarks.json, data/yt_stats.json, data/used_topics.json (last 15 entries), and data/active_series.json. Update data/hermes_learnings.json with REAL winning_hooks (<15 words extracted from top scraped Shorts transcripts), concrete script prompt_rules (pacing, dialogue, cold-open structure), avoid_patterns, and updated_at.
4. Write a concise, data-backed growth brief to data/growth_brief.md citing REAL Shorts from data/competitor_benchmarks.json (channel, exact views, duration, URL, and why their opening_hook works), plus your recommended next topic from data/researched_topics.json and its <15-word opening script hook."

/home/ubuntu/hermes-agent/.venv/bin/hermes chat \
  --oneshot --yolo --max-turns 15 \
  --in /home/ubuntu/Short \
  -q "$PROMPT"

# Also push the concise growth brief to Telegram if configured
if [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_CHAT_ID:-}" ] && [ -f data/growth_brief.md ]; then
  /home/ubuntu/Short/.venv/bin/python -c "
import os, requests
txt = open('data/growth_brief.md', encoding='utf-8').read()[:3800]
requests.post(
    f'https://api.telegram.org/bot{os.environ[\"TELEGRAM_BOT_TOKEN\"]}/sendMessage',
    json={'chat_id': os.environ['TELEGRAM_CHAT_ID'], 'text': txt},
    timeout=15,
)
"
fi
