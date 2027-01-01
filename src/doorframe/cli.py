"""The command line: run it, try it, or check that the settings work."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

from . import __version__, weather
from .checks import answers
from .config import Config, ConfigError, Frigate, Page, Photos, Rule, Weather, load
from .frigate import FAILURES, FrigateClient
from .photos import find
from .server import Doorframe, serve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="doorframe", description="A photo frame that turns into your door camera when "
                                     "someone's there.")
    parser.add_argument("command", nargs="?", default="run", choices=("run", "demo", "check"),
                        help="run (the default); demo: an invented house, nothing to set up; check: test your settings")
    parser.add_argument("-c", "--config", type=Path, default=Path(os.environ.get("DOORFRAME_CONFIG", "doorframe.toml")))
    parser.add_argument("-p", "--port", type=int, help="use this port instead of the one in the config")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--version", action="version", version=f"doorframe {__version__}")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("PIL").setLevel(logging.INFO)
    try:
        if args.command == "demo":
            return demo(args.port or 8099)
        config = load(args.config)
        if args.command == "check":
            return check(config)
        return run(Doorframe(with_port(config, args.port)))
    except ConfigError as e:
        print(f"doorframe: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"doorframe: {e}", file=sys.stderr)
        return 1


def with_port(config: Config, port: int | None) -> Config:
    return replace(config, port=port) if port else config


def run(app: Doorframe) -> int:
    server = serve(app)

    def finish(*_):
        app.close()
        threading.Thread(target=server.shutdown, daemon=True).start()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, finish)
    app.start()
    host = f"[{app.config.listen}]" if ":" in app.config.listen else app.config.listen
    print(f"Doorframe is at http://{host}:{server.server_port}" + ("/?token=…" if app.config.token else ""), flush=True)
    server.serve_forever()
    server.server_close()
    return 0


def demo(port: int) -> int:
    from .demo import FakeFrigate, forecast, play, write_photos
    with tempfile.TemporaryDirectory(prefix="doorframe-demo-") as folder:
        print("Drawing a few photos…", flush=True)
        write_photos(Path(folder))
        frigate = FakeFrigate()
        app = Doorframe(demo_config(frigate.url, folder, port), forecast)
        threading.Thread(target=play, args=(frigate, app.stop), daemon=True).start()
        print("Everything in the demo is invented. Someone will be at the door in a few seconds.", flush=True)
        try:
            return run(app)
        finally:
            app.close()
            frigate.close()


def demo_config(frigate_url: str, photo_folder: str, port: int) -> Config:
    return Config(
        port=port, frigate=Frigate(frigate_url), photos=Photos(photo_folder, seconds=7), weather=Weather(0, 0),
        pages=(Page("photos", 21), Page("weather", 8), Page("cameras", 8)),
        rules=(Rule(labels=("person",), hold=5), Rule(labels=("car",), cameras=("driveway",), hold=5, chime="never")))


def check(config: Config) -> int:
    """Try everything in the config once and say what works."""
    good = True

    def say(ok: bool, text: str) -> None:
        nonlocal good
        good &= ok
        print(("ok    " if ok else "FAIL  ") + text)
    if config.frigate:
        try:
            client = FrigateClient(config.frigate)
            version = client.get("/api/version")[0].decode()
            cameras = client.cameras()
            say(True, f"Frigate {version} at {config.frigate.url}")
            for name in set(config.frigate.cameras) - {c.name for c in cameras}:
                say(False, f"camera {name}: Frigate has no enabled camera called that")
            for camera in cameras:
                client.snapshot(camera.name, 180)
                kind = "live video" if camera.stream else "still pictures only (no go2rtc stream)"
                say(True, f"camera {camera.name}: {kind}")
            feed = threading.Event()
            errors: list[str] = []
            stop = threading.Event()
            threading.Thread(target=client.follow, daemon=True, args=(
                lambda s: None, lambda ids: None, lambda up, e: feed.set() if up else errors.append(e), stop)).start()
            say(feed.wait(10), "the feed of detections" + (f": {errors[-1]}" if errors and not feed.is_set() else ""))
            stop.set()
            known = {c.name for c in cameras} | {c.name for c in config.cameras}
            for name in sorted({c for r in config.rules for c in r.cameras} - known):
                say(False, f"a rule names camera {name!r}, which doesn't exist")
        except FAILURES as e:
            say(False, f"Frigate at {config.frigate.url}: {e}")
    else:
        print("--    no [frigate] in the config; only POST /api/alert can take over the screen")
    app = Doorframe(config)
    for camera in config.cameras:
        try:
            app.snapshot(camera.name, 180)
            say(True, f"camera {camera.name}: still pictures")
        except FAILURES as e:
            say(False, f"camera {camera.name}: {e}")
    if config.photos:
        count = len(find(Path(config.photos.folder).expanduser()))
        say(count > 0, f"{count} photos in {config.photos.folder}")
    if config.weather:
        try:
            now = weather.fetch(config.weather)["now"]
            say(True, f"weather: {now['text'].lower() or 'unknown'}, {now['temp']}°")
        except FAILURES as e:
            say(False, f"weather: {e}")
    for item in config.checks:
        up = answers(item)
        print(("ok    " if up else "down  ") + f"check {item.name}")
    return 0 if good else 1
