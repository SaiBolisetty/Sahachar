#!/usr/bin/env bash
# Runs on the server itself; ship.sh starts it. Installs Docker once, unpacks the code into /opt/sahachar
# and starts the app, its database and HTTPS with the project's own compose file.
set -euo pipefail

ARCHIVE="$1"
APP=/opt/sahachar

# 1. Docker, from Docker's own Debian repository. Once.
if ! command -v docker >/dev/null 2>&1; then
  echo "Installing Docker..."
  sudo apt-get update -y
  sudo apt-get install -y ca-certificates curl
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -y
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

# 2. Swap space, once: 2 GB of memory is tight while the image builds.
if ! sudo swapon --show | grep -q /swapfile; then
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

# 3. The code. If the server already has settings, the secrets that must never change are kept from them.
sudo mkdir -p "$APP"
OLD=""
if sudo test -f "$APP/deploy/.env"; then
  OLD="$(mktemp)"
  sudo cp "$APP/deploy/.env" "$OLD"
fi
sudo tar xzf "$ARCHIVE" -C "$APP"
if ! sudo test -f "$APP/deploy/.env"; then
  [ -n "$OLD" ] && sudo cp "$OLD" "$APP/deploy/.env" || { echo "The archive has no deploy/.env. Run deploy/make_env.py first."; exit 1; }
fi

IP="$(curl -s -H 'Metadata-Flavor: Google' \
  http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip)"
sudo python3 - "$APP/deploy/.env" "${OLD:-}" "$IP" <<'PY'
import sys
from pathlib import Path

new_path, old_path, ip = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
KEEP = ("SHARE_SECRET", "VAPID_PRIVATE_KEY", "POSTGRES_PASSWORD", "APP_DB_PASSWORD", "MCP_SERVICE_TOKEN")

def values(text):
    out = {}
    for line in text.splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out

old = values(Path(old_path).read_text()) if old_path else {}
lines = []
for line in new_path.read_text().splitlines():
    key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
    if key in KEEP and old.get(key):
        line = f"{key}={old[key]}"                      # never changed once set: PINs, links and the database hang on them
    if key == "APP_DOMAIN" and line.split("=", 1)[1].strip() in ("", "auto"):
        line = f"APP_DOMAIN={ip.replace('.', '-')}.sslip.io"
    lines.append(line)
new_path.write_text("\n".join(lines) + "\n")
PY
[ -n "$OLD" ] && rm -f "$OLD"
sudo chmod 600 "$APP/deploy/.env"
DOMAIN="$(sudo grep '^APP_DOMAIN=' "$APP/deploy/.env" | cut -d= -f2)"

# 4. Build and start. The first build takes several minutes. The public demo starts too when
#    deploy/.env has DEMO_SITE=1 (its own database; see the `demo` service in the compose file).
cd "$APP"
PROFILE=""
if sudo grep -q '^DEMO_SITE=1' deploy/.env; then PROFILE="--profile demo"; fi
sudo docker compose -f deploy/docker-compose.yml --env-file deploy/.env $PROFILE up -d --build
rm -f "$ARCHIVE" ~/on_server.sh

# 5. Wait until the app answers through HTTPS. The certificate is fetched on the first start.
echo "Waiting for https://$DOMAIN ..."
for _ in $(seq 1 60); do
  if curl -skf --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/health" >/dev/null 2>&1; then
    echo
    echo "Sahachar is up: https://$DOMAIN"
    if [ -n "$PROFILE" ]; then
      for _ in $(seq 1 36); do
        if curl -skf --resolve "demo.$DOMAIN:443:127.0.0.1" "https://demo.$DOMAIN/health" >/dev/null 2>&1; then
          echo "The demo is up: https://demo.$DOMAIN"; break
        fi
        sleep 5
      done
    fi
    echo "The console stays private. See docs/DEPLOY.md, \"On Google Cloud\", for how to open it."
    exit 0
  fi
  sleep 5
done
echo "The app did not answer through HTTPS within five minutes. What it says:"
sudo docker compose -f deploy/docker-compose.yml --env-file deploy/.env ps
sudo docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs --tail 40 app caddy
exit 1
