"""
Renders a @tatroxranking18-style 1080x1920 30fps Ranking Short:
- Top black header band (y: 0..340) with multi-color bold title
- Main clip viewport (y: 340..1920, 1080x1580) filled cleanly below the header
- Left-edge progressive 1..5 ranking list revealing each label synced to the
  currently playing clip and keeping previously revealed labels on screen.
"""
import json
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from . import sfx as ranking_sfx

W, H = 1080, 1920
HEADER_H = 340
VIEW_H = H - HEADER_H  # 1580


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    candidates = [
        r"C:\Windows\Fonts\impact.ttf",
        r"C:\Windows\Fonts\georgiab.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    ] if bold else [
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def _draw_colored_line(
    draw: ImageDraw.ImageDraw,
    segments: List[Tuple[str, Tuple[int, int, int, int]]],
    font: ImageFont.FreeTypeFont,
    y: int,
) -> None:
    total_w = sum(draw.textlength(txt, font=font) for txt, _ in segments)
    x = (W - total_w) / 2
    for txt, col in segments:
        draw.text((x, y), txt, font=font, fill=col, stroke_width=3, stroke_fill=(0, 0, 0, 255))
        x += draw.textlength(txt, font=font)


def _make_ranking_overlay(
    out_path: Path,
    revealed_labels: dict,
    active_rank: int,
    line1_segments: List[Tuple[str, Tuple[int, int, int, int]]],
    line2_segments: List[Tuple[str, Tuple[int, int, int, int]]],
    total_ranks: int = 5,
) -> Path:
    """Creates a transparent 1080x1920 PNG containing the top black header band
    and the left-edge vertical 1..5 ranking list with revealed labels."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Top black header band
    draw.rectangle([0, 0, W, HEADER_H], fill=(0, 0, 0, 255))

    title_font = _load_font(86, bold=True)
    _draw_colored_line(draw, line1_segments, title_font, y=72)
    _draw_colored_line(draw, line2_segments, title_font, y=184)

    # Left-edge vertical ranking list (1. .. 5.)
    num_font = _load_font(68, bold=True)
    lbl_font = _load_font(44, bold=True)
    start_y = HEADER_H + 56
    row_gap = 128

    for rank in range(1, total_ranks + 1):
        ry = start_y + (rank - 1) * row_gap
        is_active = (rank == active_rank)
        num_color = (255, 224, 70, 255) if is_active else (255, 255, 255, 255)
        draw.text(
            (36, ry),
            f"{rank}.",
            font=num_font,
            fill=num_color,
            stroke_width=5,
            stroke_fill=(0, 0, 0, 255),
        )
        label = revealed_labels.get(rank, "")
        if label:
            lbl_color = (255, 245, 160, 255) if is_active else (255, 255, 255, 255)
            draw.text(
                (118, ry + 14),
                label,
                font=lbl_font,
                fill=lbl_color,
                stroke_width=5,
                stroke_fill=(0, 0, 0, 255),
            )

    img.save(out_path, format="PNG")
    return out_path


def _probe_duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(json.loads(r.stdout)["format"]["duration"])


def _make_reaction_badge_overlay(
    base_ov_path: Path,
    out_path: Path,
    reaction_text: str,
) -> Path:
    """Clones the ranking overlay and adds a compact high-contrast punchline badge
    for the very short freeze-frame reaction beat."""
    img = Image.open(base_ov_path).convert("RGBA")
    draw = ImageDraw.Draw(img)
    font = _load_font(62, bold=True)
    text = reaction_text.strip().upper()
    tw = draw.textlength(text, font=font)
    pad_x, pad_y = 44, 22
    box_w = min(W - 80, tw + pad_x * 2)
    box_h = 104 + pad_y // 2
    x0 = (W - box_w) / 2
    y0 = 1520
    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=26,
        fill=(220, 38, 38, 235),
        outline=(255, 224, 70, 255),
        width=6,
    )
    draw.text(
        ((W - tw) / 2, y0 + 18),
        text,
        font=font,
        fill=(255, 255, 255, 255),
        stroke_width=4,
        stroke_fill=(0, 0, 0, 255),
    )
    img.save(out_path, format="PNG")
    return out_path


def render_ranking_short_with_reactions(
    ranked_clips: List[dict],
    output_path: Path,
    work_dir: Path,
    header_line1: Optional[List[Tuple[str, Tuple[int, int, int, int]]]] = None,
    header_line2: Optional[List[Tuple[str, Tuple[int, int, int, int]]]] = None,
) -> Path:
    """Renders a tighter, more transformative @tatroxranking18-style Ranking Short:
    Each item plays:
      1) Crisp source clip with pop-in rank label + pop SFX
      2) Very short (1.05-1.20s) freeze-frame zoom-in beat with synthesized
         royalty-free SFX (boom/scratch/whoosh) + energetic real human laughing
         audio burst (zero robotic TTS).

    ranked_clips item keys:
      rank (int), label (str), path (Path),
      reaction_text (str), reaction_sfx ("boom" | "scratch" | "whoosh"),
      reaction_laugh ("crowd" | "teens" | "hilarious" | "guys" | "big_crowd")
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    sfx_pack = ranking_sfx.ensure_sfx_pack()
    laugh_pack = ranking_sfx.get_laugh_pack()
    default_laugh_cycle = ["teens", "guys", "hilarious", "crowd", "big_crowd"]
    total_ranks = max(c["rank"] for c in ranked_clips)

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

    revealed: dict = {}
    segment_paths: List[Path] = []

    for i, item in enumerate(ranked_clips):
        rank = int(item["rank"])
        revealed[rank] = item["label"]
        reaction_text = (item.get("reaction_text") or "Kya scene hai!").strip()
        sfx_key = item.get("reaction_sfx", "boom")
        sfx_path = sfx_pack.get(sfx_key, sfx_pack["boom"])
        pop_path = sfx_pack["pop"]

        ov_png = _make_ranking_overlay(
            work_dir / f"ov_{i:02d}.png",
            revealed_labels=dict(revealed),
            active_rank=rank,
            line1_segments=header_line1,
            line2_segments=header_line2,
            total_ranks=total_ranks,
        )

        # --- Part A: Main clip with rank reveal pop SFX ---
        clip_seg = work_dir / f"seg_{i:02d}_a.mp4"
        vf_a = (
            f"[0:v]scale={W}:{VIEW_H}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={W}:{VIEW_H},fps=30,setsar=1[fg];"
            f"color=c=black:s={W}x{H}:r=30[bg];"
            f"[bg][fg]overlay=0:{HEADER_H}:shortest=1[comp];"
            f"[comp][1:v]overlay=0:0:shortest=1[vout]"
        )
        af_a = (
            "[0:a]highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=7[maina];"
            "[2:a]volume=0.45,adelay=40|40[popa];"
            "[maina][popa]amix=inputs=2:duration=first:normalize=0[aout]"
        )
        cmd_a = [
            "ffmpeg", "-y",
            "-i", str(item["path"]),
            "-loop", "1", "-i", str(ov_png),
            "-i", str(pop_path),
            "-filter_complex", f"{vf_a};{af_a}",
            "-map", "[vout]", "-map", "[aout]",
            "-shortest",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            str(clip_seg),
        ]
        res_a = subprocess.run(cmd_a, capture_output=True, text=True)
        if res_a.returncode != 0:
            raise RuntimeError(f"FFmpeg clip segment {i} failed:\n{res_a.stderr[-1500:]}")
        segment_paths.append(clip_seg)

        # --- Part B: Very short freeze-frame zoom + SFX + energetic human laugh ---
        last_frame = work_dir / f"last_{i:02d}.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-sseof", "-0.08", "-i", str(item["path"]), "-frames:v", "1", str(last_frame)],
            check=True, capture_output=True,
        )
        laugh_key = item.get("reaction_laugh") or default_laugh_cycle[i % len(default_laugh_cycle)]
        laugh_wav = laugh_pack.get(laugh_key, laugh_pack["crowd"])
        if laugh_wav.exists():
            react_audio = laugh_wav
        else:
            react_audio = ranking_sfx.make_short_reaction_vo(
                text=reaction_text,
                out_wav=work_dir / f"vo_{i:02d}.wav",
                max_sec=1.20,
            )
        react_dur = round(max(0.95, min(1.20, _probe_duration(react_audio))), 2)
        react_frames = max(28, int(round(react_dur * 30)))

        react_ov_png = _make_reaction_badge_overlay(
            ov_png,
            work_dir / f"ov_{i:02d}_react.png",
            reaction_text=reaction_text,
        )
        react_seg = work_dir / f"seg_{i:02d}_b.mp4"
        vf_b = (
            f"[0:v]scale={W}:{VIEW_H}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={W}:{VIEW_H},"
            f"zoompan=z='min(1.18,1+0.0055*on)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={react_frames}:s={W}x{VIEW_H}:fps=30,"
            f"eq=contrast=1.08:saturation=1.20:brightness=-0.02,setsar=1[fg];"
            f"color=c=black:s={W}x{H}:r=30:d={react_dur:.2f}[bg];"
            f"[bg][fg]overlay=0:{HEADER_H}:shortest=1[comp];"
            f"[comp][1:v]overlay=0:0:shortest=1[vout]"
        )
        af_b = (
            "[2:a]volume=0.48[sfx];"
            "[3:a]volume=1.15[laugh];"
            f"[sfx][laugh]amix=inputs=2:duration=longest:normalize=0,"
            f"apad=whole_dur={react_dur:.2f},atrim=0:{react_dur:.2f},"
            f"afade=t=out:st={max(0.2, react_dur - 0.16):.2f}:d=0.16,"
            "loudnorm=I=-14:TP=-1.5:LRA=7[aout]"
        )
        cmd_b = [
            "ffmpeg", "-y",
            "-i", str(last_frame),
            "-loop", "1", "-i", str(react_ov_png),
            "-i", str(sfx_path),
            "-i", str(react_audio),
            "-filter_complex", f"{vf_b};{af_b}",
            "-map", "[vout]", "-map", "[aout]",
            "-t", f"{react_dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            str(react_seg),
        ]
        res_b = subprocess.run(cmd_b, capture_output=True, text=True)
        if res_b.returncode != 0:
            raise RuntimeError(f"FFmpeg reaction segment {i} failed:\n{res_b.stderr[-1500:]}")
        segment_paths.append(react_seg)

    concat_txt = work_dir / "concat.txt"
    concat_txt.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in segment_paths),
        encoding="utf-8",
    )
    res = subprocess.run(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            str(output_path),
        ],
        capture_output=True, text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg concat failed:\n{res.stderr[-1500:]}")
    return output_path


