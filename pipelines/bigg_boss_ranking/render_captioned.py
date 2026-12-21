"""
Renders a full-context (9.5s/clip) Bigg Boss Ranking Short with:
1. Exact @tatroxranking18 top multi-color header + progressive left-edge 1..5 list
2. Timed Roman-script Hinglish dialogue captions (bold pill, bottom-center)
3. Top-right emotion badge (e.g., ROAST, DRAMA, CUTE, RIZZ, LEGENDARY)
4. Very short energetic Mixkit real human laugh + SFX hit at each punchline end.
"""
import subprocess
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageDraw

from . import emotional_tts, sfx as ranking_sfx
from .render_basic import HEADER_H, VIEW_H, W, H, _load_font, _make_ranking_overlay, _probe_duration

EMOTION_COLORS: Dict[str, Tuple[int, int, int, int]] = {
    "ROAST":     (239, 68, 68, 240),    # red
    "DRAMA":     (245, 158, 11, 240),   # amber
    "CUTE":      (236, 72, 153, 240),   # pink
    "RIZZ":      (59, 130, 246, 240),   # blue
    "LEGENDARY": (168, 85, 247, 240),   # purple
}


def _draw_emotion_badge(draw: ImageDraw.ImageDraw, emotion: str) -> None:
    label = emotion.strip().upper()
    font = _load_font(44, bold=True)
    tw = draw.textlength(label, font=font)
    pad_x = 30
    bw = tw + pad_x * 2
    bh = 74
    x0 = W - bw - 32
    y0 = HEADER_H + 40
    bg = EMOTION_COLORS.get(label, (239, 68, 68, 240))
    draw.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=22, fill=bg, outline=(255, 255, 255, 240), width=4)
    draw.text((x0 + pad_x, y0 + 11), label, font=font, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))


def _make_caption_png(out_path: Path, text: str) -> Path:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if not text.strip():
        img.save(out_path, format="PNG")
        return out_path
    draw = ImageDraw.Draw(img)
    font = _load_font(62, bold=True)
    txt = text.strip()
    tw = draw.textlength(txt, font=font)
    # Shrink slightly if line is wide
    if tw > W - 120:
        font = _load_font(50, bold=True)
        tw = draw.textlength(txt, font=font)
    pad_x, pad_y = 36, 18
    bw = min(W - 60, tw + pad_x * 2)
    bh = 86 + pad_y
    x0 = (W - bw) / 2
    y0 = 1525
    draw.rounded_rectangle(
        [x0, y0, x0 + bw, y0 + bh],
        radius=22,
        fill=(0, 0, 0, 195),
        outline=(255, 224, 70, 255),
        width=4,
    )
    draw.text(
        ((W - tw) / 2, y0 + 14),
        txt,
        font=font,
        fill=(255, 242, 102, 255),
        stroke_width=4,
        stroke_fill=(0, 0, 0, 255),
    )
    img.save(out_path, format="PNG")
    return out_path


