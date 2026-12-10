"""
Long-form (~30-minute, 16:9 HD) chaptered anime/manga saga generator.
Splits a 30-minute story (~4,500 words, ~130-145 scenes) into 6 cohesive
chapters, saves resumable checkpoints per chapter, uses the Colab/Kaggle T4 GPU
(1024x576 native 16:9) + emotional edge-tts + FFmpeg mastering, and stitches
all chapters into final_30min.mp4.

Run:
  python -m src.longform
  python -m src.longform --resume 20261210-190000
"""
import argparse
import json
import subprocess
import time
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, Field

from . import captions, config, render, script_gen, visuals, voice, youtube_upload

DEFAULT_PREMISE = (
    "An untold ancient warrior fought the gods and was defeated; a shattered "
    "fragment of him buried in the desert sands turned into a baby who grew up "
    "running through harsh dunes, training relentlessly from the start of his "
    "life, and rising to fight the gods again."
)


class ChapterPlan(BaseModel):
    chapter_num: int
    chapter_title: str
    summary: str = Field(description="2-3 sentence plot summary for this ~5-minute chapter")


class SagaOutline(BaseModel):
    title: str = Field(description="Compelling YouTube long-form title under 95 chars")
    description: str = Field(description="3-4 sentence YouTube description for this epic saga")
    tags: List[str] = Field(description="10-15 YouTube tags")
    child_sheet: str = Field(description="Visual description of the protagonist as a desert baby/child")
    warrior_sheet: str = Field(description="Visual description of the protagonist as a grown scarred warrior")
    god_sheet: str = Field(description="Visual description of the tyrannical gods/pantheon")
    chapters: List[ChapterPlan] = Field(description="Exactly N sequential chapters spanning birth to final god-war")


class ChapterScript(BaseModel):
    beats: List[script_gen.StoryBeat] = Field(
        description="24-30 rich, detailed narrative & dialogue beats (each beat 2-4 vivid sentences, totaling ~700-850 words)"
    )
    scene_prompts: List[str] = Field(
        description="22-26 chronological 16:9 dark-fantasy/manga visual prompts matching the beats (no text/bubbles)"
    )
    ending_summary: str = Field(
        description="2-sentence summary of where this chapter ends so the next chapter continues seamlessly"
    )


def _generate_outline(premise: str, num_chapters: int) -> SagaOutline:
    prompt = (
        f"Create a {num_chapters}-chapter epic dark-fantasy manga saga (~30 minutes total).\n"
        f"Premise: {premise}\n"
        f"Progression: Ch1 Fall of the untold warrior & sand fragment -> Ch2 Birth as a desert baby & first run -> "
        f"Ch3 Brutal childhood & youth training -> Ch4 Trials against lesser divine beasts -> "
        f"Ch5 Ascent to the celestial citadel -> Ch6 Final war against the gods.\n"
        f"100% original names and lore (never use existing anime/manga names).\n"
        f"Return JSON matching SagaOutline with exactly {num_chapters} chapters."
    )
    outline, _ = script_gen._generate_once(prompt, schema=SagaOutline)
    return outline


def _generate_chapter(
    outline: SagaOutline,
    ch: ChapterPlan,
    prev_ending: str,
) -> ChapterScript:
    prompt = (
        f"Write Chapter {ch.chapter_num} ('{ch.chapter_title}') of '{outline.title}'.\n"
        f"Chapter plot: {ch.summary}\n"
        f"Previous chapter ended at: {prev_ending or 'Opening of the saga.'}\n"
        f"Visual consistency:\n"
        f"- Child form: {outline.child_sheet}\n"
        f"- Warrior form: {outline.warrior_sheet}\n"
        f"- Gods: {outline.god_sheet}\n"
        f"Target length: 750-850 spoken words across 24-30 beats (2-4 full sentences per beat, ~5 minutes spoken).\n"
        f"Include vivid sensory storytelling, emotional pacing (whisper, tense, intense, shock, calm), "
        f"and dramatic dialogue lines (speaker='protagonist', 'antagonist', 'mysterious').\n"
        f"Provide 20-24 chronological 16:9 widescreen scene_prompts (no text or speech bubbles).\n"
        f"Return JSON matching ChapterScript."
    )
    ch_script, _ = script_gen._generate_once(prompt, schema=ChapterScript)
    return ch_script


