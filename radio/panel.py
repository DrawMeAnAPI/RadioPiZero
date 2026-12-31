#!/usr/bin/env python3
"""panel: screen and buttons for the radio (Spotpear 1.54" Game LCD, ST7789V, 240x240).

Shows what radiod is playing and sends it commands through its socket:
  Left / Right   previous / next station
  Up / Down      volume (hold to repeat)
  A              play / stop

  panel.py          normal use (started by panel.service)
  panel.py --test   colour bars + name of each button pressed (stop panel.service first)
"""

import json
import logging
import os
import queue
import signal
import socket
import sys
import threading
import time
import tomllib
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).resolve().parent
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
CTRL_SOCK = RUNTIME / "radio.sock"
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
SIZE = 240

# Defaults; override any of them in a [screen] section of config.toml
SETTINGS = {
    "rotation": 270,  # 0, 90, 180 or 270
    "invert": True,  # set to false if the colours look like a photo negative
    "speed_mhz": 20,  # lower it if the picture is black or garbled (40 was too fast)
    "volume_step": 5,
}

# Wiring (BCM numbers), from the vendor's pinout
PIN_DC, PIN_RST = 22, 27
BUTTONS = {
    "up": 16, "down": 5, "left": 6, "right": 13, "press": 3,
    "a": 21, "b": 20, "x": 15, "y": 12,
    "start": 19, "select": 26, "tl": 14, "tr": 23,
}
HOLD_REPEAT = 0.35  # seconds between volume steps while a button is held

BLACK, WHITE, GREY, DARK = "#000000", "#ffffff", "#a0a0a0", "#303030"
ACCENT, WARN = "#ff4f8b", "#ffb000"

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("panel")


# --- hardware --------------------------------------------------------------

class Display:
    """Minimal ST7789V driver over SPI0 / CE0."""

    def __init__(self, settings):
        import spidev  # imported here so the drawing code also runs off the Pi
        from gpiozero import OutputDevice
        self.rotation = settings["rotation"]
        self.dc = OutputDevice(PIN_DC)
        self.rst = OutputDevice(PIN_RST, initial_value=True)
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.mode = 0
        self.spi.max_speed_hz = int(settings["speed_mhz"] * 1_000_000)

        self.rst.off()
        time.sleep(0.02)
        self.rst.on()
        time.sleep(0.15)
        self.command(0x11)  # sleep out
        time.sleep(0.12)
        self.command(0x36, b"\x00")  # memory order: RGB, no rotation (done in Pillow)
        self.command(0x3A, b"\x66")  # 18-bit colour: takes Pillow's RGB bytes as they are
        self.command(0x21 if settings["invert"] else 0x20)
        self.command(0x13)  # normal display mode
        self.show(Image.new("RGB", (SIZE, SIZE)))  # clear before switching on
        self.command(0x29)  # display on

    def command(self, cmd, data=b""):
        self.dc.off()
        self.spi.writebytes([cmd])
        if data:
            self.dc.on()
            self.spi.writebytes2(data)

    def show(self, image):
        if self.rotation:
            image = image.rotate(self.rotation)
        window = bytes([0, 0, 0, SIZE - 1])
        self.command(0x2A, window)
        self.command(0x2B, window)
        self.command(0x2C, image.tobytes())


def make_button(name, **kwargs):
    from gpiozero import Button
    return Button(BUTTONS[name], pull_up=True, bounce_time=0.03, **kwargs)


# --- radiod ----------------------------------------------------------------

def ask(command, timeout):
    """Send one command to radiod and return its reply."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect(str(CTRL_SOCK))
        s.sendall(command.encode() + b"\n")
        reply = b""
        while chunk := s.recv(4096):
            reply += chunk
    return reply.decode().strip()


# --- drawing ---------------------------------------------------------------

_fonts = {}


def font(size, bold=False):
    if (size, bold) not in _fonts:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        _fonts[size, bold] = ImageFont.truetype(str(FONT_DIR / name), size)
    return _fonts[size, bold]


def wrap(text, fnt, width, max_lines):
    """Split text into lines that fit; cuts long words and ends with … if it doesn't all fit."""
    lines, line = [], ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if fnt.getlength(candidate) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
        while fnt.getlength(word) > width:
            n = len(word)
            while fnt.getlength(word[:n]) > width:
                n -= 1
            lines.append(word[:n])
            word = word[n:]
        line = word
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and fnt.getlength(last + "…") > width:
            last = last[:-1]
        lines = lines[:max_lines - 1] + [last.rstrip() + "…"]
    return lines


