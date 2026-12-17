#!/usr/bin/env bash
# One-time setup on a free always-on Ubuntu VM (Oracle Cloud Always Free or
# Google Cloud e2-micro). Run it from inside the release-watch folder:
#   bash deploy/setup-vm.sh
set -euo pipefail
cd "$(dirname "$0")/.."
DIR="$(pwd)"

sudo apt-get update -y
sudo apt-get install -y python3 python3-venv git
# A browser needs memory: add 2 GB of swap on small (1 GB) machines.
if [ "$(free -m | awk '/Mem:/{print $2}')" -lt 2000 ] && [ ! -f /swapfile ]; then
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
  sudo mkswap /swapfile && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
fi

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
sudo .venv/bin/playwright install-deps chromium
.venv/bin/playwright install chromium

[ -f .env ] || { cp .env.example .env; echo ">>> Now edit $DIR/.env (nano .env), then run this script again."; exit 0; }

.venv/bin/python watcher.py --test-discord

sed -e "s#__DIR__#$DIR#g" -e "s#__USER__#$(whoami)#g" deploy/doomsday-watch.service \
  | sudo tee /etc/systemd/system/doomsday-watch.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now doomsday-watch
echo "Running. Logs: journalctl -u doomsday-watch -f"