def build_longform_saga(
    premise: str = DEFAULT_PREMISE,
    num_chapters: int = 6,
    resume_id: Optional[str] = None,
    visual_style: str = "dark_seinen",
    provider: str = "custom_gpu",
    custom_gpu_url: Optional[str] = None,
    custom_gpu_token: Optional[str] = None,
) -> Path:
    saga_id = resume_id or time.strftime("%Y%m%d-%H%M%S")
    saga_dir = config.WORK_DIR / "longform" / saga_id
    saga_dir.mkdir(parents=True, exist_ok=True)

    outline_path = saga_dir / "outline.json"
    if outline_path.is_file():
        outline = SagaOutline.model_validate_json(outline_path.read_text(encoding="utf-8"))
        print(f"[longform] Resumed outline: {outline.title} ({len(outline.chapters)} chapters)")
    else:
        print(f"[longform] Generating {num_chapters}-chapter saga outline...")
        outline = _generate_outline(premise, num_chapters)
        outline_path.write_text(outline.model_dump_json(indent=2), encoding="utf-8")
        print(f"[longform] Title: {outline.title}")

    chapter_jobs = []
    prev_ending = ""

    # Phase 1: Generate all scripts, audio, and GPU scenes first so Colab/Kaggle
    # GPU time is never wasted waiting on CPU FFmpeg renders between chapters.
    for ch in outline.chapters:
        ch_dir = saga_dir / f"ch_{ch.chapter_num:02d}"
        ch_dir.mkdir(parents=True, exist_ok=True)
        ch_mp4 = saga_dir / f"chapter_{ch.chapter_num:02d}.mp4"
        ch_json = ch_dir / "script.json"

        if ch_json.is_file():
            ch_script = ChapterScript.model_validate_json(ch_json.read_text(encoding="utf-8"))
        else:
            print(f"[ch {ch.chapter_num}/{len(outline.chapters)}] Writing script: {ch.chapter_title}...")
            ch_script = _generate_chapter(outline, ch, prev_ending)
            ch_json.write_text(ch_script.model_dump_json(indent=2), encoding="utf-8")

        prev_ending = ch_script.ending_summary
        if ch_mp4.is_file():
            chapter_jobs.append((ch, ch_dir, ch_mp4, ch_script, None, None))
            continue

        audio_path = ch_dir / "voice.mp3"
        print(f"[ch {ch.chapter_num}] Synthesizing audio ({len(ch_script.beats)} beats)...")
        word_timings, beat_meta = voice.synthesize_beats_detailed(ch_script.beats, audio_path)
        dur = word_timings[-1].start + word_timings[-1].duration
        print(f"[ch {ch.chapter_num}] Audio: {len(word_timings)} words, {dur:.1f}s")

        ass_path = captions.build_ass(
            word_timings,
            ch_dir / "captions.ass",
            words_per_chunk=6,
            font_size=42,
            width=1280,
            height=720,
            margin_v=42,
        )

        print(f"[ch {ch.chapter_num}] Generating {len(ch_script.scene_prompts)} 16:9 scenes...")
        scene_images = visuals.generate_scene_images(
            ch_script.scene_prompts,
            ch_dir / "scenes",
            visual_style=visual_style,
            provider=provider,
            custom_gpu_url=custom_gpu_url,
            custom_gpu_token=custom_gpu_token,
            width=1024,
            height=576,
        )
        chapter_jobs.append((ch, ch_dir, ch_mp4, ch_script, scene_images, beat_meta))

    # Phase 2: Render all chapters on CPU (safe even if Colab disconnects afterward)
    chapter_videos: List[Path] = []
    for ch, ch_dir, ch_mp4, ch_script, scene_images, beat_meta in chapter_jobs:
        if ch_mp4.is_file():
            print(f"[ch {ch.chapter_num}] Already rendered, skipping ({ch_mp4.name})")
            chapter_videos.append(ch_mp4)
            continue

        print(f"[ch {ch.chapter_num}] Rendering 720p 16:9 chapter MP4...")
        render.render_video(
            ch_dir / "voice.mp3",
            ch_dir / "captions.ass",
            scene_images,
            ch_mp4,
            ch_dir / "render_tmp",
            enable_pan=True,
            enable_mastering=True,
            enable_sfx=True,
            beat_meta=beat_meta,
            width=1280,
            height=720,
        )
        chapter_videos.append(ch_mp4)

    final_mp4 = saga_dir / "final_30min.mp4"
    concat_txt = saga_dir / "concat.txt"
    concat_txt.write_text(
        "\n".join(f"file '{v.resolve().as_posix()}'" for v in chapter_videos),
        encoding="utf-8",
    )
    print(f"[longform] Stitching {len(chapter_videos)} chapters into {final_mp4}...")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(final_mp4)],
        check=True,
    )
    size_mb = final_mp4.stat().st_size / (1024 * 1024)
    print(f"[longform] DONE: {final_mp4} ({size_mb:.1f} MB)")
    return final_mp4


