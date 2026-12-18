"""
Central configuration for the Shorts pipeline.
Everything you're likely to want to tune lives here instead of being
scattered across modules.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
for _env_path in (ROOT_DIR / ".env", ROOT_DIR.parent / ".env"):
    if _env_path.is_file():
        load_dotenv(_env_path, override=False)

# --- Secrets / API keys (set as env vars locally via .env, or as
# GitHub Actions repo secrets in production — see README) -------------------
def _env(name: str) -> str:
    """Reads an env var and strips stray whitespace/newlines. A trailing
    newline is an easy mistake when pasting a value into a GitHub Actions
    secret box, and it silently breaks anything that puts the value
    straight into an HTTP header (like Pexels' Authorization header) —
    that's what caused the 'Invalid header value' crash."""
    return os.environ.get(name, "").strip()


GEMINI_API_KEY = _env("GEMINI_API_KEY")
CLOUDFLARE_ACCOUNT_ID = _env("CLOUDFLARE_ACCOUNT_ID")
CLOUDFLARE_API_TOKEN = _env("CLOUDFLARE_API_TOKEN")
CUSTOM_GPU_URL = _env("CUSTOM_GPU_URL")      # optional Colab/Kaggle trycloudflare URL
CUSTOM_GPU_TOKEN = _env("CUSTOM_GPU_TOKEN")  # optional Bearer token for CUSTOM_GPU_URL
GPU_REGISTRY_URL = _env("GPU_REGISTRY_URL")  # optional EC2 registry URL for auto-updating GPU URL
GPU_REGISTRY_KEY = _env("GPU_REGISTRY_KEY")  # shared secret for GPU_REGISTRY_URL
YT_CLIENT_ID = _env("YT_CLIENT_ID")
YT_CLIENT_SECRET = _env("YT_CLIENT_SECRET")
YT_REFRESH_TOKEN = _env("YT_REFRESH_TOKEN")

# --- Paths -------------------------------------------------------------
ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
WORK_DIR = ROOT_DIR / "work"          # scratch space, wiped each run
TOPICS_LOG = DATA_DIR / "used_topics.json"   # history, committed back to git
SERIES_STATE_FILE = DATA_DIR / "active_series.json"  # active multi-part saga state
RESEARCHED_TOPICS_FILE = DATA_DIR / "researched_topics.json"  # trending topics scraped by Hermes/researcher
YT_STATS_FILE = DATA_DIR / "yt_stats.json"  # collected YouTube video performance stats
HERMES_LEARNINGS_FILE = DATA_DIR / "hermes_learnings.json"  # self-learned prompt & hook rules
COMPETITOR_BENCHMARKS_FILE = DATA_DIR / "competitor_benchmarks.json"  # real YT channel/view benchmarks
KNOWLEDGE_GRAPH_FILE = DATA_DIR / "knowledge_graph.json"  # Obsidian/InfraNodus-style topic cluster graph
DEFAULT_SERIES_PARTS = 4

# --- Cloudflare Workers AI (image generation) ----------------------------
CLOUDFLARE_IMAGE_MODEL = "@cf/black-forest-labs/flux-1-schnell"
CLOUDFLARE_IMAGE_STEPS = 2  # 4 Shorts x 9-10 scenes x 2 steps fits inside 10k free neurons/day

# --- Content / script generation ----------------------------------------
# Google retires Gemini model IDs with little warning — gemini-2.5-flash,
# what this was originally set to, started returning 404 "no longer
# available to new users" for newly-created API keys (confirmed by your
# July 11 2026 run). script_gen.py tries these in order and automatically
# falls through on that specific 404 (or retries on 429/500/503), so one
# tier having issues doesn't take the whole pipeline down.
#
# Order is cheapest/fastest first, escalating only on failure:
#   1. "gemini-flash-lite-latest" — cheapest/fastest tier, tried first.
#   2. "gemini-flash-latest"      — the mid-tier alias, used if lite fails.
#   3. "gemini-pro-latest"        — heaviest/most capable, last resort.
# NOTE: verify these three exact ID strings against
# https://ai.google.dev/gemini-api/docs/models before relying on this —
# Google's aliases and pinned names shift over time (as the note above
# describes), so treat this as a starting point, not a guarantee.
GEMINI_MODEL_CANDIDATES = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
]

# How many past topic labels get fed to Gemini as "don't repeat these."
# Kept compact (40 topic-only labels) to minimize input tokens; offline
# SequenceMatcher still checks the full LOCAL_DEDUP_LIMIT window for free.
TOPIC_HISTORY_LIMIT = 40
LOCAL_DEDUP_LIMIT = 200

