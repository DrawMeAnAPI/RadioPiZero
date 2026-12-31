#!/usr/bin/env python3
"""One-time Spotify login for the radio. Run on the Pi:

    ~/radio/venv/bin/python ~/radio/spotify_login.py

It prints a URL: open it on your Mac, log in, and when the browser lands on a
page that doesn't load (http://127.0.0.1:8888/callback?code=...), copy that
whole address and paste it back here.
"""
import tomllib
from pathlib import Path

import spotipy
from spotipy.cache_handler import CacheFileHandler
from spotipy.oauth2 import SpotifyOAuth

BASE = Path(__file__).resolve().parent
SCOPE = "user-read-playback-state user-modify-playback-state"  # same as radiod.py
cfg = tomllib.loads((BASE / "config.toml").read_text())["spotify"]

if not cfg.get("client_id") or not cfg.get("client_secret"):
    raise SystemExit("Fill in client_id and client_secret in ~/radio/config.toml first.")

auth = SpotifyOAuth(
    client_id=cfg["client_id"],
    client_secret=cfg["client_secret"],
    redirect_uri=cfg["redirect_uri"],
    scope=SCOPE,
    cache_handler=CacheFileHandler(cache_path=str(BASE / ".spotify-token")),
    open_browser=False,
)
auth.get_access_token(as_dict=False)
sp = spotipy.Spotify(auth_manager=auth)

print("\n✅ Logged in. Spotify Connect devices visible right now:")
devices = sp.devices()["devices"]
for d in devices:
    print(f"  - {d['name']}{'  (active)' if d['is_active'] else ''}")
if not any(d["name"] == cfg.get("device_name") for d in devices):
    print(f"\n⚠️  '{cfg.get('device_name')}' is not in the list yet. Open Spotify on your phone,"
          " pick it under devices once, then run this script again to check.")
