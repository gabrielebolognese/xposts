"""The daily build-in-public post. run.sh runs this every minute. From bip.time (14:00), until today's post is made,
it serves a small form at http://127.0.0.1:<bip.port> and opens it in the browser: the replies written today, today's
views, and how the day really went (since 2026-12-15): yes/no boxes (calisthenics video, FlashFX video, YouTube video
progress, studied, bad day; the video boxes come pre-ticked from Jarvis's /api/stats), "If you replicated today for 300
days, would you reach your goal?", a 1 to 10 rating, and free notes that steer the writing but never appear in the
post. The post is honest about the day: its wording scales with the rating (a 1 opens with "Today was absolute
garbage."), the 300-days answer is a fixed line. On submit:
  1. Jarvis's /mbrief for the last bip.brief_minutes (Jarvis's API on this PC): what got done today, all projects
  2. a screenshot of Jarvis's STATISTICS tab (lib/bip-shot.mjs)
  3. Opus writes the parts from pipeline/prompts/bip.md (a hook about building, what got done); the code adds the
     fixed lines (the day opener, "On X today: ..." with the typed numbers, the closer) and checks the format. A
     "hook" in the day's state file is used as the first line instead of the model's.
  4. the post page (lib/manual.py, since 2027-01-01 when the X API credits ran out): posts/<date>-bip/post.html with the
     text and the screenshot opens in the browser, and the owner posts it by hand; it is reported to Jarvis
     (jarvis-outbox.jsonl)
The form shows each step, then the post and a link to its page. State: pipeline/data/bip/<date>.json.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai  # noqa: E402
import core  # noqa: E402
import manual  # noqa: E402
import outbox  # noqa: E402

DIR = core.DATA / "bip"
PAGE = core.PIPE / "bip.html"
CROSS = chr(0x274C)
DASHES = f"[{chr(0x2014)}{chr(0x2013)}]"
EMOJI = f"[{chr(0x1F000)}-{chr(0x1FAFF)}{chr(0x2600)}-{chr(0x27BF)}]"
SENTENCE_MAX, ITEM_MAX, PARAGRAPHS_MAX = 150, 60, 3
SAVING = threading.Lock()
# The day's yes/no boxes: the form's question, how the post names it, and the word the done part must contain
CHECKS = [("calisthenics", "Made a calisthenics video?", r"calisthenics"),
          ("flashfx", "Made a FlashFX video?", r"flash\s*fx"),
          ("youtube", "Went forward with a YouTube video?", r"youtube"),
          ("studied", "Studied?", r"stud(y|ied|ying)")]
GARBAGE = "Today was absolute garbage."  # the hook of a day rated 1, the owner's own words
NOTES_MAX, QUOTE_WORDS = 2000, 6


def day_number(d: date) -> int:
    """bip.day on bip.day_date (day 5 on 2026-11-17), one more each calendar day."""
    return core.cfg("bip.day", 5) + (d - date.fromisoformat(core.cfg("bip.day_date", "2026-11-17"))).days


def load(d: date) -> dict:
    return core.load_json(DIR / f"{d}.json", {})


def save(d: date, **values) -> dict:
    with SAVING:
        st = {**load(d), **values}
        core.save_json(DIR / f"{d}.json", st)
        return st


# Inputs ----------------------------------------------------------------------------------------------------------------

def http_json(url: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error")
        except ValueError:
            msg = None
        raise RuntimeError(f"Jarvis: {msg or e}") from None
    except urllib.error.URLError:
        raise RuntimeError("Jarvis is not running: start it (npm run dev in the Jarvis folder), then press Submit again") from None


def jarvis_brief() -> str:
    """Jarvis's /mbrief: one plain note of what got done across all projects (its job, polled until done)."""
    api, minutes = core.cfg("bip.jarvis_api"), core.cfg("bip.brief_minutes", 720)
    job = http_json(f"{api}/api/console/summarize", {"minutes": minutes, "label": f"{minutes // 60}h", "brief": True})["job"]
    after, text, end = 0, "", time.time() + 1800
    while time.time() < end:
        j = http_json(f"{api}/api/console/job?id={job}&after={after}")
        for e in j.get("events", []):
            if e.get("kind") == "text":
                text = e.get("text", "")
            elif e.get("kind") == "error":
                raise RuntimeError(f"Jarvis: {e.get('text')}")
        after += len(j.get("events", []))
        if j.get("done"):
            break
        time.sleep(3)
    if not text.strip():
        raise RuntimeError("Jarvis's /mbrief returned nothing")
    return text.strip()


