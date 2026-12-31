#!/bin/bash
# Installs the radio software on the Pi.  Run:  bash ~/radio/install.sh
set -euo pipefail
cd "$(dirname "$0")"

echo "== Python environment (spotipy for Spotify control)"
sudo apt install -y python3-venv
# --system-site-packages: lets us use apt's python3-evdev later for the keypad
python3 -m venv --system-site-packages venv
venv/bin/pip install --upgrade spotipy

echo "== Spotify Connect: librespot (installed by raspotify)"
if ! command -v librespot >/dev/null; then
    curl -sL https://dtcooper.github.io/raspotify/install.sh | sh
fi
# raspotify's own service is system-level and can't reach PipeWire (user-level).
# Disable it and run librespot as a user service instead (librespot.service).
sudo systemctl disable --now raspotify || true
librespot --backend '?' 2>&1 | grep -qi pulseaudio \
    || echo "WARNING: this librespot has no pulseaudio backend. Spotify won't play; tell Claude."

echo "== Services (start at boot)"
mkdir -p ~/.config/systemd/user
cp radiod.service librespot.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now librespot.service radiod.service

echo "== 'radio' command"
chmod +x radio radiod.py spotify_login.py
sudo ln -sf "$PWD/radio" /usr/local/bin/radio

echo
echo "Done. Try:  radio list   then   radio fip"
