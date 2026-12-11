"""
Lightweight 24/7 GPU Registry server & client helper.
Runs on EC2 (port 8766) so Colab/Kaggle notebooks automatically publish their
latest trycloudflare.com URL + token on startup, and local Studio / GitHub
Actions / Hermes fetch it automatically with zero manual copy-pasting.

Run server: python -m src.gpu_registry
"""
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

import requests

from . import config

STATE_FILE = config.DATA_DIR / "gpu_endpoint.json"


def fetch_live_gpu(timeout: int = 5) -> tuple[str, str]:
    """Returns (url, token) from GPU_REGISTRY_URL if configured, else config values."""
    reg_url = config.GPU_REGISTRY_URL.rstrip("/")
    reg_key = config.GPU_REGISTRY_KEY
    if reg_url and reg_key:
        try:
            r = requests.get(
                f"{reg_url}/current",
                headers={"Authorization": f"Bearer {reg_key}"},
                timeout=timeout,
            )
            if r.status_code == 200:
                d = r.json()
                if d.get("url"):
                    return d["url"].rstrip("/"), d.get("token", "")
        except requests.RequestException:
            pass
    return config.CUSTOM_GPU_URL.rstrip("/"), config.CUSTOM_GPU_TOKEN


class RegistryHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        print(f"[gpu-registry] {args[0]}")

    def _authorized(self) -> bool:
        expected = config.GPU_REGISTRY_KEY
        if not expected:
            return False
        return self.headers.get("Authorization") == f"Bearer {expected}"

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.split("?", 1)[0] == "/health":
            self._send_json(200, {"status": "ok"})
            return
        if not self._authorized():
            self._send_json(401, {"error": "Unauthorized"})
            return
        if self.path.split("?", 1)[0] == "/research":
            topics = json.loads(config.RESEARCHED_TOPICS_FILE.read_text(encoding="utf-8")) if config.RESEARCHED_TOPICS_FILE.is_file() else []
            graph = json.loads(config.KNOWLEDGE_GRAPH_FILE.read_text(encoding="utf-8")) if config.KNOWLEDGE_GRAPH_FILE.is_file() else {}
            self._send_json(200, {"topics": topics, "graph": graph})
            return
        if self.path.split("?", 1)[0] == "/current":
            if STATE_FILE.is_file():
                self._send_json(200, json.loads(STATE_FILE.read_text(encoding="utf-8")))
            else:
                self._send_json(200, {"url": "", "token": "", "updated_at": None})
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._authorized():
            self._send_json(401, {"error": "Unauthorized"})
            return
        if self.path.split("?", 1)[0] == "/register":
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            url = (payload.get("url") or "").strip().rstrip("/")
            token = (payload.get("token") or "").strip()
            if not url:
                self._send_json(400, {"error": "url is required"})
                return
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            data = {"url": url, "token": token, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            STATE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
            self._send_json(200, {"status": "registered", **data})
            return
        self._send_json(404, {"error": "Not found"})


def main() -> None:
    port = int(os.environ.get("GPU_REGISTRY_PORT", "8766"))
    server = ThreadingHTTPServer(("0.0.0.0", port), RegistryHandler)
    print(f"GPU Registry listening on 0.0.0.0:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
