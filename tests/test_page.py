"""The page in a real browser. Skipped if Playwright's Chromium isn't installed (playwright install chromium)."""

import os
import time

import pytest
from conftest import eventually

from doorframe.config import Check, Config, Frigate, Page, Photos, Rule, Weather
from doorframe.demo import SCENES, forecast, landscape

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect


@pytest.fixture(scope="module")
def browser():
    try:
        driver = playwright.sync_playwright().start()
        made = driver.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    except Exception as e:   # a missing browser and a missing system library fail in different ways
        if os.environ.get("CI"):
            raise
        pytest.skip(f"no browser: {e}")
    yield made
    made.close()
    driver.stop()


@pytest.fixture
def screen(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 720})
    problems = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.add_init_script("""window.notes = 0;
        const start = OscillatorNode.prototype.start;
        OscillatorNode.prototype.start = function (at) { window.notes++; start.call(this, at); }""")
    yield page
    page.close()
    assert problems == []


def test_a_visitor_takes_the_screen_and_gives_it_back(house, screen):
    screen.goto(house.url)
    expect(screen.locator("#cameras .view")).to_have_count(4)
    visitor = house.frigate_house.appear("front_door", "person")
    expect(screen.locator("#alert")).to_be_visible()
    expect(screen.locator("#alert-title")).to_have_text("Someone · Front door")
    eventually(lambda: screen.evaluate("document.querySelector('#views img').naturalWidth > 0"))
    eventually(lambda: screen.evaluate("window.notes") == 8)   # one chime: two bells of four tones
    expect(screen.locator("#cameras .view")).to_have_count(0)   # nothing is fetched for what can't be seen
    house.frigate_house.leave(visitor)
    expect(screen.locator("#alert-note")).to_have_text("just left")
    expect(screen.locator("#alert")).to_be_hidden()
    expect(screen.locator("#cameras .view")).to_have_count(4)


def test_a_blocked_chime_asks_for_a_tap(house, screen):
    screen.add_init_script("""let tapped = false;
        addEventListener("click", () => { tapped = true; }, true);
        Object.defineProperty(AudioContext.prototype, "state", { get: () => (tapped ? "running" : "suspended") });""")
    screen.goto(house.url)
    expect(screen.locator("#cameras")).to_be_visible()
    house.board.message("Doorbell", "", "", 1, "always", time.time())
    expect(screen.locator("#notes")).to_have_text("Tap for sound")
    assert screen.evaluate("window.notes") == 0
    expect(screen.locator("#alert")).to_be_hidden()
    screen.mouse.click(600, 400)
    expect(screen.locator("#notes")).to_have_text("")
    assert screen.evaluate("window.notes") == 8


def test_two_cameras_share_the_screen_and_a_tap_clears_it(house, screen):
    screen.goto(house.url)
    object.__setattr__(house.board.rules[0], "labels", ("person", "car"))
    house.frigate_house.appear("front_door", "person", sub_label="Robin")
    house.frigate_house.appear("driveway", "car")
    expect(screen.locator("#views .view")).to_have_count(2)
    expect(screen.locator("#alert-title")).to_have_text("Robin, car · Front door, Driveway")
    screen.mouse.click(600, 400)
    expect(screen.locator("#alert")).to_be_hidden()


def test_a_message_is_text_and_not_html(house, screen):
    screen.goto(house.url)
    expect(screen.locator("#cameras")).to_be_visible()
    house.board.message("<img src=x onerror=alert(1)>", "", "", 30, "never", time.time())
    expect(screen.locator("#views .words")).to_have_text("<img src=x onerror=alert(1)>")
    assert screen.evaluate("window.notes") == 0


def test_pages_turn_and_say_what_is_down(start, screen, tmp_path):
    landscape(SCENES[0], (640, 360)).save(tmp_path / "a.jpg")
    app = start(Config(port=0, photos=Photos(str(tmp_path), 5), weather=Weather(0, 0),
                       checks=(Check("Media server", tcp="127.0.0.1:1"),),
                       pages=(Page("photos", 60), Page("weather", 60), Page("checks", 60))), forecast)
    app.checks.pause = lambda s: None
    eventually(lambda: app.state()["checks"][0]["up"] is False and app.photos.available and app.fresh_weather())
    screen.goto(app.url)
    expect(screen.locator("#photos img.on")).to_have_count(1)
    expect(screen.locator("#notes")).to_have_text("Media server is down")
    expect(screen.locator("#corner-temp")).to_have_text("14°")
    screen.keyboard.press("ArrowRight")
    expect(screen.locator("#weather")).to_be_visible()
    expect(screen.locator("#now-words")).to_have_text("Partly cloudy")
    expect(screen.locator(".hour")).to_have_count(10)
    screen.keyboard.press("ArrowRight")
    expect(screen.locator(".tile.down")).to_contain_text("Down since")
    screen.goto(app.url + "/?pages=weather")
    expect(screen.locator("#weather")).to_be_visible()


def test_quiet_hours_dim_the_screen_but_a_visitor_still_shows(house, screen, monkeypatch):
    from doorframe.config import Quiet
    object.__setattr__(house.config, "quiet", Quiet("00:00", "23:59", "clock"))
    monkeypatch.setattr(house, "is_quiet", lambda: True)
    screen.goto(house.url)
    expect(screen.locator("#night")).to_be_visible()
    house.frigate_house.appear("front_door", "person")
    expect(screen.locator("#alert")).to_be_visible()


def test_an_updated_server_reloads_the_page(house, screen):
    screen.goto(house.url)
    expect(screen.locator("#cameras")).to_be_visible()
    house.build = "newer"
    with screen.expect_navigation():
        house.changed()


def test_losing_frigate_is_said_out_loud(frigate, start, screen):
    app = start(Config(port=0, frigate=Frigate(frigate.url), rules=(Rule(),), pages=(Page("cameras", 60),)))
    eventually(app.cameras)
    screen.goto(app.url)
    expect(screen.locator("#cameras")).to_be_visible()
    frigate.close()
    expect(screen.locator("#notes")).to_have_text("Frigate isn't answering")
