#!/usr/bin/env bash
# Turn docs/launch-content/source/indian-business-carousel.html into a PDF for a LinkedIn
# document post, and one picture per slide. Free: only Chrome and ffmpeg on this machine.
#
#   bash scripts/make_carousel.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHROME="${CHROME:-/c/Program Files/Google/Chrome/Application/chrome.exe}"
FFMPEG="${FFMPEG:-/c/ffmpeg-master-latest-win64-gpl-shared/bin/ffmpeg.exe}"
NAME="${NAME:-2026-11-27-indian-business-carousel}"
SLIDES="${SLIDES:-5}"; W=1080; H=1350
OUT="$ROOT/docs/launch-content/images/linkedin"
WORK="$(mktemp -d)"
PAGE="file:///$(cygpath -m "$ROOT/docs/launch-content/source/indian-business-carousel.html")"
mkdir -p "$OUT"

"$CHROME" --headless=new --disable-gpu --no-pdf-header-footer --user-data-dir="$(cygpath -w "$WORK/profile")" \
  --virtual-time-budget=6000 --print-to-pdf="$(cygpath -w "$OUT/$NAME.pdf")" "$PAGE" 2>/dev/null
"$CHROME" --headless=new --disable-gpu --hide-scrollbars --user-data-dir="$(cygpath -w "$WORK/profile")" \
  --window-size=$W,$((H * SLIDES)) --force-device-scale-factor=2 --virtual-time-budget=6000 \
  --screenshot="$(cygpath -w "$WORK/all.png")" "$PAGE" 2>/dev/null
for ((i = 0; i < SLIDES; i++)); do
  "$FFMPEG" -y -loglevel error -i "$WORK/all.png" -vf "crop=$((W * 2)):$((H * 2)):0:$((i * H * 2))" "$OUT/$NAME-$((i + 1)).png"
done
rm -rf "$WORK"
ls -la "$OUT/$NAME"*
