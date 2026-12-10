"""
Generates original scene illustrations via Cloudflare Workers AI
(@cf/black-forest-labs/flux-1-schnell), with automatic free fallback to
Pollinations.ai (model=flux) whenever Cloudflare's daily 10k-neuron quota
or rate limit (429) is reached.
"""
import base64
import random
import time
import urllib.parse
from pathlib import Path
from typing import List

import requests

from . import config

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_RETRIES = 2
RETRY_BACKOFF_SECONDS = [10, 25]
INTER_REQUEST_DELAY_SECONDS = 1.5

NO_TEXT_SUFFIX = ", no text, no speech bubbles, no watermarks"


def _build_full_prompt(prompt: str, style_key: str) -> str:
    style_desc = config.VISUAL_STYLES.get(
        style_key, config.VISUAL_STYLES[config.DEFAULT_VISUAL_STYLE]
    )
    return f"{prompt.strip()}, {style_desc}{NO_TEXT_SUFFIX}"[:2048]


def _generate_cloudflare_image(
    prompt: str, account_id: str, api_token: str, style_key: str
) -> bytes:
    """Calls Cloudflare Workers AI flux-1-schnell and returns raw JPEG bytes."""
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
        f"/ai/run/{config.CLOUDFLARE_IMAGE_MODEL}"
    )
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "prompt": _build_full_prompt(prompt, style_key),
        "steps": config.CLOUDFLARE_IMAGE_STEPS,
    }

    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=90)
            # Fail fast on daily neuron quota exhaustion (code 4006)
            if resp.status_code == 429 and "4006" in resp.text:
                resp.raise_for_status()
            if resp.status_code in RETRYABLE_STATUS_CODES and attempt < MAX_RETRIES:
                retry_after = resp.headers.get("Retry-After")
                wait = (
                    int(retry_after)
                    if (retry_after and retry_after.isdigit())
                    else RETRY_BACKOFF_SECONDS[attempt]
                )
                print(
                    f"      (Cloudflare AI {resp.status_code} — retrying in {wait}s, "
                    f"attempt {attempt + 2}/{MAX_RETRIES + 1})"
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
            if isinstance(exc, requests.HTTPError) and exc.response is not None:
                if exc.response.status_code == 429 and "4006" in exc.response.text:
                    raise
            if attempt < MAX_RETRIES:
                wait = RETRY_BACKOFF_SECONDS[attempt]
                time.sleep(wait)
                continue
            raise

    raise RuntimeError(f"Cloudflare AI failed after retries: {last_error}")


def _generate_pollinations_image(prompt: str, style_key: str) -> bytes:
    """Free zero-key fallback via Pollinations.ai default model (native 9:16)."""
    full_prompt = _build_full_prompt(prompt, style_key)[:900]
    encoded = urllib.parse.quote(full_prompt, safe="")
    seed = random.randint(1, 999_999)
    url = (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width=512&height=896&nologo=true&seed={seed}"
    )

    for attempt in range(MAX_RETRIES + 1):
        resp = requests.get(url, timeout=90)
        if resp.status_code == 402:
            if config.HF_TOKEN:
                return _generate_hf_image(full_prompt)
            raise RuntimeError(
                "Cloudflare free 10,000 neurons/day quota is exhausted (resets at 00:00 UTC / 5:30 AM IST), "
                "and Pollinations returned 402 Payment Required. Add a free HF_TOKEN to .env for extra daily builds."
            )
        if resp.status_code in RETRYABLE_STATUS_CODES and attempt < MAX_RETRIES:
            time.sleep(RETRY_BACKOFF_SECONDS[attempt])
            continue
        resp.raise_for_status()
        if not resp.headers.get("content-type", "").startswith("image/") or len(resp.content) < 2000:
            raise RuntimeError(f"Pollinations returned non-image response ({len(resp.content)} bytes)")
        return resp.content

    raise RuntimeError("Pollinations image generation failed after retries")


def _generate_hf_image(full_prompt: str) -> bytes:
    """Optional free-tier fallback via Hugging Face Inference API (FLUX.1-schnell)."""
    resp = requests.post(
        "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
        headers={"Authorization": f"Bearer {config.HF_TOKEN}"},
        json={"inputs": full_prompt[:900]},
        timeout=90,
    )
    resp.raise_for_status()
    return resp.content


def _generate_aihorde_image(full_prompt: str) -> bytes:
    """Free community fallback via AI Horde (512x512, anonymous key)."""
    headers = {"apikey": "0000000000", "Client-Agent": "ShortStudio:1.0"}
    resp = requests.post(
        "https://aihorde.net/api/v2/generate/async",
        headers=headers,
        json={"prompt": full_prompt[:900], "params": {"width": 512, "height": 512, "steps": 20}},
        timeout=30,
    )
    resp.raise_for_status()
    job_id = resp.json()["id"]
    for _ in range(30):
        time.sleep(3)
        chk = requests.get(f"https://aihorde.net/api/v2/generate/check/{job_id}", timeout=20).json()
        if chk.get("done"):
            break
    status = requests.get(f"https://aihorde.net/api/v2/generate/status/{job_id}", timeout=20).json()
    gens = status.get("generations", [])
    if not gens:
        raise RuntimeError("AI Horde returned no generations")
    img_url = gens[0]["img"]
    if img_url.startswith("http"):
        return requests.get(img_url, timeout=60).content
    return base64.b64decode(img_url)


def generate_scene_images(
    scene_prompts: List[str],
    work_dir: Path,
    visual_style: str = config.DEFAULT_VISUAL_STYLE,
    provider: str = "auto",
) -> List[Path]:
    """Generates one scene image per prompt.
    provider: 'auto' (Cloudflare first, Pollinations on 429), 'cloudflare', or 'pollinations'.
    """
    if not scene_prompts:
        raise RuntimeError("No scene_prompts provided for image generation")

    cf_ready = bool(config.CLOUDFLARE_ACCOUNT_ID and config.CLOUDFLARE_API_TOKEN)
    if provider == "cloudflare" and not cf_ready:
        raise RuntimeError("Missing Cloudflare credentials (CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN)")

    work_dir.mkdir(parents=True, exist_ok=True)
    generated: List[Path] = []
    use_pollinations = provider == "pollinations" or (provider == "auto" and not cf_ready)

    for i, prompt in enumerate(scene_prompts):
        if i > 0:
            time.sleep(INTER_REQUEST_DELAY_SECONDS)

        if use_pollinations:
            print(f"      generating scene {i + 1}/{len(scene_prompts)} (Pollinations Flux)...")
            img_bytes = _generate_pollinations_image(prompt, visual_style)
        else:
            print(f"      generating scene {i + 1}/{len(scene_prompts)} (Cloudflare Flux)...")
            try:
                img_bytes = _generate_cloudflare_image(
                    prompt, config.CLOUDFLARE_ACCOUNT_ID, config.CLOUDFLARE_API_TOKEN, visual_style
                )
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                if status == 429 and provider == "auto":
                    print("      (Cloudflare 429 quota reached — switching to free Pollinations.ai fallback)")
                    use_pollinations = True
                    img_bytes = _generate_pollinations_image(prompt, visual_style)
                else:
                    raise

        out_path = work_dir / f"scene_{i:02d}.jpg"
        out_path.write_bytes(img_bytes)
        generated.append(out_path)

    return generated


if __name__ == "__main__":
    imgs = generate_scene_images(
        ["A lone swordsman standing on a rain-soaked wooden bridge at midnight"],
        Path("test_bg"),
    )
    print("Generated:", imgs)
