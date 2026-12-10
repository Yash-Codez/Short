"""
Lightweight, thread-safe FastAPI image generation server for free
Google Colab (T4) or Kaggle (T4 x2) GPUs.

Uses stabilityai/sdxl-turbo (ungated, ~6.5 GB VRAM in fp16, ~1.5s per 768x1344
9:16 image on a 15 GB T4 GPU).
"""
import io
import os
import secrets
import threading
from typing import Optional

import torch
from diffusers import AutoPipelineForText2Image
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

MODEL_ID = os.environ.get("GPU_MODEL_ID", "stabilityai/sdxl-turbo")
API_TOKEN = os.environ.get("GPU_API_TOKEN") or secrets.token_urlsafe(24)

app = FastAPI(title="Short Free T4 GPU Server")
_gpu_lock = threading.Lock()
_pipe = None


def _get_pipe():
    global _pipe
    if _pipe is None:
        dtype = torch.float16 if torch.cuda.is_available() else torch.float32
        _pipe = AutoPipelineForText2Image.from_pretrained(
            MODEL_ID,
            torch_dtype=dtype,
            variant="fp16" if dtype == torch.float16 else None,
        )
        if torch.cuda.is_available():
            _pipe = _pipe.to("cuda")
            _pipe.enable_attention_slicing()
    return _pipe


class GenerateRequest(BaseModel):
    prompt: str
    width: int = 768
    height: int = 1344
    steps: int = 4
    seed: Optional[int] = None


@app.get("/health")
def health():
    cuda = torch.cuda.is_available()
    return {
        "status": "ok",
        "model": MODEL_ID,
        "cuda": cuda,
        "device": torch.cuda.get_device_name(0) if cuda else "cpu",
    }


@app.post("/generate")
def generate(req: GenerateRequest, authorization: Optional[str] = Header(default=None)):
    if API_TOKEN:
        expected = f"Bearer {API_TOKEN}"
        if authorization != expected:
            raise HTTPException(status_code=401, detail="Invalid or missing GPU_API_TOKEN")

    w = max(512, min(1024, (req.width // 64) * 64))
    h = max(512, min(1344, (req.height // 64) * 64))
    steps = max(1, min(8, req.steps))

    with _gpu_lock:
        pipe = _get_pipe()
        generator = None
        if req.seed is not None:
            dev = "cuda" if torch.cuda.is_available() else "cpu"
            generator = torch.Generator(device=dev).manual_seed(req.seed)

        # sdxl-turbo works best at guidance_scale=0.0 with 2-4 steps
        guidance = 0.0 if "turbo" in MODEL_ID.lower() else 1.0
        result = pipe(
            prompt=req.prompt,
            width=w,
            height=h,
            num_inference_steps=steps,
            guidance_scale=guidance,
            generator=generator,
        )
        img = result.images[0]
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    return Response(content=buf.getvalue(), media_type="image/jpeg")
