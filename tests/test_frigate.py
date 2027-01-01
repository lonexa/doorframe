import threading

import pytest
from conftest import eventually

from doorframe.config import Frigate
from doorframe.demo import FakeFrigate
from doorframe.frigate import FrigateClient, sighting

# As sent by Frigate 0.18.4, with the parts Doorframe doesn't read left out.
REAL = {"id": "1798435082.657693-nv3gf4", "camera": "front_door", "label": "car", "sub_label": None, "top_score": 0.734,
        "false_positive": False, "start_time": 1798435082.657693, "end_time": None, "active": True, "stationary": False,
        "current_zones": ["walk"], "entered_zones": ["walk"], "score": 0.73}


def test_reading_a_real_event():
    s = sighting(REAL)
    assert (s.id, s.camera, s.label, s.score, s.zones) == ("1798435082.657693-nv3gf4", "front_door", "car", 0.734, {"walk"})
    assert s.moving and not s.over
    assert not sighting({**REAL, "stationary": True}).moving
    assert sighting({**REAL, "end_time": 1798435091.4}).over
    assert sighting({**REAL, "sub_label": ["Robin", 0.9]}).name == "Robin"


def test_a_person_standing_still_is_still_there():
    assert sighting({**REAL, "label": "person", "stationary": True}).moving


def test_events_from_the_list_name_things_differently():
    s = sighting({"id": "1", "camera": "a", "label": "person", "zones": ["porch"], "end_time": None, "data": {"top_score": 0.9}})
    assert s.score == 0.9 and s.zones == {"porch"}


def test_cameras_are_ordered_named_and_matched_to_streams(frigate, monkeypatch):
    monkeypatch.setattr(frigate, "config", lambda: {
        "go2rtc": {"streams": {"door_main": [], "yard": []}},
        "cameras": {"yard": {"enabled": True, "ui": {"order": 2}, "live": {"streams": {}}},
                    "front_door": {"enabled": True, "ui": {"order": 1}, "live": {"streams": {"Main": "door_main"}}},
                    "shed": {"enabled": True, "ui": {"order": 3}, "friendly_name": "The shed",
                             "live": {"streams": {"shed": "shed"}}},
                    "old": {"enabled": False}}})
    found = FrigateClient(Frigate(frigate.url)).cameras()
    assert [(c.name, c.title, c.stream) for c in found] == [
        ("front_door", "Front door", "door_main"), ("yard", "Yard", "yard"), ("shed", "The shed", "")]
    chosen = FrigateClient(Frigate(frigate.url, cameras=("shed", "nope", "yard"), live=False)).cameras()
    assert [(c.name, c.stream) for c in chosen] == [("shed", ""), ("yard", "")]


@pytest.fixture
def followed():
    made = []

    def go(settings):
        client, stop = FrigateClient(settings), threading.Event()
        log = {"seen": [], "states": [], "ids": []}
        threading.Thread(target=client.follow, daemon=True, args=(
            log["seen"].append, log["ids"].append, lambda up, e: log["states"].append(up), stop)).start()
        made.append(stop)
        return client, log
    yield go
    for stop in made:
        stop.set()


def test_the_feed_reconnects_and_catches_up(frigate, followed):
    _, log = followed(Frigate(frigate.url))
    eventually(lambda: log["states"] == [True])
    first = frigate.appear("front_door", "person")
    eventually(lambda: [s.id for s in log["seen"]] == [first])
    frigate.leave(first, tell=False)
    second = frigate.appear("driveway", "person")
    frigate.drop_feeds()
    eventually(lambda: log["states"] == [True, False, True])
    assert log["ids"][-1] == {second}
    assert log["seen"][-1].id == second


def test_signing_in_and_signing_in_again(followed):
    fake = FakeFrigate(user="wall", password="invented")
    try:
        client, log = followed(Frigate(fake.url, "wall", "invented"))
        eventually(lambda: log["states"] == [True])
        assert client.snapshot("front_door", 90)[1] == "image/jpeg"
        fake.cookie = "second"   # the login ran out
        assert client.snapshot("front_door", 90)[1] == "image/jpeg"
        fake.drop_feeds()
        eventually(lambda: log["states"] == [True, False, True])
        _, wrong = followed(Frigate(fake.url, "wall", "wrong"))
        eventually(lambda: wrong["states"] == [False])
    finally:
        fake.close()