def render(state, notice=None):
    """Draw the screen. state: radiod's json reply, or None if radiod isn't answering."""
    img = Image.new("RGB", (SIZE, SIZE), BLACK)
    d = ImageDraw.Draw(img)
    if state is None:
        d.text((SIZE // 2, SIZE // 2), "Radio starting…", font=font(20), fill=GREY, anchor="mm")
        return img

    # Top line: play/stop symbol, position in the station list
    if state["playing"]:
        d.polygon([(12, 12), (12, 30), (28, 21)], fill=ACCENT)
    else:
        d.rectangle([12, 13, 27, 28], fill=GREY)
    if state["index"]:
        d.text((SIZE - 12, 21), f"{state['index']}/{state['count']}", font=font(16), fill=GREY, anchor="rm")

    # Station name: the biggest size that fits on one line, else two smaller lines
    width = SIZE - 24
    name = state["station"]
    size = next((s for s in (44, 38, 32, 28) if font(s, True).getlength(name) <= width), 24)
    y = 46
    for line in wrap(name, font(size, True), width, 2):
        d.text((12, y), line, font=font(size, True), fill=WHITE if state["playing"] else GREY)
        y += size + 6

    # Below it: a warning if there is one, else the track title
    if notice:
        text, colour = notice, WARN
    elif state["speaker"] is False:
        text, colour = "Speaker disconnected", WARN
    elif not state["playing"]:
        text, colour = "Stopped", GREY
    else:
        text, colour = state["title"] or "", WHITE
    y += 8
    for line in wrap(text, font(18), width, (196 - y) // 24):
        d.text((12, y), line, font=font(18), fill=colour)
        y += 24

    # Volume bar
    volume = state["volume"]
    if volume is not None:
        d.rounded_rectangle([12, 212, 180, 222], 5, fill=DARK)
        if volume > 0:
            d.rounded_rectangle([12, 212, 12 + max(10, 168 * min(volume, 100) // 100), 222], 5, fill=ACCENT)
        d.text((SIZE - 12, 217), f"{volume}%", font=font(16), fill=WHITE, anchor="rm")
    return img


def render_test(name):
    img = Image.new("RGB", (SIZE, SIZE), BLACK)
    d = ImageDraw.Draw(img)
    for i, colour in enumerate(("red", "lime", "blue", "white")):
        d.rectangle([i * 60, 40, i * 60 + 59, 119], fill=colour)
        d.text((i * 60 + 30, 80), "RGBW"[i], font=font(24, True), fill=BLACK, anchor="mm")
    d.text((SIZE // 2, 20), "▲ TOP", font=font(18), fill=WHITE, anchor="mm")
    d.text((SIZE // 2, 175), name, font=font(32, True), fill=WHITE, anchor="mm")
    d.rectangle([0, 0, SIZE - 1, SIZE - 1], outline=GREY)
    return img


# --- main loops ------------------------------------------------------------

class Panel:
    def __init__(self, display, settings):
        self.display = display
        self.settings = settings
        self.commands = queue.Queue()
        self.wake = threading.Event()  # set after a command, to redraw at once
        self.notice = None  # (text, time it expires)

    def bind(self):
        step = self.settings["volume_step"]
        self.buttons = []
        for name, command in (("left", "prev"), ("right", "next"), ("a", "toggle")):
            button = make_button(name)
            button.when_pressed = lambda c=command: self.commands.put(c)
            self.buttons.append(button)
        for name, command in (("up", f"vol +{step}"), ("down", f"vol -{step}")):
            button = make_button(name, hold_time=HOLD_REPEAT, hold_repeat=True)
            button.when_pressed = lambda c=command: self.commands.put(c)
            button.when_held = lambda c=command: self.repeat(c)
            self.buttons.append(button)

    def repeat(self, command):
        if self.commands.empty():  # don't pile up steps if radiod is slow
            self.commands.put(command)

    def worker(self):
        """Sends button commands to radiod one at a time."""
        while True:
            command = self.commands.get()
            try:
                reply = ask(command, timeout=30)
                if reply.startswith("error"):
                    log.warning("%s: %s", command, reply)
                    self.notice = (reply, time.monotonic() + 4)
            except OSError as e:
                log.warning("%s: radiod not answering (%s)", command, e)
            self.wake.set()

    def run(self):
        threading.Thread(target=self.worker, daemon=True).start()
        self.bind()
        shown = None
        while True:
            self.wake.clear()
            try:
                state = json.loads(ask("json", timeout=10))
            except (OSError, ValueError):
                state = None
            if self.notice and time.monotonic() > self.notice[1]:
                self.notice = None
            wanted = (state, self.notice and self.notice[0])
            if wanted != shown:
                self.display.show(render(*wanted))
                shown = wanted
            self.wake.wait(1)


def run_test(display):
    presses = queue.Queue()
    buttons = []
    for name in BUTTONS:
        button = make_button(name)
        button.when_pressed = lambda n=name: presses.put(n)
        buttons.append(button)
    display.show(render_test("press…"))
    print("Press each button (Ctrl+C to quit)", flush=True)
    while True:
        name = presses.get()
        print(f"{name:7} GPIO {BUTTONS[name]}", flush=True)
        display.show(render_test(name.upper()))


def main():
    config = tomllib.loads((BASE / "config.toml").read_text())
    settings = SETTINGS | config.get("screen", {})
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    display = Display(settings)
    try:
        if "--test" in sys.argv[1:]:
            run_test(display)
        else:
            Panel(display, settings).run()
    except KeyboardInterrupt:
        pass
    finally:
        display.show(Image.new("RGB", (SIZE, SIZE)))  # don't leave a stale picture


if __name__ == "__main__":
    main()
