#!/usr/bin/env bash
# Sends the code and settings to the server and starts it. Run it yourself in Cloud Shell, from the
# unpacked folder, the first time and after every update:
#
#   bash deploy/gcp/ship.sh                       # sends ~/sahachar-deploy.tar.gz
#   bash deploy/gcp/ship.sh path/to/archive.tar.gz
#
# The archive comes from `python deploy/gcp/pack.py` on your own computer, uploaded to Cloud Shell.
set -euo pipefail

NAME="${NAME:-sahachar}"
ZONE="${ZONE:-asia-south1-a}"
ARCHIVE="${1:-$HOME/sahachar-deploy.tar.gz}"
HERE="$(cd "$(dirname "$0")" && pwd)"

if [ ! -f "$ARCHIVE" ]; then
  echo "No archive at $ARCHIVE. Upload sahachar-deploy.tar.gz to Cloud Shell first."; exit 1
fi

gcloud compute scp "$ARCHIVE" "$HERE/on_server.sh" "$NAME:~/" --zone "$ZONE"
gcloud compute ssh "$NAME" --zone "$ZONE" --command "bash ~/on_server.sh ~/$(basename "$ARCHIVE")"
