"""
Lightweight, thread-safe FastAPI image & video generation server for free
Google Colab (T4) or Kaggle (T4 x2) GPUs.

- /generate       -> SDXL-Turbo (fp16, ~1.5s per 768x1344 9:16 JPEG)
- /generate-video -> SDXL-Turbo keyframe -> Stable Video Diffusion (SVD)
                     image-to-video MP4 clip with model CPU offload to stay
                     under 15 GB T4 VRAM.
"""
import io
import os
import secrets
import tempfile
import threading
from typing import Optional

import torch
from diffusers import AutoPipelineForText2Image, StableVideoDiffusionPipeline
from diffusers.utils import export_to_video
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

MODEL_ID = os.environ.get("GPU_MODEL_ID", "stabilityai/sdxl-turbo")
SVD_MODEL_ID = os.environ.get("SVD_MODEL_ID", "stabilityai/stable-video-diffusion-img2vid")
API_TOKEN = os.environ.get("GPU_API_TOKEN") or secrets.token_urlsafe(24)

app = FastAPI(title="Short Free T4 GPU Server")
_gpu_lock = threading.Lock()
_pipe = None
_svd_pipe = None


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
            _pipe.enable_model_cpu_offload()
            _pipe.enable_attention_slicing()
    return _pipe


def _get_svd_pipe():
    global _svd_pipe
    if _svd_pipe is None:
        dtype = torch.float16 if torch.cuda.is_available() else torch.float32
        _svd_pipe = StableVideoDiffusionPipeline.from_pretrained(
            SVD_MODEL_ID,
            torch_dtype=dtype,
            variant="fp16" if dtype == torch.float16 else None,
        )
        if torch.cuda.is_available():
            _svd_pipe.enable_model_cpu_offload()
    return _svd_pipe


class GenerateRequest(BaseModel):
    prompt: str
    width: int = 768
    height: int = 1344
    steps: int = 4
    seed: Optional[int] = None


class GenerateVideoRequest(BaseModel):
    prompt: str
    width: int = 576
    height: int = 1024
    steps: int = 4
    num_frames: int = 14
    fps: int = 7
    motion_bucket_id: int = 127
    seed: Optional[int] = None


def _check_auth(authorization: Optional[str]) -> None:
    if API_TOKEN and authorization != f"Bearer {API_TOKEN}":
        raise HTTPException(status_code=401, detail="Invalid or missing GPU_API_TOKEN")


@app.get("/health")
def health():
    cuda = torch.cuda.is_available()
    return {
        "status": "ok",
        "model": MODEL_ID,
        "svd_model": SVD_MODEL_ID,
        "supports_video": True,
        "cuda": cuda,
        "device": torch.cuda.get_device_name(0) if cuda else "cpu",
    }


@app.post("/generate")
def generate(req: GenerateRequest, authorization: Optional[str] = Header(default=None)):
    _check_auth(authorization)
    w = max(512, min(1024, (req.width // 64) * 64))
    h = max(512, min(1344, (req.height // 64) * 64))
    steps = max(1, min(8, req.steps))

    with _gpu_lock:
        pipe = _get_pipe()
        generator = None
        if req.seed is not None:
            dev = "cuda" if torch.cuda.is_available() else "cpu"
            generator = torch.Generator(device=dev).manual_seed(req.seed)

        guidance = 0.0 if "turbo" in MODEL_ID.lower() else 1.0
        img = pipe(
            prompt=req.prompt,
            width=w,
            height=h,
            num_inference_steps=steps,
            guidance_scale=guidance,
            generator=generator,
        ).images[0]

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    return Response(content=buf.getvalue(), media_type="image/jpeg")


@app.post("/generate-video")
def generate_video(req: GenerateVideoRequest, authorization: Optional[str] = Header(default=None)):
    _check_auth(authorization)
    w = max(512, min(768, (req.width // 64) * 64))
    h = max(512, min(1024, (req.height // 64) * 64))
    steps = max(1, min(8, req.steps))
    num_frames = max(8, min(25, req.num_frames))

    with _gpu_lock:
        pipe = _get_pipe()
        generator = None
        if req.seed is not None:
            dev = "cuda" if torch.cuda.is_available() else "cpu"
            generator = torch.Generator(device=dev).manual_seed(req.seed)

        guidance = 0.0 if "turbo" in MODEL_ID.lower() else 1.0
        keyframe = pipe(
            prompt=req.prompt,
            width=w,
            height=h,
            num_inference_steps=steps,
            guidance_scale=guidance,
            generator=generator,
        ).images[0]
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        svd = _get_svd_pipe()
        frames = svd(
            keyframe,
            width=w,
            height=h,
            num_frames=num_frames,
            decode_chunk_size=4,
            motion_bucket_id=req.motion_bucket_id,
            generator=generator,
        ).frames[0]

        with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
            export_to_video(frames, tmp.name, fps=req.fps)
            tmp.seek(0)
            video_bytes = tmp.read()

        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    return Response(content=video_bytes, media_type="video/mp4")
