"""Everything Doorframe asks of Frigate: its camera list, still pictures, live video and the feed of what it's tracking.

The feed is the WebSocket that Frigate's own web page uses. It carries the same events as MQTT, so no broker is needed."""

from __future__ import annotations

import http.client
import json
import logging
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from .alerts import Sighting
from .config import Frigate
from .ws import WebSocket

log = logging.getLogger("doorframe.frigate")
FAILURES = (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError)


@dataclass(frozen=True)
class CameraInfo:
    name: str
    title: str
    stream: str = ""


# These are finished with once they park. A person or an animal that stops moving is still there.
PARKS = {"car", "truck", "bus", "motorcycle", "bicycle", "boat", "vehicle", "school_bus", "package"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def sighting(event: dict) -> Sighting:
    """An object from the feed ("after") or from /api/events, which names some fields differently."""
    data = event.get("data") or {}
    sub = event.get("sub_label")
    if isinstance(sub, (list, tuple)):   # the feed sends [name, score]
        sub = sub[0] if sub else ""
    zones = [*(event.get("current_zones") or ()), *(event.get("entered_zones") or ()), *(event.get("zones") or ())]
    return Sighting(
        id=str(event["id"]), camera=str(event["camera"]), label=str(event["label"]), name=str(sub or ""),
        score=float(event.get("top_score") or data.get("top_score") or data.get("score") or 0),
        zones=frozenset(zones), moving=not (event.get("stationary") and event["label"] in PARKS),
        over=event.get("end_time") is not None)


class FrigateClient:
    def __init__(self, settings: Frigate):
        self.settings = settings
        self.base = settings.url.rstrip("/")
        self.context = None
        if self.base.startswith("https:"):
            self.context = ssl.create_default_context()
            if not settings.verify_tls:
                self.context.check_hostname = False
                self.context.verify_mode = ssl.CERT_NONE
        handlers = [NoRedirect()]
        if self.context:
            handlers.append(urllib.request.HTTPSHandler(context=self.context))
        self.opener = urllib.request.build_opener(*handlers)
        self.cookie = ""
        self.login_lock = threading.Lock()

    # -------------------------------------------------------- requests
    def login(self, stale: str = "") -> None:
        """Frigate's authenticated port (8971) wants its login cookie. Port 5000 doesn't, and no login is made there."""
        with self.login_lock:
            if self.cookie != stale:   # another thread has just signed in
                return
            body = json.dumps({"user": self.settings.user, "password": self.settings.password}).encode()
            request = urllib.request.Request(f"{self.base}/api/login", body, {"Content-Type": "application/json"})
            with self.opener.open(request, timeout=10) as answer:
                cookies = answer.headers.get_all("Set-Cookie") or []
            self.cookie = "; ".join(c.split(";", 1)[0] for c in cookies)
            if not self.cookie:
                raise OSError("Frigate accepted the login but sent no cookie")

    def headers(self) -> dict[str, str]:
        if self.settings.user and not self.cookie:
            self.login()
        return {"Cookie": self.cookie} if self.cookie else {}

    def get(self, path: str, timeout: float = 10) -> tuple[bytes, str]:
        for attempt in (1, 2):
            headers = self.headers()
            try:
                with self.opener.open(urllib.request.Request(self.base + path, headers=headers), timeout=timeout) as r:
                    return r.read(), r.headers.get("Content-Type", "")
            except urllib.error.HTTPError as e:
                e.close()
                if e.code != 401 or not self.settings.user or attempt == 2:
                    raise
                self.login(stale=headers.get("Cookie", ""))
        raise AssertionError("unreachable")

    def json(self, path: str):
        return json.loads(self.get(path)[0])

    # -------------------------------------------------------- cameras
    def cameras(self) -> list[CameraInfo]:
        config = self.json("/api/config")
        streams = (config.get("go2rtc") or {}).get("streams") or {}
        found = {}
        for name, camera in config["cameras"].items():
            if not camera.get("enabled", True):
                continue
            live = list(((camera.get("live") or {}).get("streams") or {}).values()) or [name]
            stream = next((s for s in live if s in streams), "") if self.settings.live else ""
            title = camera.get("friendly_name") or name.replace("_", " ").replace("-", " ").capitalize()
            order = (camera.get("ui") or {}).get("order") or 0
            found[name] = (order, CameraInfo(name, title, stream))
        if self.settings.cameras:
            for name in self.settings.cameras:
                if name not in found:
                    log.warning("Frigate has no enabled camera called %r. It has: %s", name, ", ".join(found))
            return [found[n][1] for n in self.settings.cameras if n in found]
        return [info for _, info in sorted(found.values(), key=lambda pair: pair[0])]

    def snapshot(self, camera: str, height: int) -> tuple[bytes, str]:
        return self.get(f"/api/{quote(camera, safe='')}/latest.jpg?{urlencode({'h': height})}")

    def live_path(self, stream: str) -> str:
        return f"/live/mse/api/ws?{urlencode({'src': stream})}"

    # -------------------------------------------------------- the feed
    def follow(self, on_sighting: Callable[[Sighting], None], on_connect: Callable[[set[str]], None],
               on_state: Callable[[bool, str], None], stop: threading.Event) -> None:
        """Read the feed until told to stop, and reconnect whenever it drops."""
        wait = 1.0
        while not stop.is_set():
            feed = None
            try:
                feed = WebSocket(self.base.replace("http", "ws", 1) + "/ws", self.headers(), 10, self.context)
                # Connected first, then asked: anything that starts in between arrives on the feed.
                current = self.json("/api/events?in_progress=1&limit=100")
                on_connect({str(e["id"]) for e in current})
                for event in current:
                    if time.time() - float(event.get("start_time") or 0) < 60:
                        on_sighting(sighting(event))
                on_state(True, "")
                wait = 1.0
                self._read(feed, on_sighting, stop)
            except FAILURES as e:
                if isinstance(e, urllib.error.HTTPError) and e.code == 401 or "401" in str(e):
                    self.cookie = ""
                on_state(False, str(e) or type(e).__name__)
                stop.wait(wait)
                wait = min(wait * 2, 30)
            finally:
                if feed:
                    feed.close()

    def _read(self, feed: WebSocket, on_sighting: Callable[[Sighting], None], stop: threading.Event) -> None:
        feed.settimeout(15)
        silent = 0
        while not stop.is_set():
            try:
                text = feed.receive()
            except TimeoutError:
                silent += 1
                if silent > 2:   # two pings went unanswered
                    raise OSError("Frigate stopped answering") from None
                feed.ping()
                continue
            silent = 0
            if not text:
                continue
            message = json.loads(text)
            if not isinstance(message, dict) or message.get("topic") != "events":
                continue
            payload = message.get("payload")
            if isinstance(payload, str):
                payload = json.loads(payload)
            on_sighting(sighting(payload["after"]))
