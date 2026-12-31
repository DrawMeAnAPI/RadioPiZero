#!/usr/bin/env python3
"""radiod: internet radio + Spotify daemon for the Pi Zero radio.

Reads one-line text commands on a Unix socket ($XDG_RUNTIME_DIR/radio.sock):
  <station>        toggle a station (play it, or stop it if it's already playing)
  play <station>   play a station
  stop             stop everything
  vol <+N|-N|N>    change volume, in percent
  status           what's playing
  list             list stations
  next / prev      play the next / previous station
  toggle           stop, or resume the last station
  json             state as one line of JSON (for the screen)

The `radio` command is a thin client for this socket. The screen and buttons
(panel.py) use the same commands.
"""

import json
import logging
import os
import socket
import subprocess
import threading
import time
import tomllib
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG = tomllib.loads((BASE / "config.toml").read_text())
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
MPV_SOCK = RUNTIME / "radio-mpv.sock"
CTRL_SOCK = RUNTIME / "radio.sock"
TOKEN_CACHE = BASE / ".spotify-token"
SPOTIFY_SCOPE = "user-read-playback-state user-modify-playback-state"
WATCHDOG_INTERVAL = 10  # seconds

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("radiod")


class Mpv:
    """One idle mpv process, controlled through its JSON IPC socket."""

    def __init__(self):
        self.proc = None
        self._lock = threading.Lock()
        self._req = 0

    def ensure_running(self):
        if self.proc and self.proc.poll() is None:
            return
        if self.proc:
            log.warning("mpv exited (code %s), restarting", self.proc.returncode)
        MPV_SOCK.unlink(missing_ok=True)
        self.proc = subprocess.Popen([
            "mpv", "--idle=yes", "--no-video", "--no-terminal",
            f"--input-ipc-server={MPV_SOCK}",
            "--network-timeout=15",
        ])
        for _ in range(100):
            if MPV_SOCK.exists():
                return
            time.sleep(0.1)
        raise RuntimeError("mpv did not start (no IPC socket)")

    def command(self, *args):
        """Send a command to mpv and return its 'data' (None on mpv error)."""
        with self._lock:
            self.ensure_running()  # under the lock, so two threads can't both start mpv
            self._req += 1
            req = self._req
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(5)
                s.connect(str(MPV_SOCK))
                msg = {"command": list(args), "request_id": req}
                s.sendall(json.dumps(msg).encode() + b"\n")
                buf = b""
                while True:
                    chunk = s.recv(4096)
                    if not chunk:
                        raise ConnectionError("mpv closed the IPC connection")
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        reply = json.loads(line)
                        if reply.get("request_id") == req:  # skip async events
                            return reply.get("data") if reply.get("error") == "success" else None

    def play(self, url):
        self.command("loadfile", url, "replace")

    def stop(self):
        self.command("stop")

    def idle(self):
        return self.command("get_property", "idle-active") is True

    def title(self):
        """Now-playing text sent by the station inside the stream (ICY metadata), if any."""
        return self.command("get_property", "metadata/by-key/icy-title")


