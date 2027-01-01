#!/usr/bin/env bash
# The auto post runner. Since 2027-01-01 nothing is posted through the X API (the credits are finished): every post is
# a page that opens in the browser, and the owner posts it by hand. Start it in Git Bash from the x-autopost folder:
#   bash pipeline/run.sh          the build-in-public post at 14:00 (pipeline/lib/bip.py: a form, then the post page) and
#                                 every Monday an X Article (pipeline/lib/article.py: the article page), both reported to
#                                 Jarvis (jarvis-outbox.jsonl). Switched off in pipeline/config.json: the posting loop
#                                 through the X API (x_api.posting), the threads (threads.enabled), the 18:00 post quoting
#                                 the latest article (teaser.enabled), the trending and viral posts (trend.days,
#                                 viral.runs_per_day). Runs until you press Ctrl+C.
#   bash pipeline/run.sh --once   (threads on only) stops after one thread (ready or sent to review)
#   bash pipeline/run.sh --posts N  (threads on only) stops once N threads are ready
# A stopped run resumes at the stage it was in. Settings: pipeline/config.json. Categories: pipeline/categories.json.
set -u
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
export PYTHONUTF8=1
[ -t 1 ] && export RUNNER_COLOR=1   # coloured messages on a terminal (see COLORS in pipeline/lib/core.py)
paint() { if [ -n "${RUNNER_COLOR:-}" ]; then printf '\033[%sm%s\033[0m\n' "$1" "$2"; else echo "$2"; fi; }
PY=python
LOCK=pipeline/.lock
once=0
max=0
made=0
case "${1:-}" in
  --once) once=1 ;;
  --posts) max="${2:-}"
           [[ "$max" =~ ^[1-9][0-9]*$ ]] || { echo "Usage: bash pipeline/run.sh --posts N   (N = how many threads to make)"; exit 1; }
           export POSTS_DAY_TARGET="$max" ;;   # step.py searches more categories while fewer threads are ready today
esac

if [ -f "$LOCK" ] && kill -0 "$(cat "$LOCK" 2>/dev/null)" 2>/dev/null; then
  echo "The runner is already running (pid $(cat "$LOCK")). Stop that one first."
  exit 1
fi
echo $$ > "$LOCK"

cfg() {
  $PY -c 'import functools, json, os, sys
c = json.load(open(os.environ.get("POSTS_CONFIG", "pipeline/config.json"), encoding="utf-8"))
print(functools.reduce(lambda d, k: d[k], sys.argv[1].split("."), c))' "$1"
}
on() {  # "off" only when the setting is explicitly false
  $PY -c 'import functools, json, os, sys
c = json.load(open(os.environ.get("POSTS_CONFIG", "pipeline/config.json"), encoding="utf-8"))
try:
    v = functools.reduce(lambda d, k: d[k], sys.argv[1].split("."), c)
except (KeyError, TypeError):
    v = True
print("off" if v is False else "on")' "$1"
}
idle=$(( $(cfg runner.idle_minutes) * 60 ))
pause=$(( $(cfg runner.error_pause_minutes) * 60 ))

$PY pipeline/lib/summary.py start
poster=""
if [ "$(on x_api.posting)" = on ]; then   # the posting loop through the X API (x_api.posting false: no credits, off)
  [ -f .env ] || [ -n "${POSTS_FAKE_X:-}" ] || paint 93 "WARNING: no .env file in this folder, so nothing can be posted. Create it with the 4 X keys (see README)."
  every=$(cfg poster.interval_seconds)
  ( while :; do $PY pipeline/lib/poster.py; sleep "$every"; done ) &
  poster=$!
fi
bip=""
if [ -z "${POSTS_NO_BIP:-}" ]; then   # the daily build-in-public post: a form opens at bip.time (14:00)
  ( while :; do $PY pipeline/lib/bip.py; sleep 60; done ) &
  bip=$!
fi
trend=""
if [ -z "${POSTS_NO_TREND:-}" ]; then   # the trending post (trend.days empty: switched off)
  ( while :; do $PY pipeline/lib/trend.py; sleep 60; done ) &
  trend=$!
fi
article=""
if [ -z "${POSTS_NO_ARTICLE:-}" ]; then   # the X Article on article.days (Monday), written from 05:00, opened at 09:00
  ( while :; do $PY pipeline/lib/article.py; sleep 60; done ) &
  article=$!
fi
teaser=""
if [ -z "${POSTS_NO_TEASER:-}" ] && [ "$(on teaser.enabled)" = on ]; then   # the 18:00 post quoting the latest X Article
  ( while :; do $PY pipeline/lib/teaser.py; sleep 60; done ) &
  teaser=$!
fi
viral=""
if [ -z "${POSTS_NO_VIRAL:-}" ]; then   # viral outliers from the timeline (viral.runs_per_day 0: switched off)
  ( while :; do $PY pipeline/lib/viral.py; sleep 60; done ) &
  viral=$!
fi

napper=""
nap() { sleep "$1" & napper=$!; wait "$napper"; }   # wait returns at once when Ctrl+C arrives

stop() {
  trap - INT TERM
  kill $poster $bip $trend $article $teaser $viral $napper 2>/dev/null
  wait $poster $bip $trend $article $teaser $viral 2>/dev/null
  echo
  $PY pipeline/lib/summary.py stop
  rm -f "$LOCK"
  exit 0
}
trap stop INT TERM

paint "38;5;117" "Auto post runner started. Press Ctrl+C to stop."
if [ "$(on threads.enabled)" = off ]; then   # 2027-01-01: the owner dropped the thread posts
  paint "38;5;117" "Threads are off: it makes the build-in-public post (14:00) and the Monday X Article, each as a page to post by hand."
  if [ "$once" = 1 ] || [ "$max" -gt 0 ]; then echo "--once and --posts make threads, and threads are switched off (threads.enabled)."; stop; fi
  while :; do nap 3600; done
fi
[ "$max" -gt 0 ] && paint "38;5;117" "It stops by itself once $max threads are ready."
while :; do
  $PY pipeline/lib/step.py
  rc=$?
  [ "$rc" = 0 ] && made=$((made + 1))
  case $rc in
    0|11) [ "$once" = 1 ] && stop                  # ready (in the virality queue), or sent to review/
          [ "$max" -gt 0 ] && [ "$made" -ge "$max" ] && stop ;;
    10|13) ;;                                       # dropped, or a category searched: go on right away
    12) [ "$once" = 1 ] && stop; nap "$idle" ;;     # nothing to do: wait (searches reset at midnight)
    *) [ "$once" = 1 ] && stop; nap "$pause" ;;     # an error: logged, try again shortly
  esac
done
