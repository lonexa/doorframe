"""A house that doesn't exist: drawn photos, drawn cameras, and a stand-in for Frigate that speaks its protocol.

The demo runs the real program against it, and so do the tests. Nothing here is used otherwise."""

from __future__ import annotations

import io
import json
import math
import random
import socket
import struct
import threading
import time
from datetime import datetime, timedelta
from functools import cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image, ImageDraw, ImageFilter

from .ws import accept_key

Colour = tuple[int, int, int]


def mix(a: Colour, b: Colour, t: float) -> Colour:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b, strict=True))


def gradient(size: tuple[int, int], *stops: Colour) -> Image.Image:
    strip = Image.new("RGB", (1, len(stops)))
    strip.putdata(stops)
    return strip.resize(size, Image.Resampling.BICUBIC)


# ---------------------------------------------------------------- photos
def ridge(rng: random.Random, width: int, rough: float) -> list[float]:
    """A mountain line from -1 to 1, by midpoint displacement."""
    line, step = [rng.uniform(-1, 1) for _ in range(4)], 1.0
    while len(line) < width:
        step *= rough
        line = [v for a, b in zip(line, line[1:], strict=False) for v in (a, (a + b) / 2 + rng.uniform(-step, step))] + [line[-1]]
    top = max(abs(v) for v in line)
    return [v / top for v in line[:width]]


SCENES = [   # seed, sky from top to horizon, far hills, near hills, sun (x, y, radius, colour), layers, water?
    (4, [(38, 52, 92), (142, 116, 150), (250, 178, 138)], (196, 142, 146), (32, 34, 56), (0.68, 0.5, 60, (255, 232, 190)), 6, False),
    (11, [(92, 150, 186), (170, 205, 214), (240, 232, 208)], (160, 188, 190), (26, 62, 56), (0.25, 0.22, 46, (255, 250, 228)), 7, False),
    (23, [(12, 16, 40), (34, 48, 92), (96, 98, 140)], (62, 70, 112), (8, 12, 26), (0.72, 0.2, 40, (238, 238, 224)), 4, True),
    (31, [(224, 122, 84), (246, 178, 108), (254, 224, 164)], (222, 146, 104), (84, 36, 38), (0.4, 0.46, 86, (255, 244, 206)), 5, True),
    (47, [(178, 192, 196), (206, 214, 212), (230, 232, 224)], (192, 204, 202), (40, 58, 60), (0.5, 0.3, 50, (246, 246, 240)), 8, False),
]


