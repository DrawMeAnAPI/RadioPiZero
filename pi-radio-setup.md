# Pi Zero 2 W radio: setup commands



## 1. Flash the SD card (Mac, Raspberry Pi Imager)

Device: 	Raspberry Pi Zero 2 W
OS: 		Raspberry Pi OS Lite (64-bit)
Username:	pierre
Hostname:	RadioPiZero

- Flash SD cards w Raspberry Pi Imager: WiFi is 2.4 GHz only !! + SSH enabled

If SSH is refused after boot, enable it from the Mac:

```bash
# Create an empty "ssh" file on the boot partition → enables SSH at next boot
touch /Volumes/bootfs/ssh
```

## 2. Connect via SSH from the Mac

```bash
ssh pierre@RadioPiZero.local
```

## 3. Update + install audio software

```bash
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

## 5. Pair the Bluetooth Speaker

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
# wait for "Bluetooth Speaker"
scan off
pair B8:F6:53:E5:B3:28
# WAIT for "Pairing successful" before the next command
trust B8:F6:53:E5:B3:28      	# makes reconnection automatic
connect B8:F6:53:E5:B3:28    	# expect "Connection successful"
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
