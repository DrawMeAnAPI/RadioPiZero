# Pi Zero 2 W radio: setup commands

Working setup as of 11 Dec 2026: Raspberry Pi OS Lite (64-bit), PipeWire, JBL Flip 5, FIP stream.

## 1. Flash the SD card (Mac, Raspberry Pi Imager)

- Device: Raspberry Pi Zero 2 W
- OS: Raspberry Pi OS (other) → Raspberry Pi OS Lite (64-bit)
- Settings: hostname `RadioPiZero`, user `pierre`, WiFi (2.4 GHz only!), country TH, SSH enabled

If SSH is refused after boot, enable it from the Mac (SD card plugged in):

```bash
# Create an empty "ssh" file on the boot partition → enables SSH at next boot
touch /Volumes/bootfs/ssh
```

## 2. Connect from the Mac

```bash
ssh pierre@RadioPiZero.local
```

## 3. Update + install audio software

```bash
# Update the system
sudo apt update && sudo apt full-upgrade -y

# PipeWire audio + Bluetooth audio support + mpv player
sudo apt install -y pipewire pipewire-pulse wireplumber libspa-0.2-bluetooth mpv

# Keep the user's audio services running without an active login session
sudo loginctl enable-linger pierre

sudo reboot
```

## 4. Bluetooth fixes (needed on this Pi)

```bash
# Bluetooth was soft-blocked → "power on" failed
sudo rfkill list
sudo rfkill unblock bluetooth
sudo systemctl restart bluetooth

# Force classic Bluetooth only (JBL kept trying BLE → "le-connection-abort-by-local")
sudo sed -i 's/^#\?ControllerMode.*/ControllerMode = bredr/' /etc/bluetooth/main.conf
grep ControllerMode /etc/bluetooth/main.conf   # should print: ControllerMode = bredr
sudo systemctl restart bluetooth

# Check the audio stack is running (should say "active (running)")
systemctl --user status wireplumber --no-pager
# If not:
systemctl --user enable --now pipewire pipewire-pulse wireplumber
```

## 5. Pair the JBL Flip 5

Put the speaker in pairing mode (hold the Bluetooth button until it blinks).

```bash
# If a previous pairing attempt failed, remove it first
bluetoothctl remove B8:F6:53:E5:B3:28

bluetoothctl
```

Inside bluetoothctl:

```
power on
agent on
default-agent
scan on
# wait for "JBL-FlipPete5"
scan off
pair B8:F6:53:E5:B3:28
# WAIT for "Pairing successful" before the next command
trust B8:F6:53:E5:B3:28      # makes reconnection automatic
connect B8:F6:53:E5:B3:28    # expect "Connection successful"
exit
```

## 6. Set the speaker as default output

```bash
# List audio devices; the default output has a * in front
wpctl status

# Set the JBL as default (80 = its number under "Sinks"; may differ after re-pairing)
wpctl set-default 80

# Volume: 0.6 = 60%
wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.6
```

## 7. Play FIP

```bash
# FIP high quality (AAC)
mpv --no-video https://icecast.radiofrance.fr/fip-hifi.aac

# Lighter MP3 stream if the audio stutters
mpv --no-video https://icecast.radiofrance.fr/fip-midfi.mp3

# Ctrl+C to stop
```

## 8. Reconnect the speaker manually (e.g. after a reboot)

```bash
bluetoothctl connect B8:F6:53:E5:B3:28
```

## 9. Shut down safely (until read-only mode is enabled)

```bash
sudo poweroff
# Wait until the green LED is off for good, then unplug
```

---

# Part 2: radio software

Files in `~/radio/` on the Pi:

| File | Role |
|---|---|
| `config.toml` | Stations, speaker, autoplay, Spotify keys |
| `radiod.py` | Background service: plays streams (mpv), keeps the speaker connected, restarts dropped streams, controls Spotify |
| `panel.py` | Screen and buttons |
| `radio` | Command to control it (`radio fip`, `radio stop`…) |
| `spotify_login.py` | One-time Spotify login |
| `radiod.service`, `librespot.service`, `panel.service` | Start everything at boot |
| `install.sh` | Installs all of the above |

## 10. Copy the files to the Pi and install

On the Mac:

```bash
# Copy the bundle to the Pi's home folder
scp ~/Downloads/radio.tar.gz pierre@RadioPiZero.local:~
```

On the Pi:

```bash
# Unpack into ~/radio and install (~10 min)
tar xzf radio.tar.gz
bash ~/radio/install.sh
```

## 11. Use it

