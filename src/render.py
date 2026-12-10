"""
Assembles the final vertical video: converts generated manga scene images
into panned 9:16 clips covering the voiceover length, burns in the ASS
captions, and mixes mastered voiceover + subtle ambient bed + transition SFX.
"""
import json
import subprocess
from pathlib import Path
from typing import List, Optional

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
        x = f"(iw-{w})*0.15+(iw-{w})*0.7*(t/{dur:.3f})"
        y = f"(ih-{h})/2"
    elif mode == 1:
        x = f"(iw-{w})*0.85-(iw-{w})*0.7*(t/{dur:.3f})"
        y = f"(ih-{h})/2"
    elif mode == 2:
        x = f"(iw-{w})/2"
        y = f"(ih-{h})*0.05+(ih-{h})*0.9*(t/{dur:.3f})"
    else:
        x = f"(iw-{w})/2"
        y = f"(ih-{h})*0.95-(ih-{h})*0.9*(t/{dur:.3f})"

    return f"crop={w}:{h}:x='{x}':y='{y}'"


def _image_to_panned_clip(
    src_image: Path,
    dst_clip: Path,
    duration: float,
    index: int,
    enable_pan: bool = True,
) -> None:
    """Converts a still image into a 9:16 H.264 clip (panned or centered crop)."""
    scale_target = max(config.VIDEO_WIDTH, config.VIDEO_HEIGHT) + 240  # 2160 for 1080x1920
    if enable_pan:
        crop_expr = _pan_expression(index, duration)
    else:
        crop_expr = f"crop={config.VIDEO_WIDTH}:{config.VIDEO_HEIGHT}"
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


def compute_beat_synced_durations(
    beat_meta: Optional[List[dict]],
    num_scenes: int,
    total_duration: float,
) -> List[float]:
    """Maps spoken story beat durations & emotions to scene panel durations.
    When counts match, scenes cut on exact beat boundaries; otherwise weights
    panels by their corresponding beat's duration and emotional pacing."""
    if num_scenes <= 0:
        return []
    target_total = total_duration + 0.5

    if not beat_meta:
        even = target_total / num_scenes
        return [even] * num_scenes

    if len(beat_meta) == num_scenes:
        durs = [max(1.2, float(b.get("duration", 3.0))) for b in beat_meta]
        scale = total_duration / (sum(durs) or 1.0)
        durs = [d * scale for d in durs]
        durs[-1] += 0.5
        return durs

    emotion_weight = {
        "shock": 0.82,
        "intense": 0.88,
        "tense": 0.95,
        "calm": 1.08,
        "whisper": 1.12,
    }
    raw_weights: List[float] = []
    for i in range(num_scenes):
        b_idx = min(len(beat_meta) - 1, int(i * len(beat_meta) / num_scenes))
        b = beat_meta[b_idx]
        base = max(1.2, float(b.get("duration", 3.0)))
        w = emotion_weight.get(b.get("emotion", "calm"), 1.0)
        raw_weights.append(base * w)

    total_w = sum(raw_weights) or 1.0
    return [max(1.2, target_total * (w / total_w)) for w in raw_weights]


def _build_scene_track(
    images: List[Path],
    scene_durations: List[float],
    work_dir: Path,
    enable_pan: bool = True,
) -> tuple[Path, List[float]]:
    clips: List[Path] = []
    cut_timestamps: List[float] = []
    elapsed = 0.0

    for i, (img, dur) in enumerate(zip(images, scene_durations)):
        clip_path = work_dir / f"scene_clip_{i:02d}.mp4"
        _image_to_panned_clip(img, clip_path, dur, i, enable_pan=enable_pan)
        clips.append(clip_path)
        elapsed += dur
        if i < len(images) - 1:
            cut_timestamps.append(elapsed)

    list_path = work_dir / "concat_list.txt"
    with open(list_path, "w", encoding="utf-8") as f:
        for c in clips:
            f.write(f"file '{c.resolve().as_posix()}'\n")

    track_path = work_dir / "background_track.mp4"
    _run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_path),
        "-c", "copy", str(track_path),
    ])
    return track_path, cut_timestamps


