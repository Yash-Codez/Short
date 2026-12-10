"""
Generates original scene illustrations via Cloudflare Workers AI
(@cf/black-forest-labs/flux-1-schnell), with automatic fallback to
Together AI (TOGETHER_API_KEY), Fal.ai (FAL_KEY), or Pollinations.ai
whenever Cloudflare's daily 10k-neuron quota or rate limit (429) is reached.
"""
import base64
import random
import time
import urllib.parse
from pathlib import Path
from typing import List, Optional

import requests

from . import config, gpu_registry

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
                time.sleep(RETRY_BACKOFF_SECONDS[attempt])
                continue
            raise

    raise RuntimeError(f"Cloudflare AI failed after retries: {last_error}")


def _resolve_gpu_creds(
    gpu_url: Optional[str] = None,
    gpu_token: Optional[str] = None,
) -> tuple[str, str]:
    if gpu_url:
        return gpu_url.rstrip("/"), (gpu_token if gpu_token is not None else config.CUSTOM_GPU_TOKEN)
    live_url, live_tok = gpu_registry.fetch_live_gpu()
    return live_url, (gpu_token if gpu_token is not None else live_tok)


def _generate_custom_gpu_image(
    prompt: str,
    style_key: str,
    gpu_url: Optional[str] = None,
    gpu_token: Optional[str] = None,
    width: int = 768,
    height: int = 1344,
) -> bytes:
    """Calls a self-hosted Colab/Kaggle T4 GPU server (colab_kaggle/server.py)."""
    url, token = _resolve_gpu_creds(gpu_url, gpu_token)
    if not url:
        raise RuntimeError("CUSTOM_GPU_URL is not set")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    resp = requests.post(
        f"{url}/generate",
        headers=headers,
        json={
            "prompt": _build_full_prompt(prompt, style_key)[:1500],
            "width": width,
            "height": height,
            "steps": 4,
            "seed": random.randint(1, 999_999),
        },
        timeout=90,
    )
    resp.raise_for_status()
    if len(resp.content) < 2000:
        raise RuntimeError("Custom GPU server returned invalid image payload")
    return resp.content


def _generate_custom_gpu_video(
    prompt: str,
    style_key: str,
    gpu_url: Optional[str] = None,
    gpu_token: Optional[str] = None,
) -> bytes:
    """Calls Colab/Kaggle SDXL-Turbo -> SVD async endpoint to avoid Cloudflare 524 100s timeouts."""
    url, token = _resolve_gpu_creds(gpu_url, gpu_token)
    if not url:
        raise RuntimeError("CUSTOM_GPU_URL is not set")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    payload = {
        "prompt": _build_full_prompt(prompt, style_key)[:1500],
        "width": 576,
        "height": 1024,
        "steps": 4,
        "num_frames": 14,
        "fps": 7,
        "motion_bucket_id": 127,
        "seed": random.randint(1, 999_999),
    }

    start_resp = requests.post(f"{url}/generate-video-async", headers=headers, json=payload, timeout=30)
    if start_resp.status_code == 404:
        # Backward compatibility with older sync server
        resp = requests.post(f"{url}/generate-video", headers=headers, json=payload, timeout=180)
        resp.raise_for_status()
        return resp.content

    start_resp.raise_for_status()
    job_id = start_resp.json()["job_id"]

    for _ in range(90):  # up to 6 minutes (covers first-run SVD model download)
        time.sleep(4)
        st = requests.get(f"{url}/jobs/{job_id}", headers=headers, timeout=20)
        st.raise_for_status()
        j = st.json()
        if j["status"] == "done":
            res = requests.get(f"{url}/jobs/{job_id}/result", headers=headers, timeout=60)
            res.raise_for_status()
            if len(res.content) < 5000:
                raise RuntimeError("Custom GPU server returned invalid video payload")
            return res.content
        if j["status"] == "error":
            raise RuntimeError(f"Custom GPU video job failed: {j.get('error')}")

    raise RuntimeError("Custom GPU video job timed out after 6 minutes")


