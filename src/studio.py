"""
Local Web Control Studio for the Manga YouTube Shorts pipeline.
Lets you configure genres/hooks/voices/SFX, generate & edit scripts with
token telemetry, build & preview videos locally, and upload to YouTube
only when you choose.

Run: python -m src.studio
"""
import json
import mimetypes
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from . import captions, channels, config, feedback_store, gpu_registry, manga_scraper, music, render, researcher, script_gen, series_manager, video_critic, visuals, voice, youtube_upload

STUDIO_WORK_DIR = config.WORK_DIR / "studio"
UI_PATH = Path(__file__).resolve().parent / "studio_ui.html"

VOICE_OPTIONS = [
    {"id": "en-US-ChristopherNeural", "label": "Christopher (Deep Narrator)"},
    {"id": "hi-IN-MadhurNeural", "label": "Madhur (Sheru Bhai Hindi/Hinglish)"},
    {"id": "en-IN-PrabhatNeural", "label": "Prabhat (Indian English / Hinglish)"},
    {"id": "en-US-GuyNeural", "label": "Guy (Dramatic Male)"},
    {"id": "en-US-SteffanNeural", "label": "Steffan (Sharp / Intense)"},
    {"id": "en-US-AriaNeural", "label": "Aria (Expressive Female)"},
    {"id": "en-US-JennyNeural", "label": "Jenny (Clear Storyteller)"},
]


