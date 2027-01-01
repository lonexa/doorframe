"""What takes over the screen, for how long, and whether it chimes. No network and no clock of its own, so every rule
here can be tested by passing in the time."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .config import Rule


@dataclass(frozen=True)
class Sighting:
    """One tracked object as Frigate last described it, reduced to what the rules look at."""

    id: str
    camera: str
    label: str
    name: str = ""
    score: float = 0
    zones: frozenset[str] = frozenset()
    moving: bool = True
    over: bool = False


def matching(rules: Iterable[Rule], s: Sighting, daylight: bool) -> Rule | None:
    """The first rule that wants this sighting, so put the special cases first."""
    for rule in rules:
        if ((not rule.labels or s.label in rule.labels)
                and (not rule.cameras or s.camera in rule.cameras)
                and (not rule.zones or s.zones & set(rule.zones))
                and s.score >= rule.min_score
                and (rule.when == "always" or (rule.when == "day") == daylight)):
            return rule
    return None


@dataclass
class Alert:
    id: str
    camera: str
    label: str
    title: str
    started: float
    hold: float
    max_seconds: float
    chime: bool
    left: float | None = None   # when it went away or stopped moving; None while it's still there
    dismissed: bool = False
    from_frigate: bool = True

    def showing(self, now: float) -> bool:
        if self.dismissed or now - self.started >= self.max_seconds:
            return False
        return self.left is None or now - self.left < self.hold


class AlertBoard:
    def __init__(self, rules: Iterable[Rule], cooldown: float = 60, daylight: Callable[[], bool] = lambda: True,
                 quiet: Callable[[], bool] = lambda: False, changed: Callable[[], None] = lambda: None):
        self.rules = tuple(rules)
        self.cooldown = cooldown
        self.daylight = daylight
        self.quiet = quiet
        self.changed = changed
        self.lock = threading.Lock()
        self.alerts: dict[str, Alert] = {}
        self.chimed: dict[tuple[str, str], float] = {}
        self.count = 0

    def _chime(self, wanted: str, key: tuple[str, str], now: float) -> bool:
        if wanted == "never" or (wanted == "day" and self.quiet()):
            return False
        last = self.chimed.get(key)
        if last is not None and now - last < self.cooldown:
            return False
        self.chimed[key] = now
        return True

    def sighting(self, s: Sighting, now: float) -> None:
        with self.lock:
            alert = self.alerts.get(s.id)
            if alert is None:
                # Something that's already gone or parked isn't news. If it moves later, that is.
                rule = None if s.over or not s.moving else matching(self.rules, s, self.daylight())
                if rule is None:
                    return
                self.alerts[s.id] = Alert(s.id, s.camera, s.label, s.name, now, rule.hold, rule.max_seconds,
                                          self._chime(rule.chime, (s.camera, s.label), now))
            else:
                alert.title = s.name or alert.title
                if s.over or not s.moving:
                    if alert.left is None:
                        alert.left = now
                elif alert.left is not None:
                    if now - alert.left >= max(alert.hold, 60):   # away long enough to be news again
                        alert.started, alert.dismissed = now, False
                    alert.left = None
                if s.over and not alert.showing(now):
                    del self.alerts[s.id]
        self.changed()

    def still_there(self, ids: set[str], now: float) -> None:
        """After a reconnect: whatever Frigate no longer lists ended while we weren't listening."""
        with self.lock:
            for alert in self.alerts.values():
                if alert.from_frigate and alert.id not in ids and alert.left is None:
                    alert.left = now
        self.changed()

    def message(self, title: str, camera: str, label: str, seconds: float, chime: str, now: float) -> str:
        """An alert from outside: a doorbell button, a script, a home automation."""
        with self.lock:
            self.count += 1
            id = f"message-{self.count}"
            self.alerts[id] = Alert(id, camera, label, title, now, 0, seconds,
                                    self._chime(chime, (camera, title or label), now), from_frigate=False)
        self.changed()
        return id

    def dismiss(self, now: float) -> int:
        """Hide what's on screen now. The same visitor stays hidden; the next one shows."""
        with self.lock:
            showing = [a for a in self.alerts.values() if a.showing(now)]
            for alert in showing:
                alert.dismissed = True
        if showing:
            self.changed()
        return len(showing)

    def showing(self, now: float) -> list[Alert]:
        with self.lock:
            return sorted((a for a in self.alerts.values() if a.showing(now)), key=lambda a: a.started)

    def tidy(self, now: float) -> None:
        """Forget what's over. A sighting that hasn't ended is kept, so that hiding it lasts as long as it does."""
        with self.lock:
            for id, a in list(self.alerts.items()):
                gone = a.left is not None and now - a.left >= max(a.hold, 3600)
                if not a.showing(now) and (gone or not a.from_frigate or now - a.started > 86400):
                    del self.alerts[id]
            self.chimed = {k: t for k, t in self.chimed.items() if now - t < self.cooldown}