def landscape(scene, size: tuple[int, int] = (1920, 1080)) -> Image.Image:
    seed, sky, far, near, (sx, sy, radius, glow), layers, water = scene
    rng = random.Random(seed)
    w, h = size
    image = gradient(size, *sky)
    halo = Image.new("L", size, 0)
    cx, cy = sx * w, sy * h
    ImageDraw.Draw(halo).ellipse((cx - radius * 3, cy - radius * 3, cx + radius * 3, cy + radius * 3), fill=150)
    halo = halo.resize((w // 8, h // 8)).filter(ImageFilter.GaussianBlur(radius / 7)).resize(size, Image.Resampling.BICUBIC)
    image.paste(glow, mask=halo)
    draw = ImageDraw.Draw(image)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=glow)
    shore = 0.7 if water else 1.0
    for n in range(layers):
        t = n / (layers - 1)
        level = h * (0.5 + (shore - 0.56) * t ** 1.3)
        heights = ridge(rng, w, 0.46 + 0.05 * t)
        reach = h * (0.13 - 0.05 * t)
        colour = mix(far, near, t)
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).polygon([(0, h), *((x, level - reach * v) for x, v in enumerate(heights)), (w, h)], fill=255)
        image.paste(gradient(size, colour, colour, mix(colour, far, 0.35 * (1 - t))), mask=mask)
    if water:
        line = round(h * shore)
        mirror = image.crop((0, line - (h - line), w, line)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        mirror = mirror.resize((w // 6, h - line)).filter(ImageFilter.GaussianBlur(2)).resize((w, h - line))
        image.paste(Image.blend(mirror, Image.new("RGB", mirror.size, near), 0.28), (0, line))
        draw = ImageDraw.Draw(image)
        for _ in range(130):
            y = line + (h - line) * rng.random() ** 1.5
            reach = 14 + 90 * (y - line) / (h - line)
            x = rng.gauss(cx, 40 + (y - line) * 0.45)
            draw.line((x - reach, y, x + reach, y), fill=mix(glow, sky[-1], rng.random()), width=2)
    grain = Image.effect_noise(size, 14).convert("RGB")
    return Image.blend(image, grain, 0.045)


def write_photos(folder: Path) -> None:
    day = datetime(2025, 3, 14)
    for n, scene in enumerate(SCENES):
        exif = Image.Exif()
        exif.get_ifd(0x8769)[36867] = f"{day + timedelta(days=71 * n):%Y:%m:%d %H:%M:%S}"
        size = (900, 1200) if n == 1 else (1920, 1080)
        landscape(scene, size).save(folder / f"landscape-{n + 1}.jpg", quality=88, exif=exif)


# ---------------------------------------------------------------- cameras
W, H = 960, 540


class Pen:
    """Draws at three times the size and shrinks, which is the simplest way to smooth edges with Pillow."""

    def __init__(self, image: Image.Image):
        self.image = image.resize((W * 3, H * 3))
        self.draw = ImageDraw.Draw(self.image)

    def done(self) -> Image.Image:
        return self.image.resize((W, H), Image.Resampling.LANCZOS)

    def poly(self, colour, *points):
        self.draw.polygon([(x * 3, y * 3) for x, y in points], fill=colour)

    def box(self, colour, x0, y0, x1, y1, r=0):
        self.draw.rounded_rectangle((x0 * 3, y0 * 3, x1 * 3, y1 * 3), radius=r * 3, fill=colour)

    def oval(self, colour, x0, y0, x1, y1):
        self.draw.ellipse((x0 * 3, y0 * 3, x1 * 3, y1 * 3), fill=colour)

    def line(self, colour, width, *points):
        self.draw.line([(x * 3, y * 3) for x, y in points], fill=colour, width=round(width * 3), joint="curve")
        for x, y in points:
            self.oval(colour, x - width / 2, y - width / 2, x + width / 2, y + width / 2)


def bush(pen: Pen, rng: random.Random, x: float, y: float, size: float, dark: Colour, light: Colour) -> None:
    for n in range(26):
        a, d = rng.uniform(0, math.tau), size * rng.random() ** 0.6
        r = size * rng.uniform(0.16, 0.34)
        cx, cy = x + math.cos(a) * d, y + math.sin(a) * d * 0.62
        pen.oval(mix(dark, light, n / 26 * rng.uniform(0.5, 1)), cx - r, cy - r, cx + r, cy + r)


@cache
def background(camera: str) -> Image.Image:
    rng = random.Random(camera)
    if camera == "front_door":
        pen = Pen(gradient((W, H), (112, 132, 158), (214, 190, 172), (222, 200, 176)))
        for x, width, top, wall in ((-20, 190, 116, (150, 128, 118)), (196, 170, 96, (176, 158, 140)), (600, 180, 108, (138, 140, 148)), (806, 190, 90, (166, 140, 126))):
            pen.box(wall, x, top, x + width, 232)
            pen.poly(mix(wall, (52, 44, 50), 0.6), (x - 12, top), (x + width / 2, top - 54), (x + width + 12, top))
            for wx in (0.18, 0.6):
                pen.box((252, 222, 150), x + width * wx, top + 34, x + width * wx + 32, top + 74, 2)
        pen.box((98, 100, 106), 0, 214, W, 256)            # street
        pen.box((172, 168, 160), 0, 250, W, 262)           # kerb
        pen.poly((108, 128, 82), (0, 262), (W, 262), (W, H), (0, H))
        pen.poly((188, 178, 164), (452, 262), (508, 262), (700, H), (250, H))
        for n in range(1, 8):
            y = 262 + (H - 262) * (n / 8) ** 1.6
            half = 28 + (y - 262) * 0.71
            pen.line((160, 150, 138), 1.6, (480 - half, y), (478 + half, y))
        for x, y, size in ((90, 330, 70), (210, 292, 34), (770, 296, 38), (880, 346, 84)):
            bush(pen, rng, x, y, size, (48, 68, 46), (112, 140, 86))
        pen.box((86, 66, 54), 0, 0, W, 26)                 # porch beam and posts
        pen.box((226, 218, 204), 26, 0, 62, H)
        pen.box((226, 218, 204), W - 62, 0, W - 26, H)
        pen.poly((134, 104, 82), (0, 492), (W, 492), (W, H), (0, H))
        for x in range(-40, W + 60, 58):
            pen.line((112, 86, 68), 1.4, (480 + (x - 480) * 0.93, 492), (x, H))
    elif camera == "driveway":
        pen = Pen(gradient((W, H), (124, 142, 164), (206, 192, 180), (206, 192, 180)))
        for x in range(-30, W, 74):
            bush(pen, rng, x + 30, 190, 60, (52, 70, 56), (102, 126, 92))
        pen.box((176, 170, 160), 0, 226, W, 240)
        pen.poly((104, 124, 80), (0, 238), (W, 238), (W, H), (0, H))
        pen.poly((146, 146, 148), (0, 304), (W, 280), (W, H), (0, H))
        for _ in range(420):
            x, y = rng.uniform(0, W), rng.uniform(312, H)
            pen.oval(rng.choice(((136, 136, 138), (156, 156, 156))), x, y, x + 5, y + 2)
        pen.box((196, 180, 164), 784, 60, W, 420)          # garage
        pen.box((232, 228, 220), 820, 150, W, 412)
        for y in range(196, 412, 46):
            pen.line((204, 200, 192), 2, (820, y), (W, y))
    elif camera == "back_garden":
        pen = Pen(gradient((W, H), (104, 128, 152), (196, 196, 186), (196, 196, 186)))
        for x in range(0, W, 36):
            tone = rng.uniform(0, 0.25)
            pen.poly(mix((150, 118, 90), (96, 74, 60), tone), (x, 130), (x + 17, 116), (x + 34, 130), (x + 34, 300), (x, 300))
        pen.poly((104, 130, 78), (0, 292), (W, 292), (W, H), (0, H))
        for _ in range(500):
            x, y = rng.uniform(0, W), rng.uniform(298, H)
            pen.line(rng.choice(((92, 118, 70), (122, 148, 92))), 1.4, (x, y), (x + rng.uniform(-3, 3), y - 7))
        pen.line((82, 62, 50), 26, (190, 330), (196, 200), (182, 110))
        bush(pen, rng, 190, 90, 130, (50, 76, 48), (120, 146, 84))
        for x, y, size in ((720, 292, 44), (820, 284, 60), (920, 296, 48)):
            bush(pen, rng, x, y, size, (54, 74, 52), (150, 120, 130))
    else:
        pen = Pen(gradient((W, H), (110, 128, 150), (180, 178, 172), (180, 178, 172)))
        for row, y in enumerate(range(0, 430, 24)):
            for x in range(-60 + row % 2 * 30, 330, 60):
                pen.box(mix((158, 104, 86), (126, 82, 70), rng.random()), x, y, min(x + 57, 330), y + 21, 1)
        bush(pen, rng, 900, 170, 150, (50, 70, 50), (104, 130, 86))
        for x in range(360, 720, 40):
            pen.box((74, 88, 92), x, 120, x + 34, 420, 3)
        pen.box((58, 70, 74), 352, 170, 722, 188)
        pen.box((58, 70, 74), 352, 350, 722, 368)
        pen.poly((150, 146, 138), (300, 424), (760, 424), (W, H), (120, H))
        pen.poly((104, 122, 80), (760, 424), (W, 400), (W, H))
        pen.poly((104, 122, 80), (0, 430), (300, 424), (120, H), (0, H))
    return pen.done()


def person(pen: Pen, t: float) -> None:
    """Someone with a parcel, walking up the path, waiting at the door and leaving again."""
    near = min(t / 7, 1) if t < 13 else max(0, 1 - (t - 13) / 6)
    waiting = 7 <= t < 13
    size = 58 + 262 * near ** 1.7
    x, feet = 480 + 26 * near, 272 + 250 * near ** 1.5
    unit = size / 100
    swing = 0 if waiting else math.sin(t * 7) * 9

    def at(dx, up):
        return x + dx * unit, feet - up * unit
    pen.oval((92, 92, 84), *at(-20, 3), *at(20, -4))
    pen.line((52, 58, 78), 9 * unit, at(-5, 44), at(-6 + swing * 0.5, 22), at(-6 + swing, 3))
    pen.line((44, 50, 70), 9 * unit, at(5, 44), at(6 - swing * 0.5, 22), at(6 - swing, 3))
    pen.box((196, 84, 58), *at(-14, 80), *at(14, 40), 6 * unit)          # coat
    pen.line((176, 72, 50), 7 * unit, at(-14, 74), at(-17, 58), at(-9, 52))
    pen.line((176, 72, 50), 7 * unit, at(14, 74), at(17, 58), at(9, 52))
    if t < 11:
        pen.box((190, 148, 100), *at(-12, 64), *at(12, 45), unit)
        pen.box((222, 200, 150), *at(-2, 64), *at(2, 45))
    pen.oval((214, 166, 136), *at(-7.5, 98), *at(7.5, 80))
    pen.poly((58, 66, 88), at(-8.4, 91), at(-7, 99), at(0, 102), at(7, 99), at(8.4, 91))
    pen.box((44, 50, 70), *at(-10, 92.5), *at(10, 90), unit)


def car(pen: Pen, t: float) -> None:
    x = 260 + 700 * max(0, 1 - t / 5) ** 2
    y, body = 408, (62, 104, 128)
    pen.oval((112, 112, 114), x - 20, y - 12, x + 430, y + 24)
    pen.poly((46, 80, 100), (x + 80, y - 98), (x + 140, y - 158), (x + 290, y - 158), (x + 350, y - 98))
    pen.poly((168, 192, 204), (x + 100, y - 98), (x + 148, y - 148), (x + 208, y - 148), (x + 208, y - 98))
    pen.poly((168, 192, 204), (x + 220, y - 98), (x + 220, y - 148), (x + 284, y - 148), (x + 328, y - 98))
    pen.box(body, x, y - 100, x + 410, y - 20, 24)
    pen.box((46, 80, 100), x + 8, y - 46, x + 402, y - 20, 12)
    pen.box((255, 236, 178), x + 2, y - 82, x + 26, y - 64, 6)
    pen.box((206, 62, 52), x + 388, y - 82, x + 409, y - 62, 5)
    for wheel in (x + 88, x + 322):
        pen.oval((34, 36, 40), wheel - 38, y - 52, wheel + 38, y + 24)
        pen.oval((172, 176, 180), wheel - 20, y - 34, wheel + 20, y + 6)


def cat(pen: Pen, t: float) -> None:
    x, y, coat = 860 - 78 * t, 424, (70, 62, 60)
    step = math.sin(t * 9) * 7
    pen.oval((86, 108, 66), x - 6, y - 3, x + 88, y + 7)
    for leg, s in ((16, step), (24, -step), (62, -step), (70, step)):
        pen.line(coat, 7, (x + leg, y - 24), (x + leg + s, y))
    pen.line(coat, 6, (x + 76, y - 34), (x + 98, y - 52), (x + 96, y - 74))
    pen.oval(coat, x + 6, y - 46, x + 82, y - 16)
    pen.oval(coat, x - 12, y - 62, x + 20, y - 34)
    pen.poly(coat, (x - 10, y - 52), (x - 8, y - 72), (x + 2, y - 60))
    pen.poly(coat, (x + 6, y - 60), (x + 14, y - 73), (x + 18, y - 50))


MOVERS = {"front_door": person, "driveway": car, "back_garden": cat}


def picture(camera: str, seconds: float | None, height: int = H) -> bytes:
    """What a camera sees; seconds counts from when its visitor appeared, or None when nobody's there."""
    image = background(camera)
    if seconds is not None and camera in MOVERS:
        pen = Pen(image)
        MOVERS[camera](pen, seconds)
        image = pen.done()
    else:
        image = image.copy()
    if height != H:
        image = image.resize((round(W * height / H), height), Image.Resampling.BICUBIC)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=84)
    return out.getvalue()


# ---------------------------------------------------------------- the stand-in for Frigate
class FakeFrigate:
    """Frigate's camera list, pictures, event list and event feed. Events happen when a test or the demo says so."""

    def __init__(self, cameras: tuple[str, ...] = ("front_door", "driveway", "back_garden", "side_gate"),
                 user: str = "", password: str = ""):
        self.cameras = cameras
        self.user, self.password, self.cookie = user, password, "first"
        self.events: dict[str, dict] = {}
        self.feeds: set[socket.socket] = set()
        self.lock = threading.Lock()
        self.count = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), type("Handler", (FakeHandler,), {"frigate": self}))
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.drop_feeds()

    def drop_feeds(self) -> None:
        with self.lock:
            for feed in self.feeds:
                try:
                    feed.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def config(self) -> dict:
        return {"go2rtc": {"streams": {}}, "cameras": {
            c: {"enabled": True, "ui": {"order": n}, "live": {"streams": {c: c}}} for n, c in enumerate(self.cameras)}}

    def publish(self, topic: str, payload) -> None:
        text = json.dumps({"topic": topic, "payload": json.dumps(payload)}).encode()
        size = bytes([len(text)]) if len(text) < 126 else b"\x7e" + struct.pack(">H", len(text))
        with self.lock:
            for feed in list(self.feeds):
                try:
                    feed.sendall(b"\x81" + size + text)
                except OSError:
                    self.feeds.discard(feed)

    def _tell(self, kind: str, event: dict) -> None:
        self.publish("events", {"type": kind, "before": event, "after": event})

    def appear(self, camera: str, label: str, score: float = 0.8, zones: tuple[str, ...] = (), **more) -> str:
        self.count += 1
        id = f"{time.time():.6f}-demo{self.count}"
        self.events[id] = {"id": id, "camera": camera, "label": label, "sub_label": None, "top_score": score,
                           "start_time": time.time(), "end_time": None, "stationary": False,
                           "current_zones": list(zones), "entered_zones": list(zones), **more}
        self._tell("new", self.events[id])
        return id

    def update(self, id: str, **more) -> None:
        self.events[id].update(more)
        self._tell("update", self.events[id])

    def leave(self, id: str, tell: bool = True) -> None:
        event = self.events.pop(id)
        event["end_time"] = time.time()
        if tell:
            self._tell("end", event)

    def seconds(self, camera: str) -> float | None:
        started = [e["start_time"] for e in list(self.events.values()) if e["camera"] == camera]
        return time.time() - started[-1] if started else None


