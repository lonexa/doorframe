"""doorframe.toml, read strictly: a misspelled setting is an error with the right spelling in it, not a silent default."""

from __future__ import annotations

import difflib
import os
import tomllib
from collections.abc import Mapping
from dataclasses import MISSING, dataclass, fields
from pathlib import Path
from urllib.parse import urlsplit

PAGES = ("photos", "weather", "cameras", "checks")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Page:
    show: str
    seconds: float = 30


@dataclass(frozen=True)
class Frigate:
    url: str
    user: str = ""
    password: str = ""
    verify_tls: bool = True
    cameras: tuple[str, ...] = ()
    live: bool = True


@dataclass(frozen=True)
class Camera:
    name: str
    snapshot: str


@dataclass(frozen=True)
class Rule:
    labels: tuple[str, ...] = ()
    cameras: tuple[str, ...] = ()
    zones: tuple[str, ...] = ()
    min_score: float = 0
    when: str = "always"
    chime: str = "day"
    hold: float = 20
    max_seconds: float = 300


@dataclass(frozen=True)
class Photos:
    folder: str
    seconds: float = 20
    captions: bool = True
    fill: bool = True


@dataclass(frozen=True)
class Weather:
    latitude: float
    longitude: float
    units: str = "metric"


@dataclass(frozen=True)
class Check:
    name: str
    tcp: str = ""
    http: str = ""


@dataclass(frozen=True)
class Quiet:
    start: str = "22:00"
    end: str = "07:00"
    screen: str = "clock"

    @staticmethod
    def minutes(clock: str) -> int:
        hour, _, minute = clock.partition(":")
        return int(hour) * 60 + int(minute)

    def covers(self, minute_of_day: int) -> bool:
        start, end = self.minutes(self.start), self.minutes(self.end)
        if start <= end:
            return start <= minute_of_day < end
        return minute_of_day >= start or minute_of_day < end


@dataclass(frozen=True)
class Config:
    listen: str = "127.0.0.1"
    port: int = 8099
    token: str = ""
    chime_cooldown: float = 60
    pages: tuple[Page, ...] = (Page("photos", 120), Page("weather", 20), Page("cameras", 20))
    frigate: Frigate | None = None
    cameras: tuple[Camera, ...] = ()
    rules: tuple[Rule, ...] = (Rule(labels=("person",)),)
    photos: Photos | None = None
    weather: Weather | None = None
    checks: tuple[Check, ...] = ()
    quiet: Quiet | None = None


TABLES = {"frigate": Frigate, "photos": Photos, "weather": Weather, "quiet": Quiet}
LISTS = {"pages": Page, "cameras": Camera, "rules": Rule, "checks": Check}
CHOICES = {
    ("rules", "when"): ("always", "day", "night"),
    ("rules", "chime"): ("day", "always", "never"),
    ("weather", "units"): ("metric", "us", "uk"),
    ("quiet", "screen"): ("clock", "off", "normal"),
    ("pages", "show"): PAGES,
}
POSITIVE = {"seconds", "max_seconds", "port"}


def _value(where: str, key: str, value, kind: str):
    """One setting, checked against the type written in the dataclass above."""
    name = f"{where}.{key}" if where else key
    if kind.startswith("tuple"):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ConfigError(f'{name} must be a list of names, like ["person"]')
        return tuple(value)
    if kind == "bool":
        if not isinstance(value, bool):
            raise ConfigError(f"{name} must be true or false")
        return value
    if kind in ("float", "int"):
        good = isinstance(value, int if kind == "int" else (int, float)) and not isinstance(value, bool)
        if not good:
            raise ConfigError(f"{name} must be a number")
        if value < 0 and where != "weather" or value == 0 and key in POSITIVE:
            raise ConfigError(f"{name} must be more than zero" if key in POSITIVE else f"{name} can't be negative")
        return value
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be text in quotes")
    return value