def prefill(d: date) -> dict:
    """The video boxes pre-ticked from Jarvis's /api/stats: an account that made something today. Only a starting point
    (the owner changes any box before submitting); {} when Jarvis is not running or today is not in its stats."""
    try:
        with urllib.request.urlopen(f"{core.cfg('bip.jarvis_api')}/api/stats", timeout=5) as r:
            stats = json.loads(r.read().decode("utf-8"))
        i = stats["days"].index(str(d))
        made = lambda q: bool(q.get("made") and q["made"][i] > 0)  # noqa: E731
        queues = stats["queues"]
        return {"calisthenics": any(made(q) for q in queues if q["id"] == "calisthenics"),
                "flashfx": any(made(q) for q in queues if q["id"] in ("flashfx", "yt-flashfx")),
                "youtube": any(made(q) for q in queues if q.get("platform") == "YT")}
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return {}


def jarvis_shot(out: Path) -> None:
    p = subprocess.run(["node", str(core.PIPE / "lib" / "bip-shot.mjs"), core.cfg("bip.jarvis_web"), str(out)],
                       cwd=core.ROOT, capture_output=True, timeout=400)
    if p.returncode or not out.exists():
        err = p.stderr.decode("utf-8", "replace").strip().splitlines() or ["no output"]
        raise RuntimeError(f"the Jarvis screenshot failed: {err[-1][:200]}")


# The post --------------------------------------------------------------------------------------------------------------

