#!/usr/bin/env bash
set -euo pipefail

cd /home/ubuntu/Short
set -a
[ -f /home/ubuntu/.hermes/.env ] && source /home/ubuntu/.hermes/.env
[ -f /home/ubuntu/Short/.env ] && source /home/ubuntu/Short/.env
set +a

PROMPT="Run your autonomous YouTube Self-Learning & Growth loop using the youtube-shorts-studio skill:
1. Run .venv/bin/python -m src.hermes_cli stats to pull @healthy_haldi stats into data/yt_stats.json.
2. Run .venv/bin/python -m src.hermes_cli research to scrape @s6ayxx9 + niche Shorts into data/competitor_benchmarks.json and compute data/gap_analysis.json.
3. Read data/gap_analysis.json, data/competitor_benchmarks.json, data/reel_feedback.json (AI reviewer scores/fixes + human feedback notes), data/used_topics.json (last 15 entries), and data/active_series.json. Update data/hermes_learnings.json with winning_hooks, title_formulas, winning_hashtags, prompt_rules, avoid_patterns, and updated_at.
4. Write a concise, strictly factual growth brief to data/growth_brief.md using ONLY exact view counts and URLs from data/gap_analysis.json and data/competitor_benchmarks.json, plus your recommended next topic from data/researched_topics.json and its <12-word opening hook."

/home/ubuntu/hermes-agent/.venv/bin/hermes chat \
  --oneshot --yolo --max-turns 15 \
  --in /home/ubuntu/Short \
  -q "$PROMPT"

# Push concise growth brief to Telegram if configured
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