def _ensure_ffmpeg_in_path() -> None:
    """On Windows, winget installs FFmpeg into LocalAppData\\Microsoft\\WinGet\\Packages."""
    local_app = os.environ.get("LOCALAPPDATA")
    if not local_app:
        return
    pkg_root = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
    if not pkg_root.exists():
        return
    for bin_dir in pkg_root.glob("Gyan.FFmpeg*/*/bin"):
        if (bin_dir / "ffmpeg.exe").is_file():
            p = str(bin_dir)
            if p not in os.environ.get("PATH", ""):
                os.environ["PATH"] = p + os.pathsep + os.environ.get("PATH", "")
            break


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        print(f"[studio] {args[0]}")

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        path = unquote(self.path.split("?", 1)[0])

        if path == "/" or path == "/index.html":
            html = UI_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if path == "/api/research":
            topics = researcher.load_researched_topics()
            graph = {}
            if config.KNOWLEDGE_GRAPH_FILE.is_file():
                try:
                    graph = json.loads(config.KNOWLEDGE_GRAPH_FILE.read_text(encoding="utf-8"))
                except Exception:
                    graph = {}
            if config.GPU_REGISTRY_URL and config.GPU_REGISTRY_KEY:
                try:
                    import requests as _req
                    r = _req.get(
                        config.GPU_REGISTRY_URL.rstrip("/") + "/research",
                        headers={"Authorization": f"Bearer {config.GPU_REGISTRY_KEY}"},
                        timeout=4,
                    )
                    if r.status_code == 200 and r.json().get("topics"):
                        topics = r.json()["topics"]
                        if r.json().get("graph"):
                            graph = r.json()["graph"]
                except Exception:
                    pass
            if not graph and topics:
                graph = researcher.build_knowledge_graph(topics, [])
            self._send_json(200, {"topics": topics, "graph": graph})
            return

        if path == "/api/feedback":
            self._send_json(200, {"items": list(reversed(feedback_store.load_feedback(15)))})
            return

        if path == "/api/config":
            live_url, live_tok = gpu_registry.fetch_live_gpu()
            self._send_json(200, {
                "angles": config.CONTENT_ANGLES,
                "sheru_angles": config.SHERU_ANGLES,
                "hook_styles": config.HOOK_STYLES,
                "visual_styles": config.VISUAL_STYLES,
                "default_visual_style": config.DEFAULT_VISUAL_STYLE,
                "voices": VOICE_OPTIONS,
                "default_voice": config.TTS_VOICE,
                "default_privacy": config.YT_PRIVACY_STATUS,
                "topic_history_limit": config.TOPIC_HISTORY_LIMIT,
                "active_series": series_manager.load_series(),
                "custom_gpu_url": live_url,
                "custom_gpu_token": live_tok,
                "music_tracks": music.list_available_tracks(),
                "channels": channels.list_channels(),
            })
            return

        if path.startswith("/media/"):
            rel = path[len("/media/"):]
            parts = rel.split("/", 1)
            if len(parts) != 2 or not re.fullmatch(r"[A-Za-z0-9_-]+", parts[0]):
                self._send_json(400, {"error": "Invalid media path"})
                return
            target = (STUDIO_WORK_DIR / parts[0] / Path(parts[1]).name).resolve()
            if not target.is_file() or STUDIO_WORK_DIR.resolve() not in target.parents:
                self._send_json(404, {"error": "File not found"})
                return

            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            size = target.stat().st_size
            range_hdr = self.headers.get("Range")
            if range_hdr and range_hdr.startswith("bytes="):
                start_s, _, end_s = range_hdr[6:].partition("-")
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else size - 1
                end = min(end, size - 1)
                length = max(0, end - start + 1)
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                with open(target, "rb") as f:
                    f.seek(start)
                    self.wfile.write(f.read(length))
            else:
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        try:
            payload = self._read_json()

            if path == "/api/series/reset":
                series_manager.clear_series()
                self._send_json(200, {"active_series": None})
                return

            if path == "/api/topics/curated":
                picked = researcher.pick_curated_topic(
                    category=payload.get("category") or None,
                    mark_used=False,
                )
                if not picked:
                    self._send_json(404, {"error": "No curated topics found"})
                    return
                self._send_json(200, {"topic": picked})
                return

            if path == "/api/channels/create":
                ch = channels.create_channel(
                    name=payload.get("name", ""),
                    mode=payload.get("mode", "manhwa_clipouts"),
                )
                self._send_json(200, {"channel": ch, "channels": channels.list_channels()})
                return

            if path == "/api/manga/search":
                q = (payload.get("query") or "").strip()
                if not q:
                    self._send_json(400, {"error": "Enter a manga/manhwa title to search"})
                    return
                results = manga_scraper.search_manga(q, limit=8)
                self._send_json(200, {"results": results})
                return

            if path == "/api/manga/preview-panels":
                manga_id = (payload.get("manga_id") or "").strip()
                if not manga_id:
                    self._send_json(400, {"error": "Select a manga first"})
                    return
                preview_id = f"panels_{time.strftime('%Y%m%d-%H%M%S')}"
                pdir = STUDIO_WORK_DIR / preview_id
                ch_idx = max(0, int(payload.get("manga_chapter", 1) or 1) - 1)
                page_offset = max(0, int(payload.get("page_offset", 0) or 0))
                pages = manga_scraper.fetch_chapter_pages(
                    manga_id,
                    pdir / "pages",
                    chapter_index=ch_idx,
                    max_pages=page_offset + 8,
                )
                pages = pages[page_offset:page_offset + 8] or pages
                panels = manga_scraper.slice_panels_from_pages(
                    pages,
                    pdir,
                    target_count=int(payload.get("target_count", 14) or 14),
                )
                self._send_json(200, {
                    "preview_id": preview_id,
                    "panels": [
                        {"name": p.name, "url": f"/media/{preview_id}/{p.name}"}
                        for p in panels
                    ],
                })
                return

            if path == "/api/music/add":
                entry = music.add_custom_track(
                    title=payload.get("title", ""),
                    mood=payload.get("mood", "anime_lore"),
                    source=payload.get("source", ""),
                )
                self._send_json(200, {"track": entry, "music_tracks": music.list_available_tracks()})
                return

            if path == "/api/research/run":
                topics = researcher.run_research()
                self._send_json(200, {"topics": topics})
                return

            if path == "/api/test-gpu":
                import requests as _req
                url = (payload.get("custom_gpu_url") or config.CUSTOM_GPU_URL or "").rstrip("/")
                if not url:
                    self._send_json(400, {"error": "Enter a Colab/Kaggle GPU URL first"})
                    return
                r = _req.get(f"{url}/health", timeout=10)
                r.raise_for_status()
                self._send_json(200, r.json())
                return

            if path == "/api/generate-script":
                mode = payload.get("story_mode", "standalone")
                if mode == "series_new":
                    parts = max(4, min(8, int(payload.get("series_parts", 6) or 6)))
                    s_state = script_gen.create_series_bible(
                        angle=payload.get("angle") or None,
                        total_parts=parts,
                        custom_premise=payload.get("custom_premise") or None,
                    )
                    series_manager.save_series(s_state)
                    script = script_gen.generate_series_part(
                        s_state,
                        hook_style=payload.get("hook_style") or None,
                        target_words=payload.get("target_words") or None,
                    )
                    series_manager.save_series(s_state)
                elif mode == "series_next":
                    s_state = series_manager.load_series()
                    if not series_manager.has_pending_part(s_state):
                        self._send_json(400, {"error": "No pending parts in active series. Start a new series first."})
                        return
                    next_p = series_manager.next_part_number(s_state)
                    script = script_gen.get_pregenerated_part(s_state, next_p)
                    if script is None:
                        script = script_gen.generate_series_part(
                            s_state,
                            hook_style=payload.get("hook_style") or None,
                            target_words=payload.get("target_words") or None,
                        )
                elif mode == "manhwa_recap":
                    script = script_gen.generate_manhwa_recap_script(
                        manga_title=payload.get("manga_title") or "Unknown Manhwa",
                        synopsis=payload.get("manga_synopsis") or payload.get("custom_premise") or "",
                        chapter_num=int(payload.get("manga_chapter", 1) or 1),
                        panel_count=14,
                    )
                elif mode == "sheru":
                    script = script_gen.generate_sheru_script(
                        angle=payload.get("angle") or None,
                        hook_style=payload.get("hook_style") or None,
                        target_words=payload.get("target_words") or None,
                        custom_premise=payload.get("custom_premise") or None,
                        save_history=False,
                    )
                else:
                    script = script_gen.generate_script(
                        angle=payload.get("angle") or None,
                        hook_style=payload.get("hook_style") or None,
                        target_words=payload.get("target_words") or None,
                        custom_premise=payload.get("custom_premise") or None,
                        save_history=False,
                    )

                data = script.model_dump()
                data["token_info"] = getattr(script, "_token_info", {})
                data["critic_info"] = getattr(script, "_critic_info", {})
                data["series_part"] = getattr(script, "_series_part", None)
                data["active_series"] = series_manager.load_series()
                self._send_json(200, data)
                return

            if path == "/api/build-video":
                build_id = time.strftime("%Y%m%d-%H%M%S")
                build_dir = STUDIO_WORK_DIR / build_id
                build_dir.mkdir(parents=True, exist_ok=True)

                beats = payload.get("beats", [])
                scene_prompts = [p.strip() for p in payload.get("scene_prompts", []) if p.strip()]
                if not beats or not scene_prompts:
                    self._send_json(400, {"error": "Beats and scene_prompts are required"})
                    return

                audio_path = build_dir / "voice.mp3"
                word_timings, beat_meta = voice.synthesize_beats_detailed(
                    beats,
                    audio_path,
                    narrator_voice=payload.get("narrator_voice") or config.TTS_VOICE,
                    use_emotions=bool(payload.get("use_emotions", True)),
                    use_dialogue_voices=bool(payload.get("use_dialogue_voices", True)),
                )

                ass_path = captions.build_ass(
                    word_timings,
                    build_dir / "captions.ass",
                    words_per_chunk=int(payload.get("words_per_chunk", 1)),
                )

                preview_id = (payload.get("preview_id") or "").strip()
                selected_panels = payload.get("selected_panels") or []
                manga_id = (payload.get("manga_id") or "").strip()
                if preview_id and selected_panels and re.fullmatch(r"[A-Za-z0-9_-]+", preview_id):
                    pdir = STUDIO_WORK_DIR / preview_id
                    scene_images = [
                        (pdir / Path(fn).name) for fn in selected_panels
                        if (pdir / Path(fn).name).is_file()
                    ]
                    if not scene_images:
                        self._send_json(400, {"error": "No valid selected panels found"})
                        return
                elif manga_id:
                    pages = manga_scraper.fetch_chapter_pages(
                        manga_id,
                        build_dir / "manga_pages",
                        chapter_index=max(0, int(payload.get("manga_chapter", 1) or 1) - 1),
                        max_pages=8,
                    )
                    scene_images = manga_scraper.slice_panels_from_pages(
                        pages,
                        build_dir / "manga_panels",
                        target_count=max(8, len(scene_prompts)),
                    )
                else:
                    scene_images = visuals.generate_scene_images(
                        scene_prompts,
                        build_dir,
                        visual_style=payload.get("visual_style") or config.DEFAULT_VISUAL_STYLE,
                        provider=payload.get("image_provider") or "auto",
                        custom_gpu_url=payload.get("custom_gpu_url") or None,
                        custom_gpu_token=payload.get("custom_gpu_token") or None,
                        animate_video=bool(payload.get("animate_video", False)),
                    )

                final_path = build_dir / "final.mp4"
                render.render_video(
                    audio_path,
                    ass_path,
                    scene_images,
                    final_path,
                    build_dir / "render_tmp",
                    enable_pan=bool(payload.get("enable_pan", True)),
                    enable_mastering=bool(payload.get("enable_mastering", True)),
                    enable_sfx=bool(payload.get("enable_sfx", True)),
                    beat_meta=beat_meta,
                    music_track=payload.get("music_track") or "auto",
                )

                duration = word_timings[-1].start + word_timings[-1].duration
                size_mb = round(final_path.stat().st_size / (1024 * 1024), 2)
                review_data = None
                try:
                    review_data = video_critic.review_rendered_video(
                        final_path,
                        title=payload.get("title", ""),
                        beats=beats,
                        build_id=build_id,
                        topic=payload.get("topic", ""),
                    )
                except Exception as exc:
                    print(f"      (auto AI review skipped: {exc})")

                self._send_json(200, {
                    "build_id": build_id,
                    "video_url": f"/media/{build_id}/final.mp4",
                    "scene_urls": [f"/media/{build_id}/{p.name}" for p in scene_images],
                    "duration": round(duration, 1),
                    "size_mb": size_mb,
                    "review": review_data,
                })
                return

            if path == "/api/review-video":
                build_id = payload.get("build_id", "")
                if not re.fullmatch(r"[A-Za-z0-9_-]+", build_id):
                    self._send_json(400, {"error": "Invalid build_id"})
                    return
                final_path = STUDIO_WORK_DIR / build_id / "final.mp4"
                if not final_path.is_file():
                    self._send_json(404, {"error": "Rendered video not found"})
                    return
                review = video_critic.review_rendered_video(
                    final_path,
                    title=payload.get("title", ""),
                    beats=payload.get("beats", []),
                    build_id=build_id,
                    topic=payload.get("topic", ""),
                )
                self._send_json(200, review)
                return

            if path == "/api/feedback":
                bid = (payload.get("build_id") or "").strip()
                if not bid:
                    self._send_json(400, {"error": "build_id is required"})
                    return
                feedback_store.record_human_feedback(
                    build_id=bid,
                    title=payload.get("title", ""),
                    rating=payload.get("rating", ""),
                    notes=payload.get("notes", ""),
                    topic=payload.get("topic", ""),
                )
                self._send_json(200, {"items": list(reversed(feedback_store.load_feedback(15)))})
                return

            if path == "/api/regenerate-with-feedback":
                prev_bid = (payload.get("build_id") or "").strip()
                if not re.fullmatch(r"[A-Za-z0-9_-]+", prev_bid):
                    self._send_json(400, {"error": "Build a video first"})
                    return
                prev_dir = STUDIO_WORK_DIR / prev_bid
                existing_scenes = sorted(prev_dir.glob("scene_*.*")) or sorted((prev_dir / "manga_panels").glob("panel_*.*"))
                if not existing_scenes:
                    self._send_json(404, {"error": "No existing frames found to re-sync"})
                    return

                notes = (payload.get("notes") or "").strip()
                rating = (payload.get("rating") or "").strip()
                if notes or rating:
                    feedback_store.record_human_feedback(
                        build_id=prev_bid,
                        title=payload.get("title", ""),
                        rating=rating,
                        notes=notes,
                        topic=payload.get("topic", ""),
                    )

                fb_items = feedback_store.load_feedback(limit=60)
                prev_fb = next((x for x in fb_items if x.get("build_id") == prev_bid), {})
                new_script = script_gen.regenerate_with_feedback(
                    title=payload.get("title", ""),
                    beats=payload.get("beats", []),
                    scene_prompts=payload.get("scene_prompts", []),
                    human_notes=notes or prev_fb.get("human_feedback", {}).get("notes", ""),
                    human_rating=rating or prev_fb.get("human_feedback", {}).get("rating", ""),
                    ai_review=prev_fb.get("ai_review"),
                )

                new_bid = time.strftime("%Y%m%d-%H%M%S")
                new_dir = STUDIO_WORK_DIR / new_bid
                new_dir.mkdir(parents=True, exist_ok=True)

                beats_dicts = [b.model_dump() for b in new_script.beats]
                audio_path = new_dir / "voice.mp3"
                word_timings, beat_meta = voice.synthesize_beats_detailed(
                    beats_dicts,
                    audio_path,
                    narrator_voice=payload.get("narrator_voice") or config.TTS_VOICE,
                    use_emotions=True,
                    use_dialogue_voices=True,
                )
                ass_path = captions.build_ass(word_timings, new_dir / "captions.ass", words_per_chunk=1)
                final_path = new_dir / "final.mp4"
                render.render_video(
                    audio_path, ass_path, existing_scenes, final_path, new_dir / "render_tmp",
                    enable_pan=True, enable_mastering=True, enable_sfx=True,
                    beat_meta=beat_meta, music_track=payload.get("music_track") or "auto",
                )
                duration = word_timings[-1].start + word_timings[-1].duration
                size_mb = round(final_path.stat().st_size / (1024 * 1024), 2)
                review_data = None
                try:
                    review_data = video_critic.review_rendered_video(
                        final_path, title=new_script.title, beats=beats_dicts,
                        build_id=new_bid, topic=new_script.topic,
                    )
                except Exception as exc:
                    print(f"      (auto AI review skipped: {exc})")

                self._send_json(200, {
                    "build_id": new_bid,
                    "video_url": f"/media/{new_bid}/final.mp4",
                    "duration": round(duration, 1),
                    "size_mb": size_mb,
                    "script": new_script.model_dump(),
                    "critic_info": getattr(new_script, "_critic_info", {}),
                    "review": review_data,
                })
                return

            if path == "/api/upload":
                build_id = payload.get("build_id", "")
                if not re.fullmatch(r"[A-Za-z0-9_-]+", build_id):
                    self._send_json(400, {"error": "Invalid build_id"})
                    return
                final_path = STUDIO_WORK_DIR / build_id / "final.mp4"
                if not final_path.is_file():
                    self._send_json(404, {"error": "Rendered video not found"})
                    return

                privacy = payload.get("privacy_status") or config.YT_PRIVACY_STATUS
                if privacy not in {"private", "unlisted", "public"}:
                    privacy = "private"

                video_critic.verify_publish_gate(
                    final_path,
                    build_id=build_id,
                    title=payload.get("title", ""),
                    beats=payload.get("beats", []),
                )

                ch_slug = payload.get("channel_slug") or "healthy_haldi"
                video_id = youtube_upload.upload_short(
                    final_path,
                    title=payload.get("title", "Original Manga Short"),
                    description=payload.get("description", ""),
                    tags=payload.get("tags", []),
                    hashtags=payload.get("hashtags", []),
                    privacy_status=privacy,
                    token_path=channels.get_token_path(ch_slug),
                )
                if payload.get("series_part"):
                    s_state = series_manager.load_series()
                    if s_state:
                        series_manager.record_uploaded_part(
                            s_state,
                            int(payload["series_part"]),
                            video_id,
                            payload.get("title", ""),
                            payload.get("cliffhanger_or_payoff", ""),
                        )
                if payload.get("topic") and payload.get("title"):
                    script_gen.save_topic(payload["topic"], payload["title"])

                self._send_json(200, {
                    "video_id": video_id,
                    "url": f"https://youtube.com/watch?v={video_id}",
                    "privacy_status": privacy,
                    "active_series": series_manager.load_series(),
                })
                return

            self._send_json(404, {"error": "Unknown endpoint"})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})


def main() -> None:
    _ensure_ffmpeg_in_path()
    STUDIO_WORK_DIR.mkdir(parents=True, exist_ok=True)
    host, port = "127.0.0.1", int(os.environ.get("STUDIO_PORT", "8765"))
    server = ThreadingHTTPServer((host, port), StudioHandler)
    print(f"Manga Shorts Control Studio running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down studio.")


if __name__ == "__main__":
    main()