def _generate_together_image(prompt: str, style_key: str) -> bytes:
    """Calls Together AI FLUX.1-schnell (native 9:16, base64 output)."""
    if not config.TOGETHER_API_KEY:
        raise RuntimeError("TOGETHER_API_KEY is not set")
    resp = requests.post(
        "https://api.together.ai/v1/images/generations",
        headers={
            "Authorization": f"Bearer {config.TOGETHER_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": "black-forest-labs/FLUX.1-schnell",
            "prompt": _build_full_prompt(prompt, style_key)[:1500],
            "width": 768,
            "height": 1344,
            "steps": 4,
            "n": 1,
            "response_format": "base64",
        },
        timeout=90,
    )
    resp.raise_for_status()
    data = resp.json().get("data", [])
    if not data or not data[0].get("b64_json"):
        raise RuntimeError(f"Together AI response missing b64_json: {resp.text[:300]}")
    return base64.b64decode(data[0]["b64_json"])


def _generate_fal_image(prompt: str, style_key: str) -> bytes:
    """Calls Fal.ai FLUX.1-schnell (portrait 9:16)."""
    if not config.FAL_KEY:
        raise RuntimeError("FAL_KEY is not set")
    resp = requests.post(
        "https://fal.run/fal-ai/flux/schnell",
        headers={
            "Authorization": f"Key {config.FAL_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "prompt": _build_full_prompt(prompt, style_key)[:1500],
            "image_size": "portrait_16_9",
            "num_inference_steps": 4,
        },
        timeout=90,
    )
    resp.raise_for_status()
    images = resp.json().get("images", [])
    if not images or not images[0].get("url"):
        raise RuntimeError(f"Fal.ai response missing images[0].url: {resp.text[:300]}")
    img_resp = requests.get(images[0]["url"], timeout=60)
    img_resp.raise_for_status()
    return img_resp.content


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
            raise RuntimeError(
                "Cloudflare free 10,000 neurons/day quota is exhausted (resets at 00:00 UTC / 5:30 AM IST), "
                "and Pollinations returned 402 Payment Required. Add TOGETHER_API_KEY or FAL_KEY to .env for extra builds."
            )
        if resp.status_code in RETRYABLE_STATUS_CODES and attempt < MAX_RETRIES:
            time.sleep(RETRY_BACKOFF_SECONDS[attempt])
            continue
        resp.raise_for_status()
        if not resp.headers.get("content-type", "").startswith("image/") or len(resp.content) < 2000:
            raise RuntimeError(f"Pollinations returned non-image response ({len(resp.content)} bytes)")
        return resp.content

    raise RuntimeError("Pollinations image generation failed after retries")


def _generate_with_fallback(
    prompt: str,
    style_key: str,
    custom_gpu_url: Optional[str] = None,
    custom_gpu_token: Optional[str] = None,
    animate_video: bool = False,
) -> tuple[bytes, str, str]:
    """Picks the best available fallback provider when Cloudflare is unavailable."""
    has_custom_gpu = bool(custom_gpu_url or config.CUSTOM_GPU_URL or (config.GPU_REGISTRY_URL and config.GPU_REGISTRY_KEY))
    if has_custom_gpu:
        if animate_video:
            return _generate_custom_gpu_video(prompt, style_key, custom_gpu_url, custom_gpu_token), "custom_gpu", ".mp4"
        return _generate_custom_gpu_image(prompt, style_key, custom_gpu_url, custom_gpu_token), "custom_gpu", ".jpg"
    if config.TOGETHER_API_KEY:
        return _generate_together_image(prompt, style_key), "together", ".jpg"
    if config.FAL_KEY:
        return _generate_fal_image(prompt, style_key), "fal", ".jpg"
    return _generate_pollinations_image(prompt, style_key), "pollinations", ".jpg"


