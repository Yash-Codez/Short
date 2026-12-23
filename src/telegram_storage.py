"""
Telegram Bot API storage layer for Shorts staging & one-tap multi-channel upload.
Uses existing env vars (telegram_token / telegram_id) or standard aliases
(TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID). Never logs secrets.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from dotenv import load_dotenv

from . import config

load_dotenv(config.ROOT_DIR / ".env")
load_dotenv(config.ROOT_DIR.parent / ".env")

TELEGRAM_MAX_MB = 49.0


def _creds() -> Tuple[str, str]:
    token = (
        os.environ.get("TELEGRAM_BOT_TOKEN")
        or os.environ.get("telegram_token")
        or ""
    ).strip()
    chat_id = (
        os.environ.get("TELEGRAM_CHAT_ID")
        or os.environ.get("telegram_id")
        or ""
    ).strip()
    if not token or not chat_id:
        raise RuntimeError("Missing Telegram credentials (telegram_token / telegram_id in .env).")
    return token, chat_id


def _api_url(token: str, method: str) -> str:
    return f"https://api.telegram.org/bot{token}/{method}"


def build_upload_keyboard(short_id: str, channel_slugs: List[str]) -> Dict:
    buttons = [
        [{"text": f"Upload PRIVATE -> @{slug}", "callback_data": f"up|{short_id}|{slug}"}]
        for slug in channel_slugs
    ]
    return {"inline_keyboard": buttons}


def upload_short_to_telegram(
    video_path: Path,
    short_id: str,
    title: str,
    niche: str,
    channel_slugs: List[str],
    width: int = 1080,
    height: int = 1920,
    duration: int = 58,
) -> Dict:
    """Uploads an MP4 (<=49 MB) to the configured Telegram storage chat with
    inline approval buttons for multi-channel private upload."""
    video_path = Path(video_path)
    if not video_path.is_file():
        raise FileNotFoundError(f"Video not found: {video_path}")
    size_mb = video_path.stat().st_size / (1024 * 1024)
    if size_mb > TELEGRAM_MAX_MB:
        raise ValueError(f"Video too large for Telegram Bot API ({size_mb:.2f} MB > {TELEGRAM_MAX_MB} MB).")

    token, chat_id = _creds()
    caption = (
        f"QUEUED | ID: {short_id}\n"
        f"Niche: {niche}\n"
        f"Title: {title}\n"
        f"Size: {size_mb:.1f} MB | Status: Waiting (Single-Use Lock)"
    )[:1020]
    reply_markup = json.dumps(build_upload_keyboard(short_id, channel_slugs))

    if shutil.which("curl.exe") or shutil.which("curl"):
        curl_bin = shutil.which("curl.exe") or shutil.which("curl")
        proc = subprocess.run(
            [
                curl_bin, "-sS", "--max-time", "600",
                "-F", f"chat_id={chat_id}",
                "-F", f"caption={caption}",
                "-F", f"width={width}",
                "-F", f"height={height}",
                "-F", f"duration={duration}",
                "-F", "supports_streaming=true",
                "-F", f"reply_markup={reply_markup}",
                "-F", f"video=@{video_path}",
                _api_url(token, "sendVideo"),
            ],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Telegram curl sendVideo failed: {proc.stderr[-300:]}")
        data = json.loads(proc.stdout)
        if not data.get("ok"):
            raise RuntimeError(f"Telegram sendVideo failed: {data.get('description', proc.stdout[:300])}")
    else:
        with open(video_path, "rb") as f:
            resp = requests.post(
                _api_url(token, "sendVideo"),
                data={
                    "chat_id": chat_id,
                    "caption": caption,
                    "width": width,
                    "height": height,
                    "duration": duration,
                    "supports_streaming": "true",
                    "reply_markup": reply_markup,
                },
                files={"video": (video_path.name, f, "video/mp4")},
                timeout=(30, 600),
            )
        data = resp.json()
        if not resp.ok or not data.get("ok"):
            raise RuntimeError(f"Telegram sendVideo failed: {data.get('description', resp.text[:300])}")
    msg = data["result"]
    video_obj = msg.get("video") or msg.get("document") or {}
    return {
        "tg_chat_id": str(msg["chat"]["id"]),
        "tg_message_id": int(msg["message_id"]),
        "tg_file_id": str(video_obj["file_id"]),
    }


def download_short_from_telegram(tg_file_id: str, dest_path: Path) -> Path:
    """Downloads a stored Short from Telegram by file_id into dest_path."""
    token, _ = _creds()
    r_info = requests.get(
        _api_url(token, "getFile"),
        params={"file_id": tg_file_id},
        timeout=30,
    )
    info = r_info.json()
    if not r_info.ok or not info.get("ok"):
        raise RuntimeError(f"Telegram getFile failed: {info.get('description', r_info.text[:300])}")
    file_path = info["result"]["file_path"]
    dl_url = f"https://api.telegram.org/file/bot{token}/{file_path}"

    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(dl_url, stream=True, timeout=180) as r_dl:
        r_dl.raise_for_status()
        with open(dest_path, "wb") as f:
            for chunk in r_dl.iter_content(chunk_size=262144):
                if chunk:
                    f.write(chunk)
    return dest_path


def update_telegram_caption(
    tg_chat_id: str,
    tg_message_id: int,
    caption: str,
    clear_buttons: bool = True,
) -> None:
    token, _ = _creds()
    payload: Dict = {
        "chat_id": tg_chat_id,
        "message_id": int(tg_message_id),
        "caption": caption[:1020],
    }
    if clear_buttons:
        payload["reply_markup"] = json.dumps({"inline_keyboard": []})
    requests.post(_api_url(token, "editMessageCaption"), data=payload, timeout=30)


def send_text(text: str, chat_id: Optional[str] = None) -> None:
    token, default_chat = _creds()
    requests.post(
        _api_url(token, "sendMessage"),
        data={"chat_id": chat_id or default_chat, "text": text[:4000]},
        timeout=20,
    )


def answer_callback(callback_query_id: str, text: str, show_alert: bool = False) -> None:
    token, _ = _creds()
    requests.post(
        _api_url(token, "answerCallbackQuery"),
        data={
            "callback_query_id": callback_query_id,
            "text": text[:190],
            "show_alert": "true" if show_alert else "false",
        },
        timeout=15,
    )


def get_updates(offset: int = 0, timeout: int = 30) -> List[dict]:
    token, _ = _creds()
    r = requests.get(
        _api_url(token, "getUpdates"),
        params={"offset": offset, "timeout": timeout, "allowed_updates": json.dumps(["callback_query", "message"])},
        timeout=timeout + 15,
    )
    data = r.json()
    return data.get("result", []) if data.get("ok") else []