ACTION_CLASH_PREMISE = (
    "An intense 2-act anime boss-fight showcase contrasting the Untold Warrior's "
    "desperate duel against the Sky God BEFORE his defeat (shattering in the sky) "
    "with his FINAL REBORN Sand-Shard form returning to unleash a god-slaying clash."
)


def build_action_clash(
    visual_style: str = "dark_seinen",
    provider: str = "custom_gpu",
    upload_privacy: Optional[str] = None,
) -> Path:
    """Builds a fully AI-animated (SDXL->SVD->30fps) action sequence comparing
    the Before-Defeat clash and the Final Reborn God-War clash."""
    clash_id = "clash_" + time.strftime("%Y%m%d-%H%M%S")
    clash_dir = config.WORK_DIR / "longform" / clash_id
    clash_dir.mkdir(parents=True, exist_ok=True)

    print("[action-clash] Generating Before & Final Reborn battle script...")
    script = script_gen.generate_script(
        angle="an epic two-phase anime boss fight: Phase 1 Before Defeat vs Phase 2 Final Reborn Climax",
        hook_style="cold_open",
        target_words="120-150",
        custom_premise=ACTION_CLASH_PREMISE,
        save_history=False,
    )
    (clash_dir / "script.json").write_text(script.model_dump_json(indent=2), encoding="utf-8")

    audio_path = clash_dir / "voice.mp3"
    word_timings, beat_meta = voice.synthesize_beats_detailed(script.beats, audio_path)
    ass_path = captions.build_ass(word_timings, clash_dir / "captions.ass", words_per_chunk=1)

    print(f"[action-clash] Generating {len(script.scene_prompts)} AI SVD video clips (30fps interpolated)...")
    scene_clips = visuals.generate_scene_images(
        script.scene_prompts,
        clash_dir / "clips",
        visual_style=visual_style,
        provider=provider,
        animate_video=True,
    )

    final_mp4 = clash_dir / "action_clash_30fps.mp4"
    render.render_video(
        audio_path,
        ass_path,
        scene_clips,
        final_mp4,
        clash_dir / "render_tmp",
        enable_pan=True,
        enable_mastering=True,
        enable_sfx=True,
        beat_meta=beat_meta,
    )
    print(f"[action-clash] DONE: {final_mp4}")

    if upload_privacy:
        vid = youtube_upload.upload_short(
            final_mp4,
            title=script.title,
            description=script.description,
            tags=script.tags,
            hashtags=script.hashtags,
            privacy_status=upload_privacy,
        )
        print(f"Uploaded ({upload_privacy}): https://youtube.com/watch?v={vid}")
    return final_mp4


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a ~30-minute 16:9 animated saga")
    parser.add_argument("--premise", default=DEFAULT_PREMISE)
    parser.add_argument("--chapters", type=int, default=6)
    parser.add_argument("--resume", default=None, help="Existing saga_id under work/longform/")
    parser.add_argument("--style", default="dark_seinen")
    parser.add_argument("--provider", default="custom_gpu")
    parser.add_argument("--upload", default=None, choices=["private", "unlisted", "public"])
    parser.add_argument("--action-clash", action="store_true", help="Build fully animated 30fps SVD Before vs Reborn battle")
    args = parser.parse_args()

    if args.action_clash:
        build_action_clash(
            visual_style=args.style,
            provider=args.provider,
            upload_privacy=args.upload,
        )
        return

    final_mp4 = build_longform_saga(
        premise=args.premise,
        num_chapters=args.chapters,
        resume_id=args.resume,
        visual_style=args.style,
        provider=args.provider,
    )
    if args.upload:
        outline = SagaOutline.model_validate_json((final_mp4.parent / "outline.json").read_text(encoding="utf-8"))
        vid = youtube_upload.upload_short(
            final_mp4,
            title=outline.title,
            description=outline.description,
            tags=outline.tags,
            privacy_status=args.upload,
            is_short=False,
        )
        print(f"Uploaded ({args.upload}): https://youtube.com/watch?v={vid}")


if __name__ == "__main__":
    main()
