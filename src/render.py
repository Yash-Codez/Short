"""
Assembles the final vertical video: turns generated manga/3D scene images
into animated 9:16 clips (smooth Ken Burns zoom+pan + handheld shake on
intense beats), joins them with xfade/flash transitions, overlays animated
word-by-word ASS captions, and mixes mastered voice + ambient bed +
transition whooshes + sub-bass impact hits.
"""
import json
import math
import random
import subprocess
from pathlib import Path
from typing import List, Optional

from PIL import Image, ImageDraw

from . import config, music

XFADE_DUR = 0.35
XFADE_TYPES = ["smoothleft", "wipeleft", "slideup", "fade", "smoothright"]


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


def compute_beat_synced_durations(
    beat_meta: Optional[List[dict]],
    num_scenes: int,
    total_duration: float,
) -> List[float]:
    """Maps spoken story beat durations & emotions to scene panel durations."""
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

    # Subdivide each beat's exact duration across its assigned scenes so every
    # narration beat boundary lands cleanly on a visual cut.
    buckets: List[List[int]] = [[] for _ in range(len(beat_meta))]
    for i in range(num_scenes):
        b_idx = min(len(beat_meta) - 1, int(i * len(beat_meta) / num_scenes))
        buckets[b_idx].append(i)

    durs = [0.0] * num_scenes
    for b_idx, scene_idxs in enumerate(buckets):
        b_dur = max(1.0, float(beat_meta[b_idx].get("duration", 3.0)))
        if not scene_idxs:
            continue
        per = b_dur / len(scene_idxs)
        for s_idx in scene_idxs:
            durs[s_idx] = per

    scale = total_duration / (sum(durs) or 1.0)
    durs = [d * scale for d in durs]
    durs[-1] += 0.5
    return durs


def _scene_emotions(beat_meta: Optional[List[dict]], num_scenes: int) -> List[str]:
    if not beat_meta:
        return ["calm"] * num_scenes
    out: List[str] = []
    for i in range(num_scenes):
        b_idx = min(len(beat_meta) - 1, int(i * len(beat_meta) / num_scenes))
        out.append(beat_meta[b_idx].get("emotion", "calm"))
    return out


def _image_to_animated_clip(
    src_image: Path,
    dst_clip: Path,
    duration: float,
    index: int,
    emotion: str = "calm",
    enable_pan: bool = True,
    width: Optional[int] = None,
    height: Optional[int] = None,
    micro_cut: int = 0,
) -> None:
    """Converts a still image (zoompan) or AI video clip (.mp4) into an H.264 clip."""
    w = width or config.VIDEO_WIDTH
    h = height or config.VIDEO_HEIGHT
    fps = config.VIDEO_FPS
    frames = max(15, int(round(duration * fps)))

    if src_image.suffix.lower() in {".mp4", ".mov", ".webm"}:
        # Interpolate 7fps SVD clips up to smooth 30fps before upscaling
        vf = (
            f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h},setsar=1"
        )
        _run([
            "ffmpeg", "-y", "-stream_loop", "-1", "-t", f"{duration:.3f}", "-i", str(src_image),
            "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", str(dst_clip),
        ])
        return

    if not enable_pan:
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h},fps={fps},setsar=1"
        )
        _run([
            "ffmpeg", "-y", "-loop", "1", "-t", f"{duration:.3f}", "-i", str(src_image),
            "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", str(dst_clip),
        ])
        return

    # Alternate zoom-in and zoom-out with directional pan + micro-cut framing
    mode = (index + micro_cut) % 4
    zoom_step = 0.18 / frames
    if micro_cut == 1:
        # Tight dramatic punch-in on character/focal point
        z_expr = f"if(eq(on,1),1.22,min(zoom+{zoom_step * 1.15:.6f},1.38))"
    elif mode in (0, 2):
        z_expr = f"min(zoom+{zoom_step:.6f},1.20)"
    else:
        z_expr = f"if(eq(on,1),1.20,max(1.00,zoom-{zoom_step:.6f}))"

    shake = "+4*sin(on*0.9)" if emotion in ("intense", "shock") else ""
    y_bias = "-ih*0.06" if micro_cut == 1 else ""
    if mode == 0:
        x_expr = f"iw/2-(iw/zoom/2)+on*0.35{shake}"
        y_expr = f"ih/2-(ih/zoom/2){y_bias}{shake}"
    elif mode == 1:
        x_expr = f"iw/2-(iw/zoom/2)-on*0.35{shake}"
        y_expr = f"ih/2-(ih/zoom/2){y_bias}{shake}"
    elif mode == 2:
        x_expr = f"iw/2-(iw/zoom/2){shake}"
        y_expr = f"ih/2-(ih/zoom/2)+on*0.40{y_bias}{shake}"
    else:
        x_expr = f"iw/2-(iw/zoom/2){shake}"
        y_expr = f"ih/2-(ih/zoom/2)-on*0.40{y_bias}{shake}"

    scale_w = int(w * 1.33)
    scale_h = int(h * 1.33)
    impact_fx = (
        ",eq=contrast=2.2:saturation=0:enable='lt(t,0.07)'"
        if (emotion == "shock" or (emotion == "intense" and micro_cut == 1))
        else ""
    )
    vf = (
        f"scale={scale_w}:{scale_h}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={scale_w}:{scale_h},"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s={w}x{h}:fps={fps},"
        f"setsar=1{impact_fx}"
    )
    _run([
        "ffmpeg", "-y", "-i", str(src_image),
        "-vf", vf,
        "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        str(dst_clip),
    ])


