#!/usr/bin/env bash
set -euo pipefail

cd /home/ubuntu/Short
set -a
[ -f /home/ubuntu/.hermes/.env ] && source /home/ubuntu/.hermes/.env
[ -f /home/ubuntu/Short/.env ] && source /home/ubuntu/Short/.env
set +a

PROMPT="Run your autonomous YouTube Self-Learning & Growth loop using the youtube-shorts-studio skill:
1. Run .venv/bin/python -m src.hermes_cli stats to pull YouTube performance stats into data/yt_stats.json.
2. Run .venv/bin/python -m src.hermes_cli research to gather fresh trends into data/researched_topics.json.
3. Inspect data/yt_stats.json, data/used_topics.json (last 15 entries), and data/active_series.json, then update data/hermes_learnings.json (JSON with winning_hooks, prompt_rules, avoid_patterns, updated_at) so future scripts automatically improve.
4. Write a crisp growth & scripting brief to data/growth_brief.md summarizing what you learned from YT stats + 3 high-retention video ideas (1 Manga 4-part saga, 1 Sheru Bhai Hinglish Reel, 1 Watch-Hour Long-Form hook)."

/home/ubuntu/hermes-agent/.venv/bin/hermes chat \
  --oneshot --yolo --max-turns 15 \
  --in /home/ubuntu/Short \
  -q "$PROMPT"

# Deliver the brief directly to Telegram
if [ -f /home/ubuntu/Short/data/growth_brief.md ] && [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_HOME_CHANNEL:-}" ]; then
  /home/ubuntu/Short/.venv/bin/python - <<'PY'
import os, requests
from pathlib import Path
text = Path("/home/ubuntu/Short/data/growth_brief.md").read_text(encoding="utf-8")[:3800]
requests.post(
    f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
    json={"chat_id": os.environ["TELEGRAM_HOME_CHANNEL"], "text": text},
    timeout=15,
)
PY
fi
