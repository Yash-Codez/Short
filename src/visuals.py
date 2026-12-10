"""
Generates original manga-style scene illustrations via Cloudflare Workers AI
(@cf/black-forest-labs/flux-1-schnell), keyed off the scene_prompts produced
by the script generator.
"""
import base64
import time
from pathlib import Path
from typing import List

import requests

from . import config

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = [5, 15, 30]

NO_TEXT_SUFFIX = ", no text, no speech bubbles, no watermarks"


def _generate_image(prompt: str, account_id: str, api_token: str, style_key: str) -> bytes:
    """Calls Cloudflare Workers AI flux-1-schnell and returns raw JPEG bytes."""
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
        f"/ai/run/{config.CLOUDFLARE_IMAGE_MODEL}"
    )
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    style_desc = config.VISUAL_STYLES.get(style_key, config.VISUAL_STYLES[config.DEFAULT_VISUAL_STYLE])
    full_prompt = f"{prompt.strip()}, {style_desc}{NO_TEXT_SUFFIX}"[:2048]
    payload = {
        "prompt": full_prompt,
        "steps": config.CLOUDFLARE_IMAGE_STEPS,
    }

    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=90)
            if resp.status_code in RETRYABLE_STATUS_CODES and attempt < MAX_RETRIES:
                wait = RETRY_BACKOFF_SECONDS[attempt]
                print(
                    f"      (Cloudflare AI returned {resp.status_code} — "
                    f"retrying in {wait}s, attempt {attempt + 2}/{MAX_RETRIES + 1})"
                )
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            if not data.get("success", True):
                raise RuntimeError(f"Cloudflare AI error: {data.get('errors')}")
            image_b64 = data.get("result", {}).get("image")
            if not image_b64:
                raise RuntimeError(f"Cloudflare AI response missing result.image: {data}")
            return base64.b64decode(image_b64)
        except requests.RequestException as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                wait = RETRY_BACKOFF_SECONDS[attempt]
                print(
                    f"      (Cloudflare AI request error: {exc} — "
                    f"retrying in {wait}s, attempt {attempt + 2}/{MAX_RETRIES + 1})"
                )
                time.sleep(wait)
                continue
            raise

    raise RuntimeError(f"Cloudflare AI failed after retries: {last_error}")


def generate_scene_images(
    scene_prompts: List[str],
    work_dir: Path,
    visual_style: str = config.DEFAULT_VISUAL_STYLE,
) -> List[Path]:
    """Generates one manga-style image per scene prompt. Returns paths in order."""
    missing = [
        name
        for name, val in [
            ("CLOUDFLARE_ACCOUNT_ID", config.CLOUDFLARE_ACCOUNT_ID),
            ("CLOUDFLARE_API_TOKEN", config.CLOUDFLARE_API_TOKEN),
        ]
        if not val
    ]
    if missing:
        raise RuntimeError(f"Missing Cloudflare credentials: {', '.join(missing)}")

    if not scene_prompts:
        raise RuntimeError("No scene_prompts provided for image generation")

    work_dir.mkdir(parents=True, exist_ok=True)
    generated: List[Path] = []

    for i, prompt in enumerate(scene_prompts):
        print(f"      generating scene {i + 1}/{len(scene_prompts)}...")
        img_bytes = _generate_image(
            prompt, config.CLOUDFLARE_ACCOUNT_ID, config.CLOUDFLARE_API_TOKEN, visual_style
        )
        out_path = work_dir / f"scene_{i:02d}.jpg"
        out_path.write_bytes(img_bytes)
        generated.append(out_path)

    return generated


if __name__ == "__main__":
    # Quick manual test: python -m src.visuals
    imgs = generate_scene_images(
        [
            "A lone swordsman standing on a rain-soaked wooden bridge at midnight",
            "Close-up of a glowing cracked mask on a stone altar",
        ],
        Path("test_bg"),
    )
    print("Generated:", imgs)