def _build_scene_track(
    images: List[Path],
    scene_durations: List[float],
    scene_emotions: List[str],
    work_dir: Path,
    enable_pan: bool = True,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> tuple[Path, List[float]]:
    clips: List[Path] = []
    cut_durations: List[float] = []
    cut_emotions: List[str] = []
    cut_timestamps: List[float] = []

    # Expand scenes >= 2.2s into 2 kinetic micro-cuts (wide pan + tight focal punch-in)
    micro_specs: List[tuple[Path, float, str, int, int]] = []
    for i, (img, dur, emo) in enumerate(zip(images, scene_durations, scene_emotions)):
        is_video = img.suffix.lower() in {".mp4", ".mov", ".webm"}
        if enable_pan and not is_video and dur >= 2.2:
            d1 = round(dur * 0.55, 3)
            d2 = round(dur - d1, 3)
            micro_specs.append((img, d1, emo, i, 0))
            micro_specs.append((img, d2, emo, i, 1))
        else:
            micro_specs.append((img, dur, emo, i, 0))

    elapsed = 0.0
    for k, (img, dur, emo, src_idx, m_cut) in enumerate(micro_specs):
        clip_dur = dur + (XFADE_DUR if k < len(micro_specs) - 1 else 0.0)
        clip_path = work_dir / f"scene_clip_{k:02d}.mp4"
        _image_to_animated_clip(
            img, clip_path, clip_dur, src_idx, emotion=emo, enable_pan=enable_pan,
            width=width, height=height, micro_cut=m_cut,
        )
        clips.append(clip_path)
        cut_durations.append(dur)
        cut_emotions.append(emo)
        elapsed += dur
        if k < len(micro_specs) - 1:
            cut_timestamps.append(elapsed)

    track_path = work_dir / "background_track.mp4"
    if len(clips) == 1:
        clips[0].replace(track_path)
        return track_path, cut_timestamps

    # Chain xfade transitions between animated clips
    cmd = ["ffmpeg", "-y"]
    for c in clips:
        cmd.extend(["-i", str(c)])

    filters = []
    prev_label = "[0:v]"
    offset = 0.0
    for i in range(1, len(clips)):
        offset += cut_durations[i - 1]
        out_label = "[vout]" if i == len(clips) - 1 else f"[vx{i}]"
        emo = cut_emotions[i]
        trans = "fadewhite" if emo == "shock" else XFADE_TYPES[(i - 1) % len(XFADE_TYPES)]
        filters.append(
            f"{prev_label}[{i}:v]xfade=transition={trans}:duration={XFADE_DUR:.2f}:offset={offset:.3f}{out_label}"
        )
        prev_label = out_label

    cmd.extend([
        "-filter_complex", ";".join(filters),
        "-map", "[vout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        str(track_path),
    ])
    _run(cmd)
    return track_path, cut_timestamps


def _build_sound_design_audio(
    voice_path: Path,
    out_audio_path: Path,
    duration: float,
    cut_timestamps: List[float],
    beat_meta: Optional[List[dict]],
    enable_mastering: bool,
    enable_sfx: bool,
    music_track: Optional[str] = None,
) -> Path:
    """Applies broadcast voice mastering and mixes storyline-synced weekly music
    (with automatic voice sidechain ducking), dark ambient bed, beat-synced
    transition whooshes, and sub-bass impact hits."""
    bgm = music.get_storyline_music(beat_meta, selected_slug=music_track) if config.ENABLE_STORYLINE_MUSIC else None
    if bgm:
        print(f"[music] Synced '{bgm['title']}' ({bgm['mood']}, {bgm['week']})")

    if not enable_mastering and not enable_sfx and not bgm:
        return voice_path

    voice_chain = (
        "[0:a]highpass=f=85,"
        "acompressor=threshold=-18dB:ratio=3:attack=10:release=120,"
        "loudnorm=I=-14:TP=-1.5:LRA=7[voice]"
        if enable_mastering
        else "[0:a]anull[voice]"
    )

    if not enable_sfx and not bgm:
        _run([
            "ffmpeg", "-y", "-i", str(voice_path),
            "-filter_complex", voice_chain,
            "-map", "[voice]",
            "-c:a", "aac", "-b:a", "192k",
            str(out_audio_path),
        ])
        return out_audio_path

    dur_str = f"{duration + 0.6:.2f}"
    fade_out_st = max(0.1, duration - 0.6)
    filters = [voice_chain]
    mix_labels = []

    if bgm:
        # Find climax beat for a pre-drop tension dip + heavy bass drop swell
        drop_t = 0.0
        if beat_meta:
            for b in beat_meta:
                bs = float(b.get("start", 0.0))
                if bs >= 3.0 and b.get("emotion") in ("shock", "intense"):
                    drop_t = bs
                    break

        vol_expr = "0.34"
        if drop_t >= 3.0 and drop_t + 0.5 < duration:
            dip_s = max(0.5, drop_t - 0.30)
            boost_e = min(duration, drop_t + 4.0)
            vol_expr = (
                f"'if(between(t,{dip_s:.2f},{drop_t:.2f}),0.07,"
                f"if(between(t,{drop_t:.2f},{boost_e:.2f}),0.50,0.34))':eval=frame"
            )

        filters.append("[voice]asplit=2[v_mix][v_sc]")
        filters.append(
            f"[1:a]atrim=duration={dur_str},asetpts=PTS-STARTPTS,"
            f"equalizer=f=75:t=q:w=1.2:g=4.5,"
            f"volume={vol_expr},afade=t=in:d=0.35,afade=t=out:st={fade_out_st:.2f}:d=0.7[bgm_raw]"
        )
        filters.append(
            "[bgm_raw][v_sc]sidechaincompress=threshold=0.03:ratio=3.5:attack=35:release=220[bgm_ducked]"
        )
        mix_labels.extend(["[v_mix]", "[bgm_ducked]"])
    else:
        mix_labels.append("[voice]")

    if enable_sfx:
        bed_vol = "0.14" if bgm else "0.35"
        filters.extend([
            f"anoisesrc=color=brown:duration={dur_str}:amplitude=0.06,lowpass=f=240,volume={bed_vol}[drone_n]",
            f"sine=frequency=55:duration={dur_str},volume=0.03[drone_s]",
            f"[drone_n][drone_s]amix=inputs=2:normalize=0,afade=t=in:d=0.6,afade=t=out:st={max(0.1, duration - 0.5):.2f}:d=0.6[bed]",
        ])
        mix_labels.append("[bed]")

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

        # Add sub-bass impact hits on shock or Sheru boss drop beats
        if beat_meta:
            hit_idx = 0
            for b in beat_meta:
                b_start = float(b.get("start", 0.0))
                if b_start > 0.25 and (b.get("emotion") == "shock" or b.get("speaker") == "sheru"):
                    hit_idx += 1
                    hit_ms = int(b_start * 1000)
                    hlbl = f"hit{hit_idx}"
                    filters.append(
                        f"sine=frequency=58:duration=0.45,"
                        f"afade=t=out:st=0.05:d=0.40,volume=0.35,"
                        f"adelay={hit_ms}|{hit_ms}[{hlbl}]"
                    )
                    mix_labels.append(f"[{hlbl}]")

    filters.append(
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0[mix]"
    )

    cmd = ["ffmpeg", "-y", "-i", str(voice_path)]
    if bgm:
        start_sec = float(bgm.get("start_sec", 0.0) or 0.0)
        if start_sec > 0.0:
            cmd.extend(["-ss", f"{start_sec:.2f}"])
        cmd.extend(["-stream_loop", "-1", "-i", str(bgm["path"])])
    cmd.extend([
        "-filter_complex", ";".join(filters),
        "-map", "[mix]",
        "-c:a", "aac", "-b:a", "192k",
        str(out_audio_path),
    ])
    _run(cmd)
    return out_audio_path


def _make_particle_overlay(out_path: Path, width: Optional[int] = None, height: Optional[int] = None) -> Path:
    """Generates a seamless tileable RGBA PNG of atmospheric rain streaks and embers."""
    w = width or config.VIDEO_WIDTH
    h = height or config.VIDEO_HEIGHT
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    rng = random.Random(42)

    # Diagonal atmospheric streaks
    for _ in range(85):
        x = rng.randint(0, w - 1)
        y = rng.randint(0, h - 1)
        length = rng.randint(24, 65)
        alpha = rng.randint(25, 65)
        draw.line([(x, y), (x + 6, y + length)], fill=(210, 225, 255, alpha), width=2)

    # Soft glowing embers / dust motes
    for _ in range(45):
        x = rng.randint(0, w - 1)
        y = rng.randint(0, h - 1)
        r = rng.randint(2, 5)
        alpha = rng.randint(45, 110)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=(255, 210, 130, alpha))

    img.save(out_path, "PNG")
    return out_path


