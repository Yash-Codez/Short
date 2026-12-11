"""
JSON CLI interface for Hermes Agent (or any external bot/scheduler) to
generate scripts, build videos, and upload Shorts from the command line.

Examples:
  python -m src.hermes_cli generate --mode sheru
  python -m src.hermes_cli build --script-json work/latest_script.json
  python -m src.hermes_cli upload --build-dir work/studio/20261210-120000 --script-json work/latest_script.json --privacy private
"""
import argparse
import json
import time
from pathlib import Path

from . import analytics, captions, config, render, researcher, script_gen, series_manager, visuals, voice, youtube_upload


def cmd_stats(_args) -> None:
    print(json.dumps(analytics.collect_stats(), indent=2))


def cmd_research(_args) -> None:
    ideas = researcher.run_research()
    print(json.dumps({"status": "ok", "count": len(ideas), "ideas": ideas[:5]}))


def cmd_generate(args) -> None:
    if args.mode == "series_new":
        s_state = script_gen.create_series_bible(
            angle=args.angle, total_parts=args.parts, custom_premise=args.premise
        )
        series_manager.save_series(s_state)
        script = script_gen.generate_series_part(s_state, hook_style=args.hook)
    elif args.mode == "series_next":
        s_state = series_manager.load_series()
        if not series_manager.has_pending_part(s_state):
            raise RuntimeError("No pending parts in active series.")
        script = script_gen.generate_series_part(s_state, hook_style=args.hook)
    elif args.mode == "sheru":
        script = script_gen.generate_sheru_script(
            angle=args.angle, hook_style=args.hook, custom_premise=args.premise, save_history=False
        )
    else:
        script = script_gen.generate_script(
            angle=args.angle, hook_style=args.hook, custom_premise=args.premise, save_history=False
        )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = script.model_dump()
    payload["series_part"] = getattr(script, "_series_part", None)
    payload["token_info"] = getattr(script, "_token_info", {})
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok", "script_file": str(out_path), "title": script.title, "topic": script.topic}))


def cmd_build(args) -> None:
    data = json.loads(Path(args.script_json).read_text(encoding="utf-8"))
    build_id = time.strftime("%Y%m%d-%H%M%S")
    build_dir = config.WORK_DIR / "hermes" / build_id
    build_dir.mkdir(parents=True, exist_ok=True)

    audio_path = build_dir / "voice.mp3"
    word_timings, beat_meta = voice.synthesize_beats_detailed(
        data["beats"], audio_path, narrator_voice=args.voice
    )
    ass_path = captions.build_ass(word_timings, build_dir / "captions.ass")
    style = args.style or ("sheru_3d" if args.mode == "sheru" else config.DEFAULT_VISUAL_STYLE)
    scene_images = visuals.generate_scene_images(
        data["scene_prompts"], build_dir, visual_style=style, provider=args.provider
    )
    final_path = build_dir / "final.mp4"
    render.render_video(
        audio_path, ass_path, scene_images, final_path, build_dir / "render_tmp", beat_meta=beat_meta
    )
    print(json.dumps({"status": "ok", "build_dir": str(build_dir), "video_path": str(final_path)}))


def cmd_upload(args) -> None:
    data = json.loads(Path(args.script_json).read_text(encoding="utf-8"))
    video_path = Path(args.build_dir) / "final.mp4"
    if not video_path.is_file():
        raise FileNotFoundError(f"Missing video: {video_path}")

    video_id = youtube_upload.upload_short(
        video_path,
        title=data["title"],
        description=data.get("description", ""),
        tags=data.get("tags", []),
        hashtags=data.get("hashtags", []),
        privacy_status=args.privacy,
    )
    if data.get("series_part"):
        s_state = series_manager.load_series()
        if s_state:
            series_manager.record_uploaded_part(
                s_state, int(data["series_part"]), video_id, data["title"], data.get("cliffhanger_or_payoff", "")
            )
    script_gen.save_topic(data["topic"], data["title"])
    print(json.dumps({"status": "ok", "video_id": video_id, "url": f"https://youtube.com/watch?v={video_id}", "privacy": args.privacy}))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("stats")
    sub.add_parser("research")

    g = sub.add_parser("generate")
    g.add_argument("--mode", default="standalone", choices=["standalone", "sheru", "series_new", "series_next"])
    g.add_argument("--parts", type=int, default=3)
    g.add_argument("--angle", default=None)
    g.add_argument("--hook", default=None)
    g.add_argument("--premise", default=None)
    g.add_argument("--out", default="work/hermes/latest_script.json")

    b = sub.add_parser("build")
    b.add_argument("--script-json", default="work/hermes/latest_script.json")
    b.add_argument("--mode", default="standalone")
    b.add_argument("--style", default=None)
    b.add_argument("--voice", default=None)
    b.add_argument("--provider", default="auto", choices=["auto", "cloudflare", "custom_gpu"])

    u = sub.add_parser("upload")
    u.add_argument("--build-dir", required=True)
    u.add_argument("--script-json", default="work/hermes/latest_script.json")
    u.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"])

    args = parser.parse_args()
    if args.cmd == "stats":
        cmd_stats(args)
    elif args.cmd == "research":
        cmd_research(args)
    elif args.cmd == "generate":
        cmd_generate(args)
    elif args.cmd == "build":
        cmd_build(args)
    elif args.cmd == "upload":
        cmd_upload(args)


if __name__ == "__main__":
    main()