class Spotify:
    """Starts/pauses playback on the Pi's Spotify Connect device (librespot) via the Web API."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.enabled = bool(cfg.get("client_id"))
        self._sp = None

    def client(self):
        if not self.enabled:
            raise RuntimeError("Spotify is not configured (client_id empty in config.toml)")
        if self._sp is None:
            import spotipy  # imported lazily: slow on a Pi Zero, unused if Spotify is off
            from spotipy.cache_handler import CacheFileHandler
            from spotipy.oauth2 import SpotifyOAuth
            auth = SpotifyOAuth(
                client_id=self.cfg["client_id"],
                client_secret=self.cfg["client_secret"],
                redirect_uri=self.cfg["redirect_uri"],
                scope=SPOTIFY_SCOPE,
                cache_handler=CacheFileHandler(cache_path=str(TOKEN_CACHE)),
                open_browser=False,
            )
            if not auth.get_cached_token():
                raise RuntimeError("Spotify not logged in: run ~/radio/venv/bin/python ~/radio/spotify_login.py")
            self._sp = spotipy.Spotify(auth_manager=auth, requests_timeout=10)
        return self._sp

    def device_id(self):
        name = self.cfg.get("device_name", "RadioPiZero")
        for device in self.client().devices()["devices"]:
            if device["name"] == name:
                return device["id"]
        raise RuntimeError(f"Spotify device '{name}' not found: is librespot running and logged in?")

    def play(self, uri):
        self.client().start_playback(device_id=self.device_id(), context_uri=uri)

    def pause(self):
        """Pause Spotify, but only if it is playing on the Pi."""
        if not self.enabled:
            return
        try:
            pb = self.client().current_playback()
            if pb and pb.get("is_playing") and pb["device"]["name"] == self.cfg.get("device_name"):
                self.client().pause_playback(device_id=pb["device"]["id"])
        except Exception as e:
            log.warning("could not pause Spotify: %s", e)

    def now_playing(self):
        pb = self.client().current_playback()
        item = pb and pb.get("item")
        if not item:
            return None
        artists = ", ".join(a["name"] for a in item.get("artists", []))
        return f"{artists} – {item['name']}" if artists else item["name"]


def bluetooth_connected(mac):
    out = subprocess.run(["bluetoothctl", "info", mac],
                         capture_output=True, text=True, timeout=10).stdout
    return "Connected: yes" in out


def bluetooth_connect(mac):
    subprocess.run(["bluetoothctl", "connect", mac],
                   capture_output=True, text=True, timeout=30)


class Radio:
    def __init__(self):
        self.stations = CONFIG["stations"]
        self.speaker = CONFIG.get("speaker")
        self.autoplay = CONFIG.get("autoplay") or None
        self.mpv = Mpv()
        self.spotify = Spotify(CONFIG.get("spotify", {}))
        self.current = None  # key of the playing station, or None
        self.last = None  # key of the last station played, for next/prev/toggle
        self.lock = threading.RLock()
        self._speaker_ok = None
        self._volume = None  # percent, cached for the screen
        self._spotify_title = None  # cached for the screen (asking Spotify is slow)

    # --- actions -----------------------------------------------------------

    def play(self, key):
        st = self.stations[key]
        with self.lock:
            self.autoplay = None  # a manual choice beats a pending boot autoplay
            if "spotify" in st:
                self.spotify.play(st["spotify"])  # first, so a Spotify error leaves the radio playing
                self.mpv.stop()
            else:
                if self.current and "spotify" in self.stations[self.current]:
                    self.spotify.pause()
                self.mpv.play(st["url"])
            self.current = self.last = key
            self._spotify_title = None
        log.info("playing %s", st["name"])
        return f"▶ {st['name']}"

    def stop(self):
        with self.lock:
            self.autoplay = None
            self.mpv.stop()
            if self.current and "spotify" in self.stations[self.current]:
                self.spotify.pause()
            self.current = None
        log.info("stopped")
        return "■ stopped"

    def toggle(self, key):
        return self.stop() if self.current == key else self.play(key)

    def playable(self):
        """Station keys that next/prev go through (no Spotify if it isn't configured)."""
        return [k for k, st in self.stations.items() if "spotify" not in st or self.spotify.enabled]

    def resume_key(self):
        """The station to resume: last played, else the boot station, else the first one."""
        keys = self.playable()
        for key in (self.last, CONFIG.get("autoplay")):
            if key in keys:
                return key
        return keys[0]

    def step(self, offset):
        with self.lock:
            keys = self.playable()
            return self.play(keys[(keys.index(self.resume_key()) + offset) % len(keys)])

    def toggle_last(self):
        with self.lock:
            return self.stop() if self.current else self.play(self.resume_key())

    def refresh_volume(self):
        """Read the volume into the cache; returns wpctl's text ("Volume: 0.60")."""
        out = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        try:
            self._volume = round(float(out.split()[1]) * 100)
        except (IndexError, ValueError):
            self._volume = None
        return out

    def volume(self, arg):
        # "+5" -> "5%+", "-5" -> "5%-", "60" -> "60%"
        spec = f"{arg[1:]}%{arg[0]}" if arg[0] in "+-" else f"{arg}%"
        subprocess.run(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", spec], check=True)
        return self.refresh_volume()

    def status(self):
        if not self.current:
            return "■ stopped"
        st = self.stations[self.current]
        if "spotify" in st:
            title = self.spotify.now_playing()
        else:
            title = self.mpv.title()
        return f"▶ {st['name']}" + (f" — {title}" if title else "")

    def state(self):
        """State for the screen. Asked every second: only cached values and mpv, and no
        self.lock, which can be held for seconds during a Spotify call."""
        current = self.current
        keys = self.playable()
        key = current or self.resume_key()
        title = None
        if current and "spotify" in self.stations[current]:
            title = self._spotify_title
        elif current:
            try:
                title = self.mpv.title()
            except (OSError, RuntimeError) as e:
                log.warning("could not read the title: %s", e)
        return {
            "playing": current is not None,
            "station": self.stations[key]["name"],
            "index": keys.index(key) + 1 if key in keys else None,
            "count": len(keys),
            "title": title or None,
            "volume": self._volume,
            "speaker": self._speaker_ok if self.speaker else True,  # None = not checked yet
        }

    def handle(self, line):
        parts = line.split()
        if not parts:
            return self.status()
        cmd, args = parts[0].lower(), parts[1:]
        if cmd in self.stations:
            return self.toggle(cmd)
        if cmd == "play" and args and args[0] in self.stations:
            return self.play(args[0])
        if cmd == "stop":
            return self.stop()
        if cmd in ("vol", "volume") and args:
            return self.volume(args[0])
        if cmd in ("next", "prev"):
            return self.step(1 if cmd == "next" else -1)
        if cmd == "toggle":
            return self.toggle_last()
        if cmd == "json":
            return json.dumps(self.state(), ensure_ascii=False)
        if cmd == "status":
            return self.status()
        if cmd == "list":
            return "\n".join(f"{k:8} {v['name']}" for k, v in self.stations.items())
        return f"unknown command: {line}\ntry: list, status, stop, next, prev, toggle, vol +5, or a station key"

    # --- background --------------------------------------------------------

    def watchdog(self):
        """Every few seconds: keep the speaker connected, restart dropped streams, autoplay at boot."""
        while True:
            try:
                speaker_ok = True
                if self.speaker:
                    speaker_ok = bluetooth_connected(self.speaker)
                    if not speaker_ok:
                        if self._speaker_ok is not False:
                            log.info("speaker not connected, trying to connect")
                        self._speaker_ok = False  # now: connecting can take 30 s
                        bluetooth_connect(self.speaker)
                        speaker_ok = bluetooth_connected(self.speaker)
                    if speaker_ok and self._speaker_ok is not True:
                        log.info("speaker connected")
                    self._speaker_ok = speaker_ok

                with self.lock:
                    if speaker_ok and self.autoplay:
                        key, self.autoplay = self.autoplay, None
                        if key in self.stations:
                            self.play(key)
                        else:
                            log.warning("autoplay station '%s' not in config", key)

                with self.lock:
                    st = self.stations.get(self.current) if self.current else None
                    if st and "url" in st and self.mpv.idle():
                        log.warning("%s stream stopped, reloading", st["name"])
                        self.mpv.play(st["url"])

                self.refresh_volume()
                if st and "spotify" in st:
                    title = self.spotify.now_playing()
                    if self.stations.get(self.current) is st:  # not switched meanwhile
                        self._spotify_title = title
            except Exception:
                log.exception("watchdog error")
            time.sleep(WATCHDOG_INTERVAL)


def serve(radio):
    CTRL_SOCK.unlink(missing_ok=True)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(CTRL_SOCK))
    srv.listen()
    log.info("radiod ready: %s", ", ".join(radio.stations))
    while True:
        conn, _ = srv.accept()
        with conn:
            try:
                conn.settimeout(5)
                line = conn.recv(1024).decode().strip()
                reply = radio.handle(line)
            except Exception as e:
                log.exception("command failed")
                reply = f"error: {e}"
            try:
                conn.sendall((reply + "\n").encode())
            except OSError:
                pass


def main():
    radio = Radio()
    radio.mpv.ensure_running()
    threading.Thread(target=radio.watchdog, daemon=True).start()
    serve(radio)


if __name__ == "__main__":
    main()
