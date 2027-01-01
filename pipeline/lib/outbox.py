"""Jarvis's outbox (Jarvis/docs/jarvis_outbox.md): one JSON line per finished post in jarvis-outbox.jsonl at the
project root; Jarvis reads it every few seconds and lists the post in its X queue with a COPY button for the caption.
Append only, one line per id, the whole line in one write. A failure never stops the caller: it logs a WARN.
The file stays on this PC (.gitignore).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

FILE = core.ROOT / "jarvis-outbox.jsonl"


def rel(p: Path | str) -> str:
    p = Path(p)
    try:
        return p.resolve().relative_to(core.ROOT.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def report(item_id: str, title: str, files: list[Path | str], caption: str | None = None, description: str | None = None,
           note: str | None = None, queue: str = "x") -> bool:
    """Appends the post's line unless its id is already there. True when a line was written."""
    try:
        if FILE.exists():
            for raw in FILE.read_text(encoding="utf-8").splitlines():
                if raw.strip() and json.loads(raw).get("id") == item_id:
                    return False
        line = {"id": item_id, "queue": queue, "title": title.strip()[:140],
                "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "files": [rel(f) for f in files]}
        line.update({k: v for k, v in (("description", description), ("caption", caption), ("note", note)) if v})
        with open(FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        return True
    except Exception as exc:  # noqa: BLE001  the post is made either way
        core.say("WARN", f"Jarvis outbox: could not report {item_id}: {core.undash(str(exc))[:160]}")
        return False
