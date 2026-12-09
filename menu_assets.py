"""Read-only, hash-pinned menu illustrations. No account data or third-party game APIs."""
import hashlib
import json
from pathlib import Path
from functools import lru_cache
import requests
from flask import Response, abort

ROOT = Path(__file__).resolve().parent
MANIFEST = json.loads((ROOT / "menu_assets.json").read_text(encoding="utf-8"))
MAX_SIZE = 2 * 1024 * 1024

@lru_cache(maxsize=32)
def load_asset(name):
    item = MANIFEST[name]
    path = ROOT / "web" / "menu_images" / name
    if path.is_file():
        raw = path.read_bytes()
        if len(raw) <= MAX_SIZE and hashlib.sha256(raw).hexdigest() == item["sha256"]:
            return raw
    with requests.get(item["url"], timeout=(5, 12), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("asset unavailable")
        raw = bytearray()
        for block in response.iter_content(16384):
            raw.extend(block)
            if len(raw) > MAX_SIZE:
                raise ValueError("asset too large")
    if hashlib.sha256(raw).hexdigest() != item["sha256"]:
        raise ValueError("asset hash mismatch")
    return bytes(raw)

def register_menu_assets(app):
    @app.get("/menu-media/<name>")
    def menu_media(name):
        if name not in MANIFEST:
            abort(404)
        try:
            raw = load_asset(name)
        except (OSError, ValueError, requests.RequestException):
            abort(503)
        mime = "image/png" if name.endswith(".png") else "image/svg+xml"
        return Response(raw, mimetype=mime, headers={
            "Cache-Control": "public, max-age=604800",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        })