class FakeHandler(BaseHTTPRequestHandler):
    frigate: FakeFrigate
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def answer(self, body: bytes, kind: str = "application/json", status: int = 200, cookie: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        good = self.path == "/api/login" and json.loads(body) == {"user": self.frigate.user, "password": self.frigate.password}
        self.answer(b"{}", status=200 if good else 401, cookie=f"frigate_token={self.frigate.cookie}; HttpOnly" if good else "")

    def do_GET(self):
        url = urlsplit(self.path)
        if self.frigate.user and self.headers.get("Cookie") != f"frigate_token={self.frigate.cookie}":
            return self.answer(b"{}", status=401)
        if url.path == "/ws":
            return self.feed()
        if url.path == "/api/version":
            return self.answer(b"0.18.0-demo", "text/plain")
        if url.path == "/api/config":
            return self.answer(json.dumps(self.frigate.config()).encode())
        if url.path == "/api/events":
            return self.answer(json.dumps(list(self.frigate.events.values())).encode())
        parts = url.path.split("/")
        if len(parts) == 4 and parts[3] == "latest.jpg" and parts[2] in self.frigate.cameras:
            height = int(parse_qs(url.query).get("h", [H])[0])
            return self.answer(picture(parts[2], self.frigate.seconds(parts[2]), height), "image/jpeg")
        return self.answer(b"{}", status=404)

    def feed(self):
        self.close_connection = True
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept_key(self.headers["Sec-WebSocket-Key"]))
        self.end_headers()
        with self.frigate.lock:
            self.frigate.feeds.add(self.connection)
        try:
            while data := self.connection.recv(1024):
                if data[0] & 0x0F == 9:   # a ping
                    with self.frigate.lock:
                        self.connection.sendall(b"\x8a\x00")
        except OSError:
            pass
        with self.frigate.lock:
            self.frigate.feeds.discard(self.connection)


