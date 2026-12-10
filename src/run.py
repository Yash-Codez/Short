"""
End-to-end pipeline: generates an original manga story (continuing an active
multi-part series sequentially or starting a new saga), voices it with
emotions/dialogue, builds word-by-word captions, generates manga scenes via
Cloudflare Workers AI, mixes SFX/mastering, renders 9:16 MP4, and uploads.
"""
import shutil
import sys
import time

from . import captions, config, render, script_gen, series_manager, visuals, voice, youtube_upload


def main() -> None:
    run_id = time.strftime("%Y%m%d-%H%M%S")
    work_dir = config.WORK_DIR / run_id
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        print(f"[1/5] Generating script (run {run_id})...")
        series_state = series_manager.load_series()
        if not series_manager.has_pending_part(series_state):
            series_state = script_gen.create_series_bible(
                total_parts=config.DEFAULT_SERIES_PARTS
            )
            series_manager.save_series(series_state)
            print(f"      started series: {series_state['series_title']} ({series_state['total_parts']} parts)")

        part_num = series_manager.next_part_number(series_state)
        print(f"      continuing series: {series_state['series_title']} (Part {part_num}/{series_state['total_parts']})")
        script = script_gen.generate_series_part(series_state)
        print(f"      topic: {script.topic}")
        print(f"      title: {script.title}")

        print("[2/5] Synthesizing emotion & dialogue voice...")
        audio_path = work_dir / "voice.mp3"
        word_timings, beat_meta = voice.synthesize_beats_detailed(script.beats, audio_path)
        total_duration = word_timings[-1].start + word_timings[-1].duration
        print(f"      {len(word_timings)} words, {total_duration:.1f}s")

        print("[3/5] Building captions + generating manga scenes...")
        ass_path = captions.build_ass(word_timings, work_dir / "captions.ass")
        scene_images = visuals.generate_scene_images(script.scene_prompts, work_dir / "scenes")
        print(f"      {len(scene_images)} manga scenes generated")

        print("[4/5] Rendering final video...")
        final_path = work_dir / "final.mp4"
        render.render_video(
            audio_path, ass_path, scene_images, final_path, work_dir / "render_tmp",
            beat_meta=beat_meta,
        )
        size_mb = final_path.stat().st_size / (1024 * 1024)
        print(f"      {final_path} ({size_mb:.1f} MB)")

        print("[5/5] Uploading to YouTube...")
        video_id = youtube_upload.upload_short(
            final_path, script.title, script.description, script.tags, script.hashtags
        )
        script_gen.save_topic(f"{script.topic}_part_{part_num}", script.title)
        series_manager.record_uploaded_part(
            series_state, part_num, video_id, script.title, script.cliffhanger_or_payoff
        )
        print(f"      done: https://youtube.com/watch?v={video_id}")

    except Exception as exc:
        print(f"PIPELINE FAILED: {exc}", file=sys.stderr)
        raise
    finally:
        if (work_dir / "final.mp4").exists():
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
