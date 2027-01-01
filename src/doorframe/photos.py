"""A folder of photos, shuffled, each shrunk to screen size before the browser sees it.

A small board can't decode a 12-megapixel JPEG without stuttering, so the work is done here, a few photos ahead. The
results stay in memory: nothing is written to an SD card, and the photo folder can be read-only."""

from __future__ import annotations

import io
import logging
import os
import random
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

log = logging.getLogger("doorframe.photos")
KINDS = {".jpg", ".jpeg", ".png", ".webp"}
SCREEN = (1920, 1080)
TAKEN, EXIF_BLOCK = 36867, 0x8769


@dataclass(frozen=True)
class Photo:
    id: str
    caption: str
    jpeg: bytes


def find(folder: Path) -> list[Path]:
    """Every photo under the folder, without the thumbnail folders that a NAS or a file manager leaves around."""
    photos = []
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith((".", "@", "#"))]
        photos += [Path(base, f) for f in files if not f.startswith(".") and Path(f).suffix.lower() in KINDS]
    return photos


def prepare(path: Path, fill: bool = True) -> tuple[bytes, str]:
    """A screen-sized JPEG and when it was taken. Photos of another shape get a dim, blurred copy behind them."""
    with Image.open(path) as image:
        taken = image.getexif().get_ifd(EXIF_BLOCK).get(TAKEN, "")
        image.draft("RGB", SCREEN)   # lets the JPEG decoder skip detail that won't be shown
        photo = ImageOps.exif_transpose(image).convert("RGB")
    photo.thumbnail(SCREEN, Image.Resampling.LANCZOS)
    if fill and (photo.width < SCREEN[0] * 0.98 or photo.height < SCREEN[1] * 0.98):
        small = ImageOps.fit(photo, (SCREEN[0] // 8, SCREEN[1] // 8)).filter(ImageFilter.GaussianBlur(9))
        canvas = ImageEnhance.Brightness(small).enhance(0.45).resize(SCREEN, Image.Resampling.BICUBIC)
        scale = min(SCREEN[0] / photo.width, SCREEN[1] / photo.height, 2)
        if scale > 1.02:
            photo = photo.resize((round(photo.width * scale), round(photo.height * scale)), Image.Resampling.LANCZOS)
        canvas.paste(photo, ((SCREEN[0] - photo.width) // 2, (SCREEN[1] - photo.height) // 2))
        photo = canvas
    out = io.BytesIO()
    photo.save(out, "JPEG", quality=86)
    try:
        when = datetime.strptime(str(taken)[:10], "%Y:%m:%d")
        caption = f"{when:%B} {when.year}"
    except ValueError:
        caption = ""
    return out.getvalue(), caption


class PhotoReel:
    AHEAD = 2
    KEEP = 8

    def __init__(self, folder: str, fill: bool = True, rescan: float = 600):
        self.folder = Path(folder).expanduser()
        self.fill = fill
        self.rescan = rescan
        self.paths: list[Path] = []
        self.bag: list[Path] = []
        self.ready: deque[Photo] = deque()
        self.recent: OrderedDict[str, Photo] = OrderedDict()
        self.made = 0
        self.lock = threading.Condition()

    def scan(self) -> int:
        paths = find(self.folder)
        with self.lock:
            fresh = set(paths) - set(self.paths)
            here = set(paths)
            self.paths = paths
            self.bag = [p for p in self.bag if p in here]
            if self.bag:   # new photos join this round; an empty bag is refilled with everything anyway
                self.bag += fresh
                random.shuffle(self.bag)
        return len(paths)

    def _draw(self) -> Path | None:
        """Like dealing cards: every photo comes up once before any comes up twice."""
        with self.lock:
            if not self.bag:
                self.bag = random.sample(self.paths, len(self.paths))
            return self.bag.pop() if self.bag else None

    def prepare_one(self) -> bool:
        path = self._draw()
        if path is None:
            return False
        try:
            jpeg, caption = prepare(path, self.fill)
        except Exception as e:   # Pillow raises many kinds of error for a damaged file; one bad photo is only skipped
            log.warning("skipped %s: %s", path.name, e)
            return False
        with self.lock:
            self.made += 1
            self.ready.append(Photo(f"{self.made:x}", caption, jpeg))
        return True

    def next(self) -> Photo | None:
        with self.lock:
            if self.ready:
                photo = self.ready.popleft()
                self.recent[photo.id] = photo
                while len(self.recent) > self.KEEP:
                    self.recent.popitem(last=False)
            else:   # not keeping up: show an earlier one again
                photo = random.choice(list(self.recent.values())) if self.recent else None
            self.lock.notify_all()
            return photo

    def get(self, id: str) -> Photo | None:
        with self.lock:
            return self.recent.get(id)

    @property
    def available(self) -> bool:
        with self.lock:
            return bool(self.ready or self.recent)

    def run(self, stop: threading.Event, changed=lambda: None) -> None:
        scanned = None
        while not stop.is_set():
            if scanned is None or time.monotonic() - scanned >= self.rescan:
                count = self.scan()
                scanned = time.monotonic()
                if not count:
                    log.warning("no photos in %s", self.folder)
            before = self.available
            with self.lock:
                full = len(self.ready) >= self.AHEAD
                if full:
                    self.lock.wait(5)
            if not full and not self.prepare_one():
                stop.wait(1 if self.paths else 15)
            if self.available != before:
                changed()