def render_captioned_ranking(
    items: List[dict],
    output_path: Path,
    work_dir: Path,
    header_line1=None,
    header_line2=None,
) -> Path:
    """Renders full-context clips with timed dialogue captions, top-right
    emotion badges, and energetic real Mixkit laughing SFX hits."""
    work_dir.mkdir(parents=True, exist_ok=True)
    sfx_pack = ranking_sfx.ensure_sfx_pack()
    laugh_pack = ranking_sfx.get_laugh_pack()
    total_ranks = max(int(it["rank"]) for it in items)

    if header_line1 is None:
        header_line1 = [
            ("Ranking ", (255, 255, 255, 255)),
            ("The ", (235, 50, 50, 255)),
            ("Bigg Boss ", (255, 255, 255, 255)),
            ("20", (255, 224, 70, 255)),
        ]
    if header_line2 is None:
        header_line2 = [
            ("Funniest ", (60, 220, 90, 255)),
            ("Moments", (56, 189, 248, 255)),
        ]

    revealed: Dict[int, str] = {}
    segment_paths: List[Path] = []

    for idx, it in enumerate(items):
        rank = int(it["rank"])
        revealed[rank] = it["label"]
        emotion = it.get("emotion", "ROAST")
        clip_path = Path(it["path"])
        clip_dur = _probe_duration(clip_path)
        captions = it.get("captions", [])

        # Base ranking overlay + top-right emotion badge
        ov_png = work_dir / f"ov_{idx:02d}.png"
        _make_ranking_overlay(
            ov_png,
            revealed_labels=dict(revealed),
            active_rank=rank,
            line1_segments=header_line1,
            line2_segments=header_line2,
            total_ranks=total_ranks,
        )
        ov_img = Image.open(ov_png).convert("RGBA")
        _draw_emotion_badge(ImageDraw.Draw(ov_img), emotion)
        ov_img.save(ov_png, format="PNG")

        # Build FFmpeg inputs:
        # 0 = clip video, 1 = base ranking+emotion PNG, 2 = pop SFX, 3..N = caption PNGs
        inputs = [
            "-i", str(clip_path),
            "-loop", "1", "-i", str(ov_png),
            "-i", str(sfx_pack["pop"]),
        ]
        fc_parts = [
            f"[0:v]scale={W}:{VIEW_H}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={W}:{VIEW_H},fps=30,setsar=1[fg]",
            f"color=c=black:s={W}x{H}:r=30[bg]",
            f"[bg][fg]overlay=0:{HEADER_H}:shortest=1[comp0]",
            "[comp0][1:v]overlay=0:0:shortest=1[comp1]",
        ]
        last_v = "comp1"
        in_idx = 3
        for ci, cap in enumerate(captions):
            cap_png = _make_caption_png(work_dir / f"cap_{idx:02d}_{ci:02d}.png", cap["text"])
            inputs.extend(["-loop", "1", "-i", str(cap_png)])
            st = float(cap["start"])
            en = float(cap["end"])
            next_v = f"capv{ci}"
            fc_parts.append(
                f"[{last_v}][{in_idx}:v]overlay=0:0:shortest=1:enable='between(t,{st:.2f},{en:.2f})'[{next_v}]"
            )
            last_v = next_v
            in_idx += 1

        # Audio: normalized original dialogue + crisp rank-reveal pop SFX
        fc_parts.append("[0:a]highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=7[maina]")
        fc_parts.append("[2:a]volume=0.45,adelay=40|40[popa]")
        fc_parts.append("[maina][popa]amix=inputs=2:duration=first:normalize=0[aout]")

        seg_a = work_dir / f"seg_{idx:02d}_a.mp4"
        cmd_a = [
            "ffmpeg", "-y",
            *inputs,
            "-filter_complex", ";".join(fc_parts),
            "-map", f"[{last_v}]", "-map", "[aout]",
            "-t", f"{clip_dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            str(seg_a),
        ]
        res_a = subprocess.run(cmd_a, capture_output=True, text=True)
        if res_a.returncode != 0:
            raise RuntimeError(f"FFmpeg clip+captions {idx} failed:\n{res_a.stderr[-1500:]}")
        segment_paths.append(seg_a)

        # Short energetic reaction beat at end of each clip:
        # Combines flockspeech Goldfinch [laugh]/[sigh]/[breath] expressive VO
        # (when enabled & available) + Mixkit real human laugh + SFX hit.
        laugh_key = it.get("laugh_sfx", "crowd")
        hit_key = it.get("hit_sfx", "boom")
        laugh_wav = laugh_pack.get(laugh_key, laugh_pack["crowd"])
        hit_wav = sfx_pack.get(hit_key, sfx_pack["boom"])

        flock_line = it.get("emotional_line")
        flock_wav = None
        if flock_line and emotional_tts.probe_flockspeech_available():
            try:
                flock_wav = emotional_tts.synth_emotional_line(
                    text=flock_line,
                    out_wav=work_dir / f"flock_{idx:02d}.wav",
                    emotion=emotion,
                    max_sec=2.1,
                )
            except Exception:
                flock_wav = None

        if flock_wav and flock_wav.exists():
            react_dur = round(max(1.15, min(2.15, _probe_duration(flock_wav) + 0.12)), 2)
        else:
            react_dur = 0.95
        react_frames = int(round(react_dur * 30))

        last_frame = work_dir / f"last_{idx:02d}.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-sseof", "-0.08", "-i", str(clip_path), "-frames:v", "1", str(last_frame)],
            check=True, capture_output=True,
        )
        react_cap_png = _make_caption_png(
            work_dir / f"react_{idx:02d}.png",
            it.get("reaction_badge", "HAHAHA!"),
        )
        seg_b = work_dir / f"seg_{idx:02d}_b.mp4"
        vf_b = (
            f"[0:v]scale={W}:{VIEW_H}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={W}:{VIEW_H},"
            f"zoompan=z='min(1.16,1+0.0042*on)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={react_frames}:s={W}x{VIEW_H}:fps=30,"
            f"eq=contrast=1.08:saturation=1.22,setsar=1[fg];"
            f"color=c=black:s={W}x{H}:r=30:d={react_dur:.2f}[bg];"
            f"[bg][fg]overlay=0:{HEADER_H}:shortest=1[c0];"
            f"[c0][1:v]overlay=0:0:shortest=1[c1];"
            f"[c1][2:v]overlay=0:0:shortest=1[vout]"
        )
        if flock_wav and flock_wav.exists():
            af_b = (
                "[3:a]volume=0.38[sfx];"
                "[4:a]volume=0.42[laugh];"
                "[5:a]volume=1.18,adelay=40|40[flock];"
                f"[sfx][laugh][flock]amix=inputs=3:duration=longest:normalize=0,"
                f"apad=whole_dur={react_dur:.2f},atrim=0:{react_dur:.2f},"
                f"afade=t=out:st={max(0.2, react_dur - 0.18):.2f}:d=0.18,"
                "loudnorm=I=-14:TP=-1.5:LRA=7[aout]"
            )
            extra_inputs = ["-i", str(flock_wav)]
        else:
            af_b = (
                "[3:a]volume=0.45[sfx];"
                "[4:a]volume=1.18[laugh];"
                f"[sfx][laugh]amix=inputs=2:duration=longest:normalize=0,"
                f"apad=whole_dur={react_dur:.2f},atrim=0:{react_dur:.2f},"
                f"afade=t=out:st={react_dur - 0.16:.2f}:d=0.16,"
                "loudnorm=I=-14:TP=-1.5:LRA=7[aout]"
            )
            extra_inputs = []
        cmd_b = [
            "ffmpeg", "-y",
            "-i", str(last_frame),
            "-loop", "1", "-i", str(ov_png),
            "-loop", "1", "-i", str(react_cap_png),
            "-i", str(hit_wav),
            "-i", str(laugh_wav),
            *extra_inputs,
            "-filter_complex", f"{vf_b};{af_b}",
            "-map", "[vout]", "-map", "[aout]",
            "-t", f"{react_dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            str(seg_b),
        ]
        res_b = subprocess.run(cmd_b, capture_output=True, text=True)
        if res_b.returncode != 0:
            raise RuntimeError(f"FFmpeg laugh reaction {idx} failed:\n{res_b.stderr[-1500:]}")
        segment_paths.append(seg_b)

    concat_txt = work_dir / "concat.txt"
    concat_txt.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in segment_paths),
        encoding="utf-8",
    )
    res = subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(output_path)],
        capture_output=True, text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg concat failed:\n{res.stderr[-1500:]}")
    return output_path