```bash
radio list        # stations and their keys: fip, rtl2, nova, ici, spotify
radio fip         # play FIP (same command again = stop)
radio nova        # switch to Radio Nova
radio status      # what's playing (+ track title when the station sends it)
radio vol +10     # volume up 10% (also: vol -10, vol 60)
radio stop        # stop everything
radio next        # next station (also: prev)
radio toggle      # stop, or resume the last station
```

Logs and service control:

```bash
journalctl --user -u radiod -f          # live log (Ctrl+C to quit)
systemctl --user restart radiod         # after editing config.toml
systemctl --user status radiod librespot
```

## 12. Spotify (needs Premium)

1. On the Mac, go to https://developer.spotify.com/dashboard → **Create app**
   - Redirect URI: `http://127.0.0.1:8888/callback`
   - API: **Web API**
   - Copy the **Client ID** and **Client secret**
2. Put them in the config:
   ```bash
   nano ~/radio/config.toml      # fill client_id and client_secret, Ctrl+O Enter Ctrl+X to save
   ```
3. On your phone (same WiFi): Spotify app → devices icon → pick **RadioPiZero** and play anything.
   This logs the Pi into your account once; it stays logged in after that.
4. Log the radio into the Spotify API:
   ```bash
   ~/radio/venv/bin/python ~/radio/spotify_login.py
   ```
   Open the URL it prints on the Mac, log in, and when the browser lands on a page that
   doesn't load (`http://127.0.0.1:8888/callback?code=...`), copy that whole address and paste it into the Pi.
5. Restart and test:
   ```bash
   systemctl --user restart radiod
   radio spotify
   ```

## 13. Boot test

```bash
sudo reboot
# ~1 min later FIP should start by itself (autoplay = "fip" in config.toml)
```

## 14. Read-only mode (last step: then you can just cut the power)

```bash
sudo raspi-config
# Performance Options → Overlay File System → Yes
# (also say Yes to making the boot partition read-only) → reboot
```

To change anything later (stations, Spotify login, updates): same menu → **No** → reboot,
make the changes, then turn it back on.

---

# Part 3: screen and buttons

Board: Spotpear 1.54" Game LCD (ST7789V, 240x240), [vendor page](https://spotpear.com/index.php/index/study/detail/id/65.html).
Don't install the vendor's drivers or images: `panel.py` drives the screen directly.

| Button | Action |
|---|---|
| Left / Right | Previous / next station |
| Up / Down | Volume (hold to repeat) |
| A | Play / stop |

## 15. Install

1. If read-only mode is on, turn it off first (section 14).
2. `sudo poweroff`, unplug, fit the board on the 40-pin header (check that pin 1 lines up), plug back in.
3. On the Mac, from the repo folder. **Don't copy `config.toml`**: it would erase the Spotify keys saved on the Pi.
   ```bash
   scp radio/{radiod.py,panel.py,panel.service,install.sh} pierre@RadioPiZero.local:radio/
   # Write the files to the SD card now: unplugging too early leaves them full of zeros
   ssh pierre@RadioPiZero.local sync
   # Compare the checksums: both lists must match
   (cd radio && md5 -r radiod.py panel.py panel.service install.sh)
   ssh pierre@RadioPiZero.local 'cd radio && md5sum radiod.py panel.py panel.service install.sh'
   ```
4. On the Pi:
   ```bash
   bash ~/radio/install.sh
   sudo reboot
   ```

## 16. Test the screen and buttons

```bash
systemctl --user stop panel
~/radio/venv/bin/python ~/radio/panel.py --test    # press each button, Ctrl+C to quit
systemctl --user start panel
```

If something looks wrong, add this section to `~/radio/config.toml`, change the value, then
`systemctl --user restart panel`:

```toml
[screen]
rotation = 270     # 0, 90, 180 or 270
invert = true      # false if the colours look like a photo negative
speed_mhz = 20     # try 10 if the picture is black or garbled
volume_step = 5
```

Log: `journalctl --user -u panel -f`

**"source code cannot contain null bytes"**: the file was damaged on the SD card, usually because
the power was cut just after copying. Redo steps 3 and 4 of section 15, and always
`sudo poweroff` before unplugging.

## Pinout (BCM numbers)

| Function | GPIO | Function | GPIO |
|---|---|---|---|
| LCD CS / SCK / MOSI | 8 / 11 / 10 | Up / Down | 16 / 5 |
| LCD DC / RST | 22 / 27 | Left / Right | 6 / 13 |
| Touch CS / IRQ / MISO (unused) | 7 / 17 / 9 | A / B / X / Y | 21 / 20 / 15 / 12 |
| Joystick press | 3 | Start / Select | 19 / 26 |
| | | TL / TR | 14 / 23 |
