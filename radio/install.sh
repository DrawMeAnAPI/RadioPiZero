#!/bin/bash
# Installs the radio software on the Pi.  Run:  bash ~/radio/install.sh
set -euo pipefail
cd "$(dirname "$0")"

# If the power was cut just after copying, files can be the right size but full of zeros
for f in radio *.py *.service config.toml; do
    if [ "$(tr -dc '\000' < "$f" | wc -c)" -ne 0 ]; then
        echo "ERROR: $f is damaged (null bytes). Copy it to the Pi again, run 'sync', then retry." >&2
        exit 1
    fi
done

echo "== Python environment (spotipy for Spotify control)"
sudo apt install -y python3-venv
# --system-site-packages: lets panel.py use apt's Pillow, spidev and gpiozero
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

echo "== Screen and buttons (Spotpear 1.54 inch Game LCD)"
sudo apt install -y python3-pil python3-spidev python3-gpiozero python3-lgpio fonts-dejavu-core
sudo raspi-config nonint do_spi 0          # SPI on (0 = enable): the screen
sudo raspi-config nonint do_i2c 1          # I2C off: GPIO 3 is the joystick press
sudo raspi-config nonint do_serial_cons 1  # serial off: GPIO 14/15 are buttons TL and X
sudo raspi-config nonint do_serial_hw 1
sudo usermod -aG spi,gpio "$USER"

echo "== Services (start at boot)"
mkdir -p ~/.config/systemd/user
cp radiod.service librespot.service panel.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now librespot.service radiod.service
systemctl --user restart radiod.service  # pick up a new version of radiod.py
systemctl --user enable panel.service     # starts after the reboot, once SPI is on

echo "== 'radio' command"
chmod +x radio radiod.py panel.py spotify_login.py
sudo ln -sf "$PWD/radio" /usr/local/bin/radio

sync  # write everything to the SD card now, in case the power is cut

echo
echo "Done. Try:  radio list   then   radio fip"
echo "For the screen and buttons, reboot now:  sudo reboot"