def generate_scene_images(
    scene_prompts: List[str],
    work_dir: Path,
    visual_style: str = config.DEFAULT_VISUAL_STYLE,
    provider: str = "auto",
    custom_gpu_url: Optional[str] = None,
    custom_gpu_token: Optional[str] = None,
    animate_video: bool = False,
    width: int = 768,
    height: int = 1344,
) -> List[Path]:
    """Generates one scene image (or SVD MP4 clip when animate_video=True) per prompt.
    provider: 'auto', 'cloudflare', 'custom_gpu', 'together', 'fal', or 'pollinations'.
    """
    if not scene_prompts:
        raise RuntimeError("No scene_prompts provided for image generation")

    cf_ready = bool(config.CLOUDFLARE_ACCOUNT_ID and config.CLOUDFLARE_API_TOKEN)
    if provider == "cloudflare" and not cf_ready:
        raise RuntimeError("Missing Cloudflare credentials (CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN)")

    work_dir.mkdir(parents=True, exist_ok=True)
    generated: List[Path] = []
    active = provider
    if active == "auto" and not cf_ready:
        active = "fallback"

    for i, prompt in enumerate(scene_prompts):
        if i > 0:
            time.sleep(INTER_REQUEST_DELAY_SECONDS)

        ext = ".jpg"
        if active == "custom_gpu":
            if animate_video:
                print(f"      generating scene {i + 1}/{len(scene_prompts)} (Colab/Kaggle SDXL->SVD video)...")
                img_bytes = _generate_custom_gpu_video(
                    prompt, visual_style, custom_gpu_url, custom_gpu_token
                )
                ext = ".mp4"
            else:
                print(f"      generating scene {i + 1}/{len(scene_prompts)} (Colab/Kaggle T4 GPU)...")
                img_bytes = _generate_custom_gpu_image(
                    prompt, visual_style, custom_gpu_url, custom_gpu_token,
                    width=width, height=height,
                )
        elif active == "together":
            print(f"      generating scene {i + 1}/{len(scene_prompts)} (Together FLUX)...")
            img_bytes = _generate_together_image(prompt, visual_style)
        elif active == "fal":
            print(f"      generating scene {i + 1}/{len(scene_prompts)} (Fal.ai FLUX)...")
            img_bytes = _generate_fal_image(prompt, visual_style)
        elif active == "pollinations":
            print(f"      generating scene {i + 1}/{len(scene_prompts)} (Pollinations)...")
            img_bytes = _generate_pollinations_image(prompt, visual_style)
        elif active == "fallback":
            img_bytes, used, ext = _generate_with_fallback(
                prompt, visual_style, custom_gpu_url, custom_gpu_token, animate_video=animate_video
            )
            print(f"      generating scene {i + 1}/{len(scene_prompts)} ({used})...")
            active = used
        else:
            print(f"      generating scene {i + 1}/{len(scene_prompts)} (Cloudflare Flux)...")
            try:
                img_bytes = _generate_cloudflare_image(
                    prompt, config.CLOUDFLARE_ACCOUNT_ID, config.CLOUDFLARE_API_TOKEN, visual_style
                )
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                if status == 429 and provider == "auto":
                    img_bytes, used, ext = _generate_with_fallback(
                        prompt, visual_style, custom_gpu_url, custom_gpu_token, animate_video=animate_video
                    )
                    print(f"      (Cloudflare 429 — switched to {used} fallback)")
                    active = used
                else:
                    raise

        out_path = work_dir / f"scene_{i:02d}{ext}"
        out_path.write_bytes(img_bytes)
        generated.append(out_path)

    return generated


if __name__ == "__main__":
    imgs = generate_scene_images(
        ["A lone swordsman standing on a rain-soaked wooden bridge at midnight"],
        Path("test_bg"),
    )
    print("Generated:", imgs)