def _build(cls, table, where: str, skip: tuple[str, ...] = ()):
    if not isinstance(table, Mapping):
        raise ConfigError(f"{where} must be a table")
    known = {f.name: f for f in fields(cls)}
    values = {}
    for key, value in table.items():
        if key in skip:
            continue
        if key not in known:
            near = difflib.get_close_matches(key, known, 1)
            place = f" in [{where}]" if where else ""
            hint = f" Did you mean {near[0]}?" if near else f" The settings there are: {', '.join(known)}."
            raise ConfigError(f"unknown setting {key!r}{place}.{hint}")
        values[key] = _value(where, key, value, str(known[key].type))
        allowed = CHOICES.get((where, key))
        if allowed and value not in allowed:
            raise ConfigError(f"{where}.{key} is {value!r}; it can be {', '.join(allowed)}")
    for name, f in known.items():
        if name not in values and f.default is MISSING and f.default_factory is MISSING:
            raise ConfigError(f"[{where}] needs {name}")
    return cls(**values)


def _web_address(name: str, url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(f"{name} must be a full address, like http://192.0.2.10:5000")


def parse(data: Mapping, env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    made = {}
    for key, cls in TABLES.items():
        if key in data:
            table = data[key]
            if key == "frigate" and isinstance(table, Mapping) and table.get("user") and env.get("DOORFRAME_FRIGATE_PASSWORD"):
                table = {**table, "password": env["DOORFRAME_FRIGATE_PASSWORD"]}
            made[key] = _build(cls, table, key)
    for key, cls in LISTS.items():
        if key in data:
            if not isinstance(data[key], list):
                raise ConfigError(f"write each entry of {key} under its own [[{key}]] line")
            made[key] = tuple(_build(cls, item, key) for item in data[key])
    top = {k: v for k, v in data.items() if k not in TABLES and k not in LISTS}
    base = _build(Config, top, "")
    settings = {f.name: getattr(base, f.name) for f in fields(Config)} | made
    if env.get("DOORFRAME_TOKEN"):
        settings["token"] = env["DOORFRAME_TOKEN"]
    if env.get("DOORFRAME_LISTEN"):
        settings["listen"] = env["DOORFRAME_LISTEN"]
    config = Config(**settings)
    _check(config)
    return config


def _check(config: Config) -> None:
    if config.port > 65535:
        raise ConfigError("port must be 65535 or lower")
    if config.frigate:
        _web_address("frigate.url", config.frigate.url)
        if bool(config.frigate.user) != bool(config.frigate.password):
            raise ConfigError("frigate needs both user and password (DOORFRAME_FRIGATE_PASSWORD), or neither")
    for camera in config.cameras:
        _web_address(f"the snapshot of camera {camera.name!r}", camera.snapshot)
    names = [c.name for c in config.cameras]
    if len(set(names)) < len(names):
        raise ConfigError("two [[cameras]] have the same name")
    if config.weather and not (-90 <= config.weather.latitude <= 90 and -180 <= config.weather.longitude <= 180):
        raise ConfigError("weather.latitude or weather.longitude is out of range")
    for check in config.checks:
        if bool(check.tcp) == bool(check.http):
            raise ConfigError(f"check {check.name!r} needs either tcp or http")
        if check.http:
            _web_address(f"the http address of check {check.name!r}", check.http)
        elif not check.tcp.rpartition(":")[0] or not check.tcp.rpartition(":")[2].isdigit():
            raise ConfigError(f'check {check.name!r}: tcp must be "host:port"')
    if config.quiet:
        for name in ("start", "end"):
            try:
                ok = 0 <= Quiet.minutes(getattr(config.quiet, name)) < 1440
            except ValueError:
                ok = False
            if not ok:
                raise ConfigError(f'quiet.{name} must be a 24-hour time, like "22:00"')
    if not config.pages:
        raise ConfigError("list at least one [[pages]] entry, or leave pages out")
    if not is_local(config.listen) and not config.token:
        raise ConfigError(f"listen = {config.listen!r} lets other devices see your cameras, so it needs a token. "
                          "Set DOORFRAME_TOKEN to a long random string.")
    if config.token and len(config.token) < 16:
        raise ConfigError("the token is too short; use at least 16 characters")


def is_local(host: str) -> bool:
    return host in ("127.0.0.1", "::1", "localhost")


def load(path: Path) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{path} doesn't exist. Copy doorframe.example.toml there to start.") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"can't read {path}: {e}") from None
    return parse(data)