def _build_sound_design_audio(
    voice_path: Path,
    out_audio_path: Path,
    duration: float,
    cut_timestamps: List[float],
    enable_mastering: bool,
    enable_sfx: bool,
) -> Path:
    """Applies broadcast voice mastering and optionally mixes a subtle dark
    ambient bed + scene-transition whoosh SFX using pure FFmpeg synthesis."""
    if not enable_mastering and not enable_sfx:
        return voice_path

    voice_chain = (
        "[0:a]highpass=f=85,"
        "acompressor=threshold=-18dB:ratio=3:attack=10:release=120,"
        "loudnorm=I=-14:TP=-1.5:LRA=7[voice]"
        if enable_mastering
        else "[0:a]anull[voice]"
    )

    if not enable_sfx:
        _run([
            "ffmpeg", "-y", "-i", str(voice_path),
            "-filter_complex", voice_chain,
            "-map", "[voice]",
            "-c:a", "aac", "-b:a", "192k",
            str(out_audio_path),
        ])
        return out_audio_path

    dur_str = f"{duration + 0.6:.2f}"
    # Subtle dark atmospheric drone (low-passed brown noise + soft 55Hz sub-pad)
    # plus short filtered-noise transition whooshes at each scene cut.
    filters = [
        voice_chain,
        f"anoisesrc=color=brown:duration={dur_str}:amplitude=0.06,lowpass=f=240,volume=0.35[drone_n]",
        f"sine=frequency=55:duration={dur_str},volume=0.035[drone_s]",
        "[drone_n][drone_s]amix=inputs=2:normalize=0,afade=t=in:d=0.6,afade=t=out:st="
        f"{max(0.1, duration - 0.5):.2f}:d=0.6[bed]",
    ]

    mix_labels = ["[voice]", "[bed]"]
    for k, cut_sec in enumerate(cut_timestamps, start=1):
        cut_ms = max(0, int((cut_sec - 0.12) * 1000))
        lbl = f"sfx{k}"
        filters.append(
            f"anoisesrc=color=pink:duration=0.32:amplitude=0.18,"
            f"bandpass=f=750:width_type=h:w=550,"
            f"afade=t=in:d=0.10,afade=t=out:st=0.12:d=0.20,"
            f"adelay={cut_ms}|{cut_ms}[{lbl}]"
        )
        mix_labels.append(f"[{lbl}]")

    filters.append(
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0[mix]"
    )

    _run([
        "ffmpeg", "-y", "-i", str(voice_path),
        "-filter_complex", ";".join(filters),
        "-map", "[mix]",
        "-c:a", "aac", "-b:a", "192k",
        str(out_audio_path),
    ])
    return out_audio_path


def render_video(
    audio_path: Path,
    ass_path: Path,
    scene_images: List[Path],
    output_path: Path,
    work_dir: Path,
    enable_pan: bool = True,
    enable_mastering: Optional[bool] = None,
    enable_sfx: Optional[bool] = None,
    beat_meta: Optional[List[dict]] = None,
) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    audio_duration = _ffprobe_duration(audio_path)
    scene_durations = compute_beat_synced_durations(
        beat_meta, len(scene_images), audio_duration
    )
    background, cut_timestamps = _build_scene_track(
        scene_images, scene_durations, work_dir, enable_pan=enable_pan
    )

    master_on = config.ENABLE_VOICE_MASTERING if enable_mastering is None else enable_mastering
    sfx_on = config.ENABLE_SFX_AMBIENCE if enable_sfx is None else enable_sfx
    mixed_audio = _build_sound_design_audio(
        audio_path,
        work_dir / "mixed_audio.m4a",
        audio_duration,
        cut_timestamps,
        enable_mastering=master_on,
        enable_sfx=sfx_on,
    )

    try:
        rel_ass = ass_path.resolve().relative_to(Path.cwd().resolve()).as_posix()
        ass_filter = f"ass='{rel_ass}'"
    except ValueError:
        escaped = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
        ass_filter = f"ass='{escaped}'"

    _run([
        "ffmpeg", "-y",
        "-i", str(background),
        "-i", str(mixed_audio),
        "-vf", ass_filter,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        str(output_path),
    ])
    return output_path


if __name__ == "__main__":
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

    out = render_video(
        fake_audio,
        ass_path,
        [img_a, img_b],
        tmp / "final.mp4",
        tmp / "work",
        beat_meta=[{"duration": 4.0, "emotion": "whisper"}, {"duration": 2.0, "emotion": "shock"}],
    )
    print("Rendered:", out, "-", _ffprobe_duration(out), "seconds")