def sentences(line: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", line.strip()) if s]


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def quoted(notes: str, text: str) -> str:
    """The first run of QUOTE_WORDS words from the owner's notes that shows up in the text ("" when none does)."""
    n, t = words(notes), " ".join(words(text))
    for i in range(len(n) - QUOTE_WORDS + 1):
        run = " ".join(n[i:i + QUOTE_WORDS])
        if f" {run} " in f" {t} ":
            return run
    return ""


def problems(parts: dict, day: dict | None = None) -> list[str]:
    """The measurable rules: a one-sentence hook, the mix in what got done (not required on a bad day), lengths, plain
    text; with the day's answers: every checklist item named, and nothing quoted from the owner's notes."""
    out = []
    text = parts.get("hook", "").strip()
    if "\n" in text or len(sentences(text)) != 1:
        out.append("hook: exactly one sentence on one line")
    lines = [ln.strip() for ln in parts.get("done", "").splitlines() if ln.strip()]
    short_day = bool(day) and (day["rating"] <= 4 or day.get("bad_day"))  # a bad day can be short: no list forced
    if not short_day and (not any(ln.startswith("- ") for ln in lines) or all(ln.startswith("- ") for ln in lines)):
        out.append("done: mix a list with sentences and paragraphs")
    if day:
        for key, question, pattern in CHECKS:
            if not re.search(pattern, parts.get("done", ""), re.I):
                out.append(f"done: say whether this was done today ({question} {'yes' if day.get(key) else 'no'})")
        run = quoted(day.get("notes", ""), f"{parts.get('hook', '')} {parts.get('done', '')}")
        if run:
            out.append(f"the owner's notes are instructions, never text for the post: do not quote them (\"{run}\")")
    paragraphs = [ln for ln in lines if not ln.startswith("- ") and len(sentences(ln)) >= 2]
    if len(paragraphs) > PARAGRAPHS_MAX:
        out.append(f"done: {len(paragraphs)} paragraphs, at most {PARAGRAPHS_MAX}")
    for key in ("hook", "done"):
        text = parts.get(key, "")
        for line in (ln.strip() for ln in text.splitlines()):
            if line.startswith("- "):
                if len(line) - 2 > ITEM_MAX:
                    out.append(f"{key}: list item over {ITEM_MAX} characters: {line[:70]}")
            else:
                out += [f"{key}: sentence over {SENTENCE_MAX} characters: {s[:70]}" for s in sentences(line) if len(s) > SENTENCE_MAX]
        if re.search(DASHES, text):
            out.append(f"{key}: no em or en dashes")
        if re.search(r"https?://|www\.", text):
            out.append(f"{key}: no links")
        if re.search(r"\*\*|^#|`", text, re.M):
            out.append(f"{key}: no markdown")
        if re.search(EMOJI, text):
            out.append(f"{key}: no emojis")
    return out


def goal_line(goal: bool) -> str:
    """The owner's answer to "If you replicated today for 300 days, would you reach your goal?", in their voice."""
    return f"If I repeated today for 300 days, I would {'' if goal else 'not '}reach my goal."


def assemble(parts: dict, day: int, replies: str, views: str, goal: bool | None = None) -> str:
    verdict = [] if goal is None else [goal_line(goal)]
    return "\n\n".join([parts["hook"].strip(), f"This is day {day} of building in public.",
                        f"On X today: {replies} replies written and {views} views.",
                        parts["done"].strip(), *verdict, f"See you on day {day + 1}",
                        f"1000 followers {CROSS}\nmonetization {CROSS}"])


def tone(rating: int, bad: bool) -> dict:
    """How the rating shapes the post: the wording, the hook, the done part, the length (the owner: no forced
    positivity, a 1 or 2 said bluntly, a 5 an ordinary day, a 9 or 10 a great one)."""
    if rating == 1:
        t = ('Absolute trash. The code opens the post with "Today was absolute garbage." Write the rest just as bluntly: '
             "what went wrong and what did not get done. No silver lining, no excuses, no motivational ending.")
    elif rating == 2:
        t = ("A terrible day. Say it bluntly, in plain words. No silver lining, no excuses, no motivational ending.")
    elif rating <= 4:
        t = "A bad day. Say plainly that it was a bad day and why. Do not dress up the little that got done."
    elif rating <= 6:
        t = "An ordinary day. Matter of fact: no hype and no drama."
    elif rating <= 8:
        t = "A good day. Confident and specific, still no hype."
    else:
        t = "A great day. Say so with energy and let the facts carry it."
    if bad and rating > 4:
        t += " The owner still marked it a bad day: say that too, honestly."
    low = rating <= 4 or bad
    return {
        "TONE": t,
        "HOOK_RULE": ("Say plainly how the day went (it was a bad one), in the tone above. Not about the tools."
                      if low else
                      "About BUILDING today, in the tone above: how building with Claude went (what it proved it can do, "
                      "speed, limits, time, budget, a surprise in the process). Never about what was built. For a strong day "
                      'the tone to aim for: "Today Claude Opus 5.5 proved to be EXTREMELY capable even with tight time and '
                      'budget." One word in capitals for emphasis is fine.'),
        "DONE_RULE": ("A bad day can be short: a few honest lines are enough. Do NOT pad it with the brief's list to look "
                      "productive; mention only what truly mattered." if low else
                      "This is the richest part of the post: the brief is a dry list of lines; turn it into a rich, readable "
                      "post, not an article. Start with the building itself (what was built, fixed, shipped), then the rest. "
                      "Alternate the forms: a single sentence, then a short list, then a short paragraph, and so on."),
        "MIX_RULE": ("A list is optional on a day like this." if low else
                     "At least one list, and at least one line that is not a list."),
        "LENGTH": "400 to 900" if rating <= 2 else "600 to 1,200" if low else "900 to 1,600" if rating <= 6 else "1,200 to 2,200",
    }


def recent_hooks(d: date) -> list[str]:
    """The first lines of the last week's posts, so the hook does not repeat itself."""
    texts = [core.load_json(DIR / f"{d - timedelta(days=i)}.json", {}).get("text", "") for i in range(1, 8)]
    return [t.splitlines()[0] for t in texts if t]


def write_post(d: date, brief: str, replies: str, views: str, work: Path, day: dict) -> str:
    """day: the form's answers {calisthenics, flashfx, youtube, studied, bad_day, goal, rating, notes}."""
    # The first line: one the owner set in the day's state file, else the fixed line of a day rated 1, else the model's
    given = load(d).get("hook") or (GARBAGE if day["rating"] == 1 else None)
    prompt = core.render(
        "bip", DATE=str(d), DAY=str(day_number(d)), BRIEF=brief, RATING=str(day["rating"]),
        CHECKS="\n".join(f"- {q} {'yes' if day.get(k) else 'no'}" for k, q, _ in CHECKS)
               + f"\n- Was it a bad day? {'yes' if day.get('bad_day') else 'no'}",
        GOAL="yes" if day["goal"] else "no", GOAL_LINE=goal_line(day["goal"]),
        HOOK_FIXED=f'; on this day the code uses "{given}" instead' if given else "",
        NOTES=day.get("notes", "").strip() or "(none today)",
        RECENT="\n".join(f"- {h}" for h in recent_hooks(d)) or "(none yet)", **tone(day["rating"], day.get("bad_day")))

    def ask(name: str, text: str) -> dict:
        parts = ai.call("bip", work, name, text, schema="bip")
        return {**parts, "hook": given} if given else parts

    parts = ask("write", prompt)
    for rnd in range(core.cfg("bip.fix_rounds", 2)):
        probs = problems(parts, day)
        if not probs:
            break
        parts = ask(f"fix-{rnd + 1}", f"{prompt}\n\nYour last answer:\n{json.dumps(parts, ensure_ascii=False, indent=1)}"
                    "\n\nIt breaks these rules. Fix them and return both parts again:\n" + "\n".join(f"- {p}" for p in probs))
    probs = problems(parts, day)
    if probs:
        raise RuntimeError("the post still breaks the format: " + "; ".join(probs[:4]))
    return assemble(parts, day_number(d), replies, views, day["goal"])


def ready(d: date, text: str, images: list[Path]) -> Path:
    """The post to make by hand (no X API since 2027-01-01): its page, opened in the browser and reported to Jarvis."""
    n = day_number(d)
    page = manual.build(f"{d}-bip", text, images, f"Build in public, day {n}", f"{d:%A %d %B %Y}")
    manual.open_page(page)
    outbox.report(f"bip-{d}", text.splitlines()[0], [page, *(page.parent / i.name for i in images)], caption=text,
                  description=f"Build in public, day {n}. Open the page and press Post: it copies the text, downloads the "
                              "screenshot and opens X.")
    save(d, status="ready", page=str(page), text=text, step="Ready: post it by hand from the page", ready_at=time.time())
    core.say("POST", f"build in public, day {n}: the post page is open in the browser ({page}). Post it by hand")
    return page


def make(d: date, replies: int, views: int, day: dict) -> None:
    work = DIR / str(d)
    try:
        r, v = f"{replies:,}", f"{views:,}"
        save(d, status="working", step="Asking Jarvis for today's brief (/mbrief, a few minutes)", replies=replies, views=views,
             day=day)
        brief = jarvis_brief()
        core.write_text(work / "brief.txt", brief)
        save(d, step="Taking the screenshot")
        images = [work / "1-jarvis-stats.png"]
        jarvis_shot(images[0])
        save(d, step="Writing the post", images=[i.name for i in images])
        text = write_post(d, brief, r, v, work, day)
        core.write_text(work / "post.txt", text)
        save(d, step="Making the post page")
        ready(d, text, images)
    except Exception as exc:  # the form shows it and can be submitted again
        core.say("ERROR", f"build in public: {core.undash(str(exc))[:200]}")
        save(d, status="error", error=core.undash(str(exc))[:400])


# The form --------------------------------------------------------------------------------------------------------------

def parse_day(body: dict) -> dict:
    """The form's answers about the day; ValueError with the message the form shows."""
    if body.get("goal") not in ("yes", "no"):
        raise ValueError("answer the 300 days question")
    try:
        rating = int(body.get("rating"))
    except (TypeError, ValueError):
        rating = 0
    if not 1 <= rating <= 10:
        raise ValueError("rate the day from 1 to 10")
    notes = str(body.get("notes") or "").strip()
    if len(notes) > NOTES_MAX:
        raise ValueError(f"the notes are over {NOTES_MAX} characters")
    return {**{k: bool(body.get(k)) for k, _, _ in CHECKS}, "bad_day": bool(body.get("bad_day")),
            "goal": body["goal"] == "yes", "rating": rating, "notes": notes}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def send(self, code: int, body, kind: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        d = self.server.day
        if self.path == "/":
            return self.send(200, PAGE.read_text(encoding="utf-8").replace("{{DAY}}", str(day_number(d))).encode("utf-8"),
                             "text/html; charset=utf-8")
        if self.path == "/status":
            return self.send(200, load(d))
        if self.path == "/prefill":
            return self.send(200, prefill(d))
        page = Path(load(d).get("page") or "")
        if self.path == "/page" and page.name == "post.html" and page.exists():  # the post page again, from the form
            return self.send(200, page.read_bytes(), "text/html; charset=utf-8")
        name = self.path.removeprefix("/image/")
        if re.fullmatch(r"[\w-]+\.png", name) and (DIR / str(d) / name).exists():
            return self.send(200, (DIR / str(d) / name).read_bytes(), "image/png")
        self.send(404, {"error": "not found"})

    def do_POST(self) -> None:
        d = self.server.day
        if self.path != "/submit" or self.headers.get("Origin", self.server.origin) != self.server.origin:
            return self.send(403, {"error": "not allowed"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            replies, views = int(body["replies"]), int(body["views"])
            if replies < 0 or views < 0:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self.send(400, {"error": "type two whole numbers"})
        try:
            day = parse_day(body)
        except ValueError as exc:
            return self.send(400, {"error": str(exc)})
        with SAVING:
            if load(d).get("status") in ("working", "queued", "posted", "ready"):
                return self.send(409, {"error": "already being made"})
        save(d, status="working", step="Starting", error=None)
        threading.Thread(target=make, args=(d, replies, views, day), daemon=True).start()
        self.send(200, {"ok": True})


def main() -> None:
    now = core.now_rome()
    d = now.date()
    st = load(d)
    if st.get("status") in ("queued", "posted", "ready"):
        return
    if now < datetime.fromisoformat(f"{d}T{core.cfg('bip.time', '14:00')}").replace(tzinfo=core.ROME):
        return
    port = core.cfg("bip.port", 3003)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:  # the form is already open
        return
    server.day, server.origin = d, f"http://127.0.0.1:{port}"
    if st.get("status") in (None, "working"):  # new, or cut short by a restart: ask again
        save(d, status="waiting")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    core.say("POST", f"build in public, day {day_number(d)}: type today's replies and views at {server.origin}")
    webbrowser.open(server.origin)
    while core.now_rome().date() == d:  # open until the post page is ready (and 10 more minutes) or midnight
        st = load(d)
        if st.get("status") in ("ready", "posted") and time.time() - (st.get("ready_at") or st.get("posted_at") or 0) > 600:
            break
        time.sleep(5)
    server.shutdown()


if __name__ == "__main__":
    main()
