"""
End-to-end pipeline: generates a complete 4-part storyline + all scenes at once
when starting a new saga, then compiles & uploads the next part sequentially
(Part 1 -> Part 2 -> Part 3 -> Part 4 across the 4 daily scheduled runs).

Also supports `python -m src.run --all-parts` to compile all 4 parts locally
into MP4s in one go.
"""
import argparse
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

from . import captions, config, render, script_gen, series_manager, video_critic, visuals, voice, youtube_upload


def _compile_part(
    series_state: dict,
    part_num: int,
    work_dir: Path,
    upload_privacy: Optional[str] = config.YT_PRIVACY_STATUS,
) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    print(f"      preparing Part {part_num}/{series_state['total_parts']} of '{series_state['series_title']}'...")
    script = script_gen.get_pregenerated_part(series_state, part_num)
    if script is None:
        script = script_gen.generate_series_part(series_state)
    print(f"      topic: {script.topic}")
    print(f"      title: {script.title}")

    print("[2/5] Synthesizing emotion & dialogue voice...")
    audio_path = work_dir / "voice.mp3"
    word_timings, beat_meta = voice.synthesize_beats_detailed(script.beats, audio_path)
    total_duration = word_timings[-1].start + word_timings[-1].duration
    print(f"      {len(word_timings)} words, {total_duration:.1f}s")

    print("[3/5] Building captions + generating scenes...")
    ass_path = captions.build_ass(word_timings, work_dir / "captions.ass")
    scene_images = visuals.generate_scene_images(script.scene_prompts, work_dir / "scenes")
    print(f"      {len(scene_images)} scenes generated")

    print("[4/5] Rendering final video...")
    final_path = work_dir / f"part_{part_num:02d}.mp4"
    render.render_video(
        audio_path, ass_path, scene_images, final_path, work_dir / "render_tmp",
        beat_meta=beat_meta,
    )
    size_mb = final_path.stat().st_size / (1024 * 1024)
    print(f"      {final_path} ({size_mb:.1f} MB)")

    if upload_privacy:
        print(f"[5/5] Verifying >=98% sync gate & uploading Part {part_num} ({upload_privacy})...")
        video_critic.verify_publish_gate(
            final_path,
            title=script.title,
            beats=[b.model_dump() for b in script.beats],
        )
        video_id = youtube_upload.upload_short(
            final_path, script.title, script.description, script.tags, script.hashtags,
            privacy_status=upload_privacy,
        )
        script_gen.save_topic(script.topic, script.title)
        series_manager.record_uploaded_part(
            series_state, part_num, video_id, script.title, script.cliffhanger_or_payoff
        )
        print(f"      done: https://youtube.com/watch?v={video_id}")
    return final_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all-parts", action="store_true", help="Compile all remaining parts of the 4-part saga")
    parser.add_argument("--no-upload", action="store_true", help="Compile locally without uploading to YouTube")
    args = parser.parse_args()

    run_id = time.strftime("%Y%m%d-%H%M%S")
    work_dir = config.WORK_DIR / run_id
    upload_privacy = None if args.no_upload else config.YT_PRIVACY_STATUS
    completed_ok = False

    try:
        print(f"[1/5] Loading/generating saga (run {run_id})...")
        series_state = series_manager.load_series()
        if not series_manager.has_pending_part(series_state):
            series_state = script_gen.create_full_four_part_saga(
                num_parts=config.DEFAULT_SERIES_PARTS
            )
            series_manager.save_series(series_state)
            print(f"      generated full {series_state['total_parts']}-part saga: {series_state['series_title']}")

        if args.all_parts:
            start_part = series_manager.next_part_number(series_state)
            for p_num in range(start_part, int(series_state["total_parts"]) + 1):
                _compile_part(series_state, p_num, work_dir / f"p{p_num:02d}", upload_privacy=upload_privacy)
        else:
            part_num = series_manager.next_part_number(series_state)
            _compile_part(series_state, part_num, work_dir, upload_privacy=upload_privacy)
        completed_ok = True

    except Exception as exc:
        print(f"PIPELINE FAILED: {exc}", file=sys.stderr)
        raise
    finally:
        if completed_ok and not args.all_parts and not args.no_upload:
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