def play(frigate: FakeFrigate, stop: threading.Event) -> None:
    """The demo's story: a delivery, a cat that no rule asks for, and a car coming home."""
    def pause(seconds: float) -> bool:
        return stop.wait(seconds)
    if pause(9):
        return
    while not stop.is_set():
        visitor = frigate.appear("front_door", "person", zones=("porch",))
        pause(18.5)
        frigate.leave(visitor)
        pause(16)
        visitor = frigate.appear("back_garden", "cat")
        pause(11)
        frigate.leave(visitor)
        pause(5)
        visitor = frigate.appear("driveway", "car")
        pause(6)
        frigate.update(visitor, stationary=True)
        pause(24)
        frigate.leave(visitor)


def forecast(_place=None) -> dict:
    """An invented autumn evening, starting from the current hour."""
    from .weather import describe
    start = datetime.now().replace(minute=0, second=0, microsecond=0)
    codes, temps = [2, 2, 3, 3, 61, 63, 61, 3, 2, 0], [14, 13, 12, 12, 11, 10, 10, 9, 9, 8]
    hours = []
    for n, (code, temp) in enumerate(zip(codes, temps, strict=True), 1):
        at = start + timedelta(hours=n)
        hours.append({"time": f"{at:%Y-%m-%dT%H:%M}", "temp": temp, "rain": {61: 45, 63: 80}.get(code, 5),
                      "day": 7 <= at.hour < 19, **describe(code)})
    days = [{"date": f"{start + timedelta(days=n):%Y-%m-%d}", "high": high, "low": low, "rain": 10, **describe(code)}
            for n, (high, low, code) in enumerate(((15, 8, 63), (17, 9, 2), (19, 10, 0), (13, 7, 80)))]
    return {"now": {"temp": 14, "feels": 12, "wind": 11, "wind_unit": "km/h", "day": 7 <= start.hour < 19, **describe(2)},
            "hours": hours, "days": days}
