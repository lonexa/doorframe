#!/usr/bin/env python3
"""Takes the README's pictures from a running "doorframe demo". Needs Playwright and ffmpeg.

    doorframe demo --port 8098 &
    python scripts/screenshots.py http://127.0.0.1:8098
"""

import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

DOCS = Path(__file__).resolve().parent.parent / "docs"
url = sys.argv[1]

with sync_playwright() as p, tempfile.TemporaryDirectory() as frames:
    browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    page = browser.new_page(viewport={"width": 1280, "height": 720})
    for name in ("weather", "cameras"):
        page.goto(f"{url}/?pages={name}")
        page.wait_for_timeout(2500)
        expect(page.locator("#alert")).to_be_hidden(timeout=40000)
        page.wait_for_timeout(1200)
        page.screenshot(path=DOCS / f"{name}.png")
    page.goto(f"{url}/?pages=photos")
    expect(page.locator("#photos img.on")).to_have_count(1)
    page.wait_for_timeout(2000)
    title = page.locator("#alert-title")
    expect(title).to_contain_text("Someone", timeout=90000)
    expect(page.locator("#alert")).to_be_hidden(timeout=40000)
    # The GIF: from a few seconds before the next visitor to just after. The cat in between must not take the screen.
    shots, seen = [], 0
    for _ in range(700):
        path = Path(frames, f"{len(shots):04}.jpg")
        page.screenshot(path=path, type="jpeg", quality=90)
        shots.append(path)
        on = page.locator("#alert").is_visible() and "Someone" in title.inner_text()
        if on:
            seen += 1
        elif seen:
            break
        page.wait_for_timeout(200)
    first = len(shots) - seen - 1
    keep = shots[max(0, first - 9):] + shots[-1:] * 5
    listing = Path(frames, "list.txt")
    listing.write_text("".join(f"file '{f}'\nduration 0.2\n" for f in keep))
    look = "fps=5,scale=800:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=bayer:bayer_scale=4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", listing, "-vf", look, DOCS / "demo.gif"],
                   check=True)
    browser.close()