# Broad, algorithm-friendly pool. The script generator picks ONE angle per
# video but always writes it in the same voice/format (see PROMPT below),
# so the channel still reads as one coherent identity rather than random
# AI-generated filler — see the note on YouTube's "inauthentic content"
# policy in the README before you change this.
CONTENT_ANGLES = [
    "Emergency Broadcasts & Strange Signals — analog horror warning or eerie transmission",
    "Forbidden Places & Unwritten Rules — chilling survival rule in a restricted location",
    "Late-Night Warnings & Everyday Creepy Habits — uncanny rule about mirrors, doors, or 3 AM",
    "Unexplained Folklore & Why Mysteries — eerie 'why' phenomenon with a dark twist",
    "Glitches, Mimics & Uncanny Encounters — doppelganger, mimic, or reality glitch thriller",
    "a dark fantasy tale about a cursed artifact with an unexpected cost",
    "a psychological thriller about a time loop or doppelganger dilemma",
]

TARGET_SCRIPT_WORDS = "75-85"    # ≈ 29-31 seconds spoken with emotion holds
TARGET_SHORT_MIN_SEC = 29.0
TARGET_SHORT_MAX_SEC = 31.0

HOOK_STYLES = {
    "forbidden_rule": "Open with a strict, unsettling rule in this world and someone breaking it.",
    "paradox": "Open with a counterintuitive statement or impossible contradiction that demands an explanation.",
    "countdown": "Open with an urgent ticking clock, limit, or final second before disaster.",
    "betrayal": "Open mid-betrayal or right as a trusted ally reveals a chilling truth.",
    "cold_open": "Drop straight into the middle of high-stakes action with zero exposition.",
}

VISUAL_STYLES = {
    "manga_ink": (
        "Japanese manga illustration style, crisp black ink linework, "
        "dramatic screentone shading, cinematic framing, high contrast"
    ),
    "dark_seinen": (
        "dark seinen manga panel art, heavy ink shadows, gritty crosshatching, "
        "moody atmospheric lighting, dramatic close-up composition"
    ),
    "cyberpunk_manga": (
        "cyberpunk manga illustration, sharp ink lines with neon cyan and crimson "
        "rim lighting, rain-slicked futuristic city, high contrast"
    ),
    "colored_webtoon": (
        "cinematic full-color anime webtoon panel, dramatic cel shading, "
        "vivid rim lighting, expressive character art, clean composition"
    ),
    "sheru_3d": (
        "3D CGI cinematic animation style, anthropomorphic muscular lion mafia boss "
        "wearing a sharp tailored suit, dark aviator sunglasses, heavy gold chain, "
        "dramatic luxury lighting, ultra detailed fur"
    ),
}
DEFAULT_VISUAL_STYLE = "manga_ink"

SHERU_ANGLES = [
    "luxury car showroom where a snobby manager insults Sheru Bhai's loyal driver, so Sheru buys the entire dealership",
    "police station where a corrupt inspector tries to frame Sheru Bhai's younger brother, until one phone call flips the room",
    "5-star rooftop restaurant where an arrogant billionaire mocks Sheru Bhai's table, not knowing Sheru owns the hotel chain",
    "high-stakes underground auction where rivals laugh at Sheru Bhai's bid, until he drops the deed to their own empire",
    "rainy midnight highway ambush where 20 goons surround Sheru Bhai's car, and he steps out alone without blinking",
]

# --- Voice & Audio Design (edge-tts + FFmpeg) ------------------------------
TTS_VOICE = "en-US-ChristopherNeural"   # run `edge-tts --list-voices` for options
TTS_RATE = "+8%"                        # slightly faster reads better on Shorts
ENABLE_VOICE_EMOTIONS = True
ENABLE_DIALOGUE_VOICES = True
ENABLE_SFX_AMBIENCE = True
ENABLE_STORYLINE_MUSIC = True
ENABLE_VOICE_MASTERING = True

DIALOGUE_VOICE_MAP = {
    "narrator": "en-US-ChristopherNeural",
    "protagonist": "en-US-GuyNeural",
    "antagonist": "en-US-SteffanNeural",
    "mysterious": "en-US-AriaNeural",
    "sheru": "hi-IN-MadhurNeural",
    "opponent": "en-IN-PrabhatNeural",
}

# --- Video -------------------------------------------------------------
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
VIDEO_FPS = 30

# Caption styling (burned-in ASS subtitles)
CAPTION_FONT = "DejaVu Sans"     # bundled on most Linux runners incl. GitHub Actions
CAPTION_FONT_SIZE = 90
CAPTION_WORDS_PER_CHUNK = 1       # word-by-word captions

# --- YouTube -------------------------------------------------------------
YT_CATEGORY_ID = "24"     # "Entertainment" — see videoCategories.list for others
YT_PRIVACY_STATUS = "private"
