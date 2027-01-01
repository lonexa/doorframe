"""The web server: one page, one stream of updates to it, and a careful pass-through to the cameras."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import socket
import threading
import time
import urllib.request
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit, urlunsplit

from . import weather
from .alerts import AlertBoard
from .checks import CheckList
from .config import Config
from .frigate import FAILURES, CameraInfo, FrigateClient
from .photos import PhotoReel
from .ws import open_socket, read_head

log = logging.getLogger("doorframe")
STATIC = Path(__file__).parent / "static"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml"}
COOKIE = "doorframe_token"
CHIMES = ("day", "always", "never")


def fingerprint() -> str:
    """Changes when the page's own files do, so a screen left on for months reloads itself after an update."""
    digest = hashlib.sha256()
    for file in sorted(STATIC.iterdir()):
        digest.update(file.read_bytes())
    return digest.hexdigest()[:12]


class Doorframe:
    """Everything the screen shows, kept current by a thread for each source."""

    def __init__(self, config: Config, forecast=weather.fetch):
        self.config = config
        self.forecast = forecast
        self.build = fingerprint()
        self.stop = threading.Event()
        self.bell = threading.Condition()
        self.version = 0
        self.weather: dict | None = None
        self.weather_at = 0.0
        self.frigate = FrigateClient(config.frigate) if config.frigate else None
        self.frigate_state = {"up": None, "error": ""}
        self.frigate_cameras: list[CameraInfo] = []
        self.own_cameras = {c.name: c for c in config.cameras}
        self.photos = PhotoReel(config.photos.folder, config.photos.fill) if config.photos else None
        self.checks = CheckList(config.checks)
        self.board = AlertBoard(config.rules, config.chime_cooldown, self.is_day, self.is_quiet, self.changed)
        self.last_state = ""

    # -------------------------------------------------------- state
    def is_day(self) -> bool:
        return weather.daylight(self.fresh_weather())

    def is_quiet(self) -> bool:
        now = time.localtime()
        return bool(self.config.quiet and self.config.quiet.covers(now.tm_hour * 60 + now.tm_min))

    def fresh_weather(self) -> dict | None:
        """The last forecast, unless it's so old that showing it would mislead."""
        return self.weather if time.time() - self.weather_at < 3 * 3600 else None

    def cameras(self) -> list[CameraInfo]:
        return [c for c in self.frigate_cameras if c.name not in self.own_cameras] + [
            CameraInfo(c.name, c.name) for c in self.config.cameras]

    def state(self) -> dict:
        cameras = self.cameras()
        titles = {c.name: c.title for c in cameras}
        available = {"photos": bool(self.photos and self.photos.available), "weather": bool(self.fresh_weather()),
                     "cameras": bool(cameras), "checks": bool(self.config.checks)}
        photos = self.config.photos
        return {
            "build": self.build,
            "pages": [{"show": p.show, "seconds": p.seconds} for p in self.config.pages if available[p.show]],
            "photo": {"seconds": photos.seconds, "captions": photos.captions} if photos else None,
            "quiet": self.config.quiet.screen if self.config.quiet and self.is_quiet() else "",
            "weather": self.fresh_weather(),
            "cameras": [{"name": c.name, "title": c.title, "live": bool(c.stream)} for c in cameras],
            "frigate": self.frigate_state if self.frigate else None,
            "checks": self.checks.list(),
            "alerts": [{"id": a.id, "camera": a.camera, "camera_title": titles.get(a.camera, a.camera), "label": a.label,
                        "title": a.title, "chime": a.chime, "there": a.left is None}
                       for a in self.board.showing(time.time())],
        }

    def changed(self) -> None:
        with self.bell:
            self.version += 1
            self.bell.notify_all()

    def wait(self, seen: int, timeout: float) -> int:
        with self.bell:
            self.bell.wait_for(lambda: self.version != seen or self.stop.is_set(), timeout)
            return self.version

    # -------------------------------------------------------- threads
    def start(self) -> None:
        jobs = [self._tick]
        if self.config.weather:
            jobs.append(self._weather)
        if self.config.checks:
            jobs.append(self._checks)
        if self.photos:
            jobs.append(lambda: self.photos.run(self.stop, self.changed))
        if self.frigate:
            jobs += [self._cameras, lambda: self.frigate.follow(
                lambda s: self.board.sighting(s, time.time()),
                lambda ids: self.board.still_there(ids, time.time()), self._frigate_state, self.stop)]
        for job in jobs:
            threading.Thread(target=job, daemon=True).start()

    def close(self) -> None:
        self.stop.set()
        self.changed()

    def _tick(self) -> None:
        """Alerts run out and quiet hours begin without any event, so look for that twice a second."""
        while not self.stop.wait(0.5):
            now = time.time()
            self.board.tidy(now)
            key = json.dumps([[a.id for a in self.board.showing(now)], self.is_quiet(), bool(self.fresh_weather())])
            if key != self.last_state:
                self.last_state = key
                self.changed()

    def _weather(self) -> None:
        while not self.stop.is_set():
            try:
                self.weather, self.weather_at = self.forecast(self.config.weather), time.time()
                self.changed()
                self.stop.wait(900)
            except FAILURES as e:
                log.warning("no forecast: %s", e)
                self.stop.wait(120)

    def _checks(self) -> None:
        while not self.stop.is_set():
            if self.checks.look(time.time()):
                self.changed()
            self.stop.wait(30)

    def _cameras(self) -> None:
        while not self.stop.is_set():
            try:
                found = self.frigate.cameras()
                if found != self.frigate_cameras:
                    self.frigate_cameras = found
                    self.changed()
                self.stop.wait(300)
            except FAILURES as e:
                log.warning("no camera list from Frigate: %s", e)
                self.stop.wait(10)

    def _frigate_state(self, up: bool, error: str) -> None:
        if up != self.frigate_state["up"]:
            log.info("connected to Frigate") if up else log.warning("lost Frigate: %s", error)
            self.frigate_state = {"up": up, "error": error}
            self.changed()

    # -------------------------------------------------------- cameras
    def snapshot(self, name: str, height: int) -> tuple[bytes, str] | None:
        own = self.own_cameras.get(name)
        if own:
            parts = urlsplit(own.snapshot)
            request = urllib.request.Request(urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2])))
            if parts.username:
                pair = f"{unquote(parts.username)}:{unquote(parts.password or '')}".encode()
                request.add_header("Authorization", "Basic " + base64.b64encode(pair).decode())
            with urllib.request.urlopen(request, timeout=10) as r:
                return r.read(), r.headers.get("Content-Type", "")
        if self.frigate and any(c.name == name for c in self.frigate_cameras):
            return self.frigate.snapshot(name, height)
        return None

    def stream(self, name: str) -> str:
        return next((c.stream for c in self.cameras() if c.name == name), "")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Doorframe"
    sys_version = ""
    timeout = 60
    app: Doorframe

    def log_message(self, format, *args):
        log.debug(format, *args)

    # -------------------------------------------------------- who's asking
    def allowed(self, query: dict[str, list[str]]) -> bool:
        token = self.app.config.token
        if not token:
            # Only this machine can connect. Checking the name it used stops a web page elsewhere from pointing its own
            # domain at 127.0.0.1 and reading the cameras through the browser.
            return urlsplit("//" + self.headers.get("Host", "")).hostname in ("127.0.0.1", "::1", "localhost")
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            cookie = None
        offered = [cookie.value if cookie else "", *query.get("token", []),
                   self.headers.get("Authorization", "").removeprefix("Bearer ")]
        return any(hmac.compare_digest(o.encode(), token.encode()) for o in offered)

    def same_site(self) -> bool:
        origin = self.headers.get("Origin")
        return not origin or urlsplit(origin).netloc == self.headers.get("Host")

    # -------------------------------------------------------- answers
    def reply(self, body: bytes, kind: str, status: int = 200, cache: str = "no-store", extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, value, status: int = 200) -> None:
        self.reply(json.dumps(value).encode(), "application/json", status)

    def error(self, status: int, message: str) -> None:
        self.json({"error": message}, status)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path == "/healthz":
            return self.json({"ok": True})
        if not self.allowed(query):
            return self.error(401, "Open this page once with ?token=… at the end of the address.")
        if url.path == "/":
            if self.app.config.token and "token" in query:   # keep the token out of the address bar from here on
                cookie = f"{COOKIE}={self.app.config.token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000"
                rest = urlencode({k: v for k, v in query.items() if k != "token"}, doseq=True)
                return self.reply(b"", "text/plain", 303,
                                  extra={"Set-Cookie": cookie, "Location": "/" + (f"?{rest}" if rest else "")})
            policy = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                      "connect-src 'self' ws: wss:; frame-ancestors 'self'")
            return self.reply((STATIC / "index.html").read_bytes(), TYPES[".html"], cache="no-cache",
                              extra={"Content-Security-Policy": policy})
        if url.path.startswith("/static/"):
            file = STATIC / url.path.removeprefix("/static/")
            if file.parent != STATIC or not file.is_file():
                return self.error(404, "no such file")
            return self.reply(file.read_bytes(), TYPES.get(file.suffix, "application/octet-stream"), cache="no-cache")
        if url.path == "/api/state":
            return self.json(self.app.state())
        if url.path == "/api/updates":
            return self.updates()
        if url.path == "/api/photo":
            photo = self.app.photos.next() if self.app.photos else None
            return self.json({"id": photo.id, "caption": photo.caption} if photo else {"id": None})
        if url.path.startswith("/photo/"):
            photo = self.app.photos.get(url.path.removeprefix("/photo/")) if self.app.photos else None
            return self.reply(photo.jpeg, "image/jpeg") if photo else self.error(404, "that photo has moved on")
        if url.path.startswith("/camera/"):
            return self.camera(unquote(url.path.removeprefix("/camera/")), query)
        if url.path.startswith("/live/"):
            return self.live(unquote(url.path.removeprefix("/live/")))
        return self.error(404, "nothing here")

    def do_POST(self):
        url = urlsplit(self.path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 10_000:
            self.close_connection = True
            return self.error(413, "send at most 10 kB")
        body = self.rfile.read(length)
        if not self.allowed(parse_qs(url.query)) or not self.same_site():
            return self.error(401, "send the token as: Authorization: Bearer …")
        if url.path == "/api/dismiss":
            return self.json({"dismissed": self.app.board.dismiss(time.time())})
        if url.path == "/api/alert":
            return self.alert(body)
        return self.error(404, "nothing here")

    def alert(self, body: bytes) -> None:
        try:
            wanted = json.loads(body or b"{}")
            title, camera, label = (str(wanted.get(k) or "")[:80] for k in ("title", "camera", "label"))
            seconds = float(wanted.get("seconds", 30))
        except (ValueError, TypeError, AttributeError):
            return self.error(400, 'send JSON, like {"title": "Doorbell", "camera": "front_door"}')
        chime = wanted.get("chime", "day")
        if chime not in CHIMES:
            return self.error(400, f"chime can be {', '.join(CHIMES)}")
        if not 1 <= seconds <= 3600:
            return self.error(400, "seconds can be 1 to 3600")
        if not (title or label):
            return self.error(400, "give the alert a title")
        if camera and camera not in [c.name for c in self.app.cameras()]:
            return self.error(400, f"there's no camera called {camera!r}")
        return self.json({"id": self.app.board.message(title, camera, label, seconds, chime, time.time())}, 201)

    # -------------------------------------------------------- streams
    def updates(self) -> None:
        """Server-sent events: the whole state every time it changes. It's small, and there's nothing to get out of step."""
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command == "HEAD":
            return
        seen, sent = -1, ""
        while not self.app.stop.is_set():
            seen = self.app.wait(seen, 10)
            state = json.dumps(self.app.state())
            try:
                self.wfile.write(f"data: {state}\n\n".encode() if state != sent else b"event: ping\ndata:\n\n")
                self.wfile.flush()
            except OSError:
                return
            sent = state

    def camera(self, name: str, query: dict[str, list[str]]) -> None:
        try:
            height = min(max(int(query.get("h", ["720"])[0]), 90), 1080)
        except ValueError:
            height = 720
        try:
            picture = self.app.snapshot(name, height)
        except FAILURES as e:
            log.debug("no picture from %s: %s", name, e)
            return self.error(502, "the camera didn't answer")
        if not picture:
            return self.error(404, "no such camera")
        # Whatever the camera calls it, the browser gets it as a picture and never as a page.
        kind = picture[1] if picture[1].startswith("image/") and "svg" not in picture[1] else "image/jpeg"
        return self.reply(picture[0], kind)

    def live(self, name: str) -> None:
        """Pass a WebSocket through to Frigate's live video. The browser needs neither its address nor its login."""
        self.close_connection = True
        stream = self.app.stream(name)
        key = self.headers.get("Sec-WebSocket-Key", "")
        if not stream or not self.app.frigate:
            return self.error(404, "no live video for that camera")
        if self.headers.get("Upgrade", "").lower() != "websocket" or not key or not self.same_site():
            return self.error(400, "this address is for the page's own video player")
        frigate = self.app.frigate
        try:
            far = open_socket(frigate.base, 10, frigate.context)
        except OSError:
            return self.error(502, "Frigate didn't answer")
        try:
            lines = [f"GET {urlsplit(frigate.base).path}{frigate.live_path(stream)} HTTP/1.1",
                     f"Host: {urlsplit(frigate.base).netloc}", "Upgrade: websocket", "Connection: Upgrade",
                     f"Sec-WebSocket-Key: {quote(key, safe='=+/')}", "Sec-WebSocket-Version: 13"]
            lines += [f"{k}: {v}" for k, v in frigate.headers().items()]
            far.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            head, rest = read_head(far)
            if b" 101 " not in head.split(b"\r\n", 1)[0]:
                return self.error(502, "Frigate refused the live video")
            self.connection.sendall(head + rest)
            far.settimeout(30)   # live video that has been silent this long is dead
            self.connection.settimeout(None)
            back = threading.Thread(target=pump, args=(self.connection, far), daemon=True)
            back.start()
            pump(far, self.connection)
        except FAILURES as e:
            log.debug("live video from %s ended: %s", name, e)
        finally:
            shut(far)
            shut(self.connection)
            far.close()


def pump(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    finally:
        shut(source)
        shut(target)


def shut(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # A kiosk keeps a few connections open; the default backlog of 5 is tight when several screens reconnect at once.
    request_queue_size = 64

    def handle_error(self, request, client_address):
        log.debug("a request from %s failed", client_address, exc_info=True)


def serve(app: Doorframe) -> Server:
    """A server that's bound and ready; the caller runs serve_forever()."""
    handler = type("BoundHandler", (Handler,), {"app": app})
    kind = type("Server6", (Server,), {"address_family": socket.AF_INET6}) if ":" in app.config.listen else Server
    return kind((app.config.listen, app.config.port), handler)
