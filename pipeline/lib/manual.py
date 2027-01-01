"""Posts made by hand. Since 2027-01-01 the X API credits are finished (x_api.posting false), so nothing is posted
through the API: a post is a page with everything ready, opened in the browser, like the X Article page.
posts/<key>/post.html holds the text and the images (embedded, so the page works on its own); its Post button copies
the text, downloads the images and opens X's compose box. Each page is reported to Jarvis (lib/outbox.py).
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

PAGES = core.ROOT / "posts"
TEMPLATE = core.PIPE / "post.html"
FAKE = bool(os.environ.get("POSTS_MANUAL_FAKE"))  # tests: never open a browser


def build(key: str, text: str, images: list[Path], kind: str, day: str) -> Path:
    """posts/<key>/post.html plus a copy of each image next to it; returns the page."""
    out = PAGES / key
    out.mkdir(parents=True, exist_ok=True)
    shown = []
    for img in images:
        if img.resolve() != (out / img.name).resolve():
            shutil.copy(img, out / img.name)
        mime = "image/jpeg" if img.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        shown.append({"name": img.name, "src": f"data:{mime};base64," + base64.b64encode(img.read_bytes()).decode("ascii")})
    core.write_text(out / "post.txt", text)
    data = {"kind": kind, "day": day, "text": text, "chars": len(text), "images": shown}
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    core.write_text(out / "post.html", TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/", blob))
    return out / "post.html"


def open_page(page: Path) -> None:
    if not FAKE:
        webbrowser.open(page.as_uri())
