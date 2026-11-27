#!/usr/bin/env bash
# Turn docs/launch-content/source/indian-business-motion.html into a video, a GIF and a still.
# The page lays out ten frames at a time, each held at its own moment; Chrome photographs the
# column and ffmpeg cuts it up. Free: nothing is called but Chrome and ffmpeg on this machine.
#
#   bash scripts/make_motion.sh            12 seconds at 20 frames a second
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHROME="${CHROME:-/c/Program Files/Google/Chrome/Application/chrome.exe}"
FFMPEG="${FFMPEG:-/c/ffmpeg-master-latest-win64-gpl-shared/bin/ffmpeg.exe}"
NAME="${NAME:-2026-11-27-indian-business}"
SECONDS_LONG=12; FPS=20; PER_PAGE=10; W=1080; H=1350
OUT="$ROOT/docs/launch-content/images/linkedin"
WORK="$(mktemp -d)"
PAGE="file:///$(cygpath -m "$ROOT/docs/launch-content/source/indian-business-motion.html")"
TOTAL=$((SECONDS_LONG * FPS))
mkdir -p "$OUT" "$WORK/frames"

n=0
for ((from = 0; from < TOTAL; from += PER_PAGE)); do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --user-data-dir="$(cygpath -w "$WORK/profile")" \
    --window-size=$W,$((H * PER_PAGE)) --virtual-time-budget=6000 \
    --screenshot="$(cygpath -w "$WORK/page.png")" "$PAGE?from=$from&n=$PER_PAGE&fps=$FPS" 2>/dev/null
  for ((i = 0; i < PER_PAGE; i++)); do
    "$FFMPEG" -y -loglevel error -i "$WORK/page.png" -vf "crop=$W:$H:0:$((i * H))" \
      "$WORK/frames/$(printf '%04d' $n).png"
    n=$((n + 1))
  done
done

# The last frame is held for two more seconds, so the closing line can be read before it loops.
"$FFMPEG" -y -loglevel error -framerate $FPS -i "$WORK/frames/%04d.png" \
  -vf "tpad=stop_mode=clone:stop_duration=2,fps=30,format=yuv420p" -c:v libx264 -crf 18 -movflags +faststart \
  "$OUT/$NAME.mp4"
"$FFMPEG" -y -loglevel error -framerate $FPS -i "$WORK/frames/%04d.png" \
  -vf "tpad=stop_mode=clone:stop_duration=2,fps=12,scale=540:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse=dither=bayer:bayer_scale=4" \
  "$OUT/$NAME.gif"
cp "$WORK/frames/$(printf '%04d' $((TOTAL - 1))).png" "$OUT/$NAME.png"
rm -rf "$WORK"
ls -la "$OUT/$NAME".*
