"""
Assembles the final vertical video: converts generated manga scene images
into panned 9:16 clips covering the voiceover length, burns in the ASS
captions, and muxes the audio.
Outputs H.264 + AAC in an MP4 container, which is what YouTube's ingest
pipeline expects.
"""
import json
import subprocess
from pathlib import Path
from typing import List

from . import config


def _run(cmd: List[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed: {' '.join(cmd)}\n--- stderr ---\n{result.stderr[-3000:]}"
        )


def _ffprobe_duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(json.loads(result.stdout)["format"]["duration"])


def _pan_expression(index: int, duration: float) -> str:
    """Returns a smooth 9:16 pan crop expression for a 2160x2160+ upscaled image."""
    w = config.VIDEO_WIDTH
    h = config.VIDEO_HEIGHT
    dur = max(duration, 0.5)
    mode = index % 4

    if mode == 0:
        # Pan left to right
        x = f"(iw-{w})*0.15+(iw-{w})*0.7*(t/{dur:.3f})"
        y = f"(ih-{h})/2"
    elif mode == 1:
        # Pan right to left
        x = f"(iw-{w})*0.85-(iw-{w})*0.7*(t/{dur:.3f})"
        y = f"(ih-{h})/2"
    elif mode == 2:
        # Pan top to bottom
        x = f"(iw-{w})/2"
        y = f"(ih-{h})*0.05+(ih-{h})*0.9*(t/{dur:.3f})"
    else:
        # Pan bottom to top
        x = f"(iw-{w})/2"
        y = f"(ih-{h})*0.95-(ih-{h})*0.9*(t/{dur:.3f})"

    return f"crop={w}:{h}:x='{x}':y='{y}'"


def _image_to_panned_clip(src_image: Path, dst_clip: Path, duration: float, index: int) -> None:
    """Converts a still image into a 9:16 panned H.264 clip of the given duration."""
    scale_target = max(config.VIDEO_WIDTH, config.VIDEO_HEIGHT) + 240  # 2160 for 1080x1920
    crop_expr = _pan_expression(index, duration)
    vf = (
        f"scale={scale_target}:{scale_target}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"{crop_expr},"
        f"fps={config.VIDEO_FPS},setsar=1"
    )
    _run([
        "ffmpeg", "-y",
        "-loop", "1",
        "-t", f"{duration:.3f}",
        "-i", str(src_image),
        "-vf", vf,
        "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        str(dst_clip),
    ])


def _build_scene_track(images: List[Path], min_duration: float, work_dir: Path) -> Path:
    scene_duration = (min_duration + 0.5) / len(images)
    clips: List[Path] = []
    for i, img in enumerate(images):
        clip_path = work_dir / f"scene_clip_{i:02d}.mp4"
        _image_to_panned_clip(img, clip_path, scene_duration, i)
        clips.append(clip_path)

    list_path = work_dir / "concat_list.txt"
    with open(list_path, "w") as f:
        for c in clips:
            f.write(f"file '{c.resolve().as_posix()}'\n")

    track_path = work_dir / "background_track.mp4"
    _run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_path),
        "-c", "copy", str(track_path),
    ])
    return track_path


def render_video(audio_path: Path, ass_path: Path, scene_images: List[Path],
                 output_path: Path, work_dir: Path) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    audio_duration = _ffprobe_duration(audio_path)
    background = _build_scene_track(scene_images, audio_duration, work_dir)

    # Escape the subtitles path for ffmpeg's filter-argument parser (colons
    # and backslashes are special inside a filtergraph string).
    ass_filter_path = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")

    _run([
        "ffmpeg", "-y",
        "-i", str(background),
        "-i", str(audio_path),
        "-vf", f"ass={ass_filter_path}",
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        str(output_path),
    ])
    return output_path


if __name__ == "__main__":
    # Self-contained smoke test using synthetic images + tone audio —
    # no network required. Run: python -m src.render
    from .captions import build_ass
    from .voice import WordTiming

    tmp = Path("test_render")
    tmp.mkdir(exist_ok=True)

    fake_audio = tmp / "fake_audio.mp3"
    _run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
          "-c:a", "libmp3lame", str(fake_audio)])

    img_a = tmp / "scene_a.jpg"
    img_b = tmp / "scene_b.jpg"
    _run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=navy:s=1024x1024",
          "-frames:v", "1", str(img_a)])
    _run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=darkred:s=1024x1024",
          "-frames:v", "1", str(img_b)])

    demo_words = [WordTiming("Testing", 0.2, 0.4), WordTiming("the", 0.6, 0.15),
                  WordTiming("manga", 0.8, 0.5), WordTiming("pipeline", 1.4, 0.6)]
    ass_path = build_ass(demo_words, tmp / "captions.ass")

    out = render_video(fake_audio, ass_path, [img_a, img_b], tmp / "final.mp4", tmp / "work")
    print("Rendered:", out, "-", _ffprobe_duration(out), "seconds")