def _make_speedlines_overlay(out_path: Path, width: Optional[int] = None, height: Optional[int] = None) -> Path:
    """Generates radial manga action speed-lines around the outer perimeter."""
    w = width or config.VIDEO_WIDTH
    h = height or config.VIDEO_HEIGHT
    cx, cy = w // 2, h // 2
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    rng = random.Random(99)

    for i in range(110):
        angle = (2 * math.pi * i) / 110 + rng.uniform(-0.015, 0.015)
        inner_r = rng.randint(int(w * 0.44), int(w * 0.58))
        outer_r = int(h * 0.85)
        x1 = cx + int(math.cos(angle) * inner_r)
        y1 = cy + int(math.sin(angle) * inner_r)
        x2 = cx + int(math.cos(angle) * outer_r)
        y2 = cy + int(math.sin(angle) * outer_r)
        alpha = rng.randint(55, 125)
        width = rng.randint(2, 5)
        draw.line([(x1, y1), (x2, y2)], fill=(255, 255, 255, alpha), width=width)

    img.save(out_path, "PNG")
    return out_path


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
    width: Optional[int] = None,
    height: Optional[int] = None,
    music_track: Optional[str] = None,
) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    audio_duration = _ffprobe_duration(audio_path)
    scene_durations = compute_beat_synced_durations(
        beat_meta, len(scene_images), audio_duration
    )
    scene_emotions = _scene_emotions(beat_meta, len(scene_images))
    background, cut_timestamps = _build_scene_track(
        scene_images, scene_durations, scene_emotions, work_dir,
        enable_pan=enable_pan, width=width, height=height,
    )

    master_on = config.ENABLE_VOICE_MASTERING if enable_mastering is None else enable_mastering
    sfx_on = config.ENABLE_SFX_AMBIENCE if enable_sfx is None else enable_sfx
    mixed_audio = _build_sound_design_audio(
        audio_path,
        work_dir / "mixed_audio.m4a",
        audio_duration,
        cut_timestamps,
        beat_meta,
        enable_mastering=master_on,
        enable_sfx=sfx_on,
        music_track=music_track,
    )

    try:
        rel_ass = ass_path.resolve().relative_to(Path.cwd().resolve()).as_posix()
        ass_filter = f"ass='{rel_ass}'"
    except ValueError:
        escaped = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
        ass_filter = f"ass='{escaped}'"

    particle_png = _make_particle_overlay(work_dir / "particles.png", width=width, height=height)
    speedlines_png = _make_speedlines_overlay(work_dir / "speedlines.png", width=width, height=height)

    intense_windows = []
    flash_windows = []
    if beat_meta:
        for b in beat_meta:
            s = float(b.get("start", 0.0))
            d = float(b.get("duration", 0.0))
            emo = b.get("emotion", "")
            if emo in ("intense", "shock") and d > 0.1:
                intense_windows.append(f"between(t,{s:.2f},{s + d:.2f})")
            if emo == "shock" and s > 0.1:
                flash_windows.append(f"between(t,{s:.2f},{s + 0.08:.2f})")

    flash_filter = (
        f",eq=brightness=0.32:enable='{'+'.join(flash_windows)}'"
        if flash_windows
        else ""
    )

    filter_parts = [
        f"[0:v]vignette=PI/5{flash_filter}[vbase]",
        "[1:v]format=rgba,scroll=v=0.45:h=0.08[part]",
        "[vbase][part]overlay=shortest=1:format=auto[vpart]",
    ]
    last_v = "[vpart]"
    if intense_windows:
        enable_expr = "+".join(intense_windows)
        filter_parts.append(f"{last_v}[2:v]overlay=shortest=1:enable='{enable_expr}'[vspd]")
        last_v = "[vspd]"

    filter_parts.append(f"{last_v}{ass_filter}[vfinal]")

    _run([
        "ffmpeg", "-y",
        "-i", str(background),
        "-loop", "1", "-r", str(config.VIDEO_FPS), "-i", str(particle_png),
        "-loop", "1", "-r", str(config.VIDEO_FPS), "-i", str(speedlines_png),
        "-i", str(mixed_audio),
        "-filter_complex", ";".join(filter_parts),
        "-map", "[vfinal]", "-map", "3:a:0",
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
                  WordTiming("animated", 0.8, 0.5), WordTiming("pipeline", 1.4, 0.6)]
    ass_path = build_ass(demo_words, tmp / "captions.ass")

    out = render_video(
        fake_audio,
        ass_path,
        [img_a, img_b],
        tmp / "final.mp4",
        tmp / "work",
        beat_meta=[
            {"start": 0.0, "duration": 3.5, "emotion": "whisper", "speaker": "narrator"},
            {"start": 3.5, "duration": 2.5, "emotion": "shock", "speaker": "sheru"},
        ],
    )
    print("Rendered:", out, "-", _ffprobe_duration(out), "seconds")
