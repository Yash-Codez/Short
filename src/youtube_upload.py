"""
Uploads the finished video to YouTube via the Data API v3, authenticating
with a long-lived refresh token (no browser interaction at run time —
that one-time step happens in scripts/youtube_authorize.py).

Two separate Google approval gates affect this, and they are NOT the same
thing — see README "YouTube setup" section before relying on this:
  1. OAuth consent screen Testing -> Production (fixes refresh tokens
     expiring every 7 days).
  2. YouTube's own API compliance audit for the *project* (fixes uploaded
     videos being forced to Private regardless of what privacyStatus you
     request — this applies to all unverified API projects created after
     28 July 2020, per Google's own docs). Submit the Audit and Quota
     Extension form early; it can take weeks to clear. Until it does,
     uploads will still succeed, they'll just land as Private.
"""
from pathlib import Path
from typing import List, Optional

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from . import config

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def _get_service(token_path: Optional[Path] = None):
    refresh_token = config.YT_REFRESH_TOKEN
    client_id = config.YT_CLIENT_ID
    client_secret = config.YT_CLIENT_SECRET

    if token_path and Path(token_path).is_file():
        import json as _json
        tdata = _json.loads(Path(token_path).read_text(encoding="utf-8"))
        refresh_token = tdata.get("refresh_token") or refresh_token
        client_id = tdata.get("client_id") or client_id
        client_secret = tdata.get("client_secret") or client_secret

    missing = [name for name, val in [
        ("YT_CLIENT_ID", client_id),
        ("YT_CLIENT_SECRET", client_secret),
        ("YT_REFRESH_TOKEN", refresh_token),
    ] if not val]
    if missing:
        raise RuntimeError(f"Missing YouTube credentials: {', '.join(missing)}")

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=SCOPES,
    )
    return build("youtube", "v3", credentials=creds)


def upload_short(
    video_path: Path,
    title: str,
    description: str,
    tags: List[str],
    hashtags: List[str] = None,
    privacy_status: Optional[str] = None,
    is_short: bool = True,
    token_path: Optional[Path] = None,
) -> str:
    """Uploads video_path as a Short. Returns the new video's ID."""
    youtube = _get_service(token_path=token_path)

    # YouTube shows the first 3 hashtags it finds anywhere in the title or
    # description ABOVE the video title (both web and app) — that's the
    # visible slot viewers actually notice, separate from the invisible
    # "tags" metadata field below. Putting them at the very start of the
    # description (rather than the end) guarantees those 3 get picked.
    if hashtags:
        hashtag_line = " ".join(h if h.startswith("#") else f"#{h}" for h in hashtags)
        description = f"{hashtag_line}\n\n{description}"

    # "#Shorts" in the title/description is the strongest programmatic
    # signal YouTube uses to route a vertical, <60s upload onto the
    # Shorts shelf — there's no separate "shorts" endpoint.
    if is_short and "#shorts" not in title.lower() and "#shorts" not in description.lower():
        description = f"{description}\n\n#Shorts"

    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags,
            "categoryId": config.YT_CATEGORY_ID,
        },
        "status": {
            "privacyStatus": privacy_status or config.YT_PRIVACY_STATUS,
            "selfDeclaredMadeForKids": False,
            # This channel's content is written from scratch by an LLM and
            # narrated by TTS, not a realistic depiction of real people/events,
            # so it does not meet YouTube's bar for "altered or synthetic"
            # disclosure (that's for realistic fakery, not AI-assisted
            # production) — see support.google.com/youtube/answer/15447836.
            # Flip this to True if your content changes to depict real
            # people, places, or events in a realistic way.
            "containsSyntheticMedia": False,
        },
    }

    media = MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    try:
        while response is None:
            status, response = request.next_chunk()
            if status:
                print(f"      upload {int(status.progress() * 100)}%", flush=True)
    except HttpError as e:
        raise RuntimeError(f"YouTube upload failed: {e}") from e

    return response["id"]


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python -m src.youtube_upload <path-to-mp4>")
        raise SystemExit(1)
    video_id = upload_short(
        Path(sys.argv[1]),
        title="Test upload — please ignore",
        description="Manual test upload from the pipeline.",
        tags=["test"],
        hashtags=["#test"],
    )
    print(f"Uploaded: https://youtube.com/watch?v={video_id}")
