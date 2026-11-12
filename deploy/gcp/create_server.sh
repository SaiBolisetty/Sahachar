#!/usr/bin/env bash
# Makes the server, once. Run it yourself in Google Cloud Shell, from the unpacked folder:
#
#   bash deploy/gcp/create_server.sh
#
# It turns on Compute Engine, reserves a fixed address, opens only the web ports (80 and 443) and makes
# one small Debian server in Mumbai. Running it again changes nothing that already exists.
# Cost from the trial credit: about $15 a month for the server, plus a few dollars for its disk and address.
set -euo pipefail

NAME="${NAME:-sahachar}"
REGION="${REGION:-asia-south1}"          # Mumbai: the data stays in India
ZONE="${ZONE:-asia-south1-a}"
MACHINE="${MACHINE:-e2-small}"           # 2 GB of memory: enough for the app, its database and HTTPS
DISK_GB="${DISK_GB:-30}"

PROJECT="$(gcloud config get-value project 2>/dev/null || true)"
if [ -z "$PROJECT" ]; then
  echo "No project is chosen. Run: gcloud config set project YOUR_PROJECT_ID"; exit 1
fi
echo "Project $PROJECT, zone $ZONE, machine $MACHINE, disk ${DISK_GB} GB."

gcloud services enable compute.googleapis.com

# Some organisations switch off the default network. Then make one, with SSH open so Cloud Shell can reach the server.
if ! gcloud compute networks describe default >/dev/null 2>&1; then
  gcloud compute networks create default --subnet-mode=auto
  gcloud compute firewall-rules create default-allow-ssh --network default --direction INGRESS \
    --allow tcp:22 --source-ranges 0.0.0.0/0
fi

if ! gcloud compute addresses describe "$NAME-ip" --region "$REGION" >/dev/null 2>&1; then
  gcloud compute addresses create "$NAME-ip" --region "$REGION"
fi
IP="$(gcloud compute addresses describe "$NAME-ip" --region "$REGION" --format='value(address)')"

if ! gcloud compute firewall-rules describe "$NAME-web" >/dev/null 2>&1; then
  gcloud compute firewall-rules create "$NAME-web" --network default --direction INGRESS \
    --allow tcp:80,tcp:443 --target-tags "$NAME-web" --source-ranges 0.0.0.0/0
fi

if ! gcloud compute instances describe "$NAME" --zone "$ZONE" >/dev/null 2>&1; then
  gcloud compute instances create "$NAME" --zone "$ZONE" --machine-type "$MACHINE" \
    --image-family debian-12 --image-project debian-cloud \
    --boot-disk-size "${DISK_GB}GB" --boot-disk-type pd-balanced \
    --address "$IP" --tags "$NAME-web"
fi

echo
echo "The server is made. Its address: $IP"
echo "Without a domain of your own, the app will be at https://${IP//./-}.sslip.io"
echo "Next: bash deploy/gcp/ship.sh"