def render_ranking_short(
    ranked_clips: List[dict],
    output_path: Path,
    work_dir: Path,
    header_line1: List[Tuple[str, Tuple[int, int, int, int]]] = None,
    header_line2: List[Tuple[str, Tuple[int, int, int, int]]] = None,
) -> Path:
    """ranked_clips: list in PLAYBACK order (randomized reveal order!), each dict:
       {"rank": int (1..5), "label": str, "path": Path}
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    total_ranks = max(c["rank"] for c in ranked_clips)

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

    revealed: dict = {}
    segment_paths: List[Path] = []

    for i, item in enumerate(ranked_clips):
        rank = int(item["rank"])
        revealed[rank] = item["label"]
        ov_png = _make_ranking_overlay(
            work_dir / f"ov_{i:02d}.png",
            revealed_labels=dict(revealed),
            active_rank=rank,
            line1_segments=header_line1,
            line2_segments=header_line2,
            total_ranks=total_ranks,
        )
        seg_out = work_dir / f"seg_{i:02d}.mp4"
        vf = (
            f"[0:v]scale={W}:{VIEW_H}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={W}:{VIEW_H},fps=30,setsar=1[fg];"
            f"color=c=black:s={W}x{H}:r=30[bg];"
            f"[bg][fg]overlay=0:{HEADER_H}:shortest=1[comp];"
            f"[comp][1:v]overlay=0:0:shortest=1[vout]"
        )
        af = "highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=7"
        cmd = [
            "ffmpeg", "-y",
            "-i", str(item["path"]),
            "-loop", "1", "-i", str(ov_png),
            "-filter_complex", vf,
            "-map", "[vout]",
            "-map", "0:a?",
            "-af", af,
            "-shortest",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            str(seg_out),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg ranking segment {i} failed:\n{res.stderr[-1500:]}")
        segment_paths.append(seg_out)

    concat_txt = work_dir / "concat.txt"
    concat_txt.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in segment_paths),
        encoding="utf-8",
    )
    res = subprocess.run(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            str(output_path),
        ],
        capture_output=True, text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg concat failed:\n{res.stderr[-1500:]}")
    return output_path
