from pathlib import Path

import pytest

from doorframe.config import ConfigError, Quiet, Rule, load, parse

ROOT = Path(__file__).parent.parent


def test_the_example_is_valid():
    config = load(ROOT / "doorframe.example.toml")
    assert config.frigate.url == "http://192.0.2.10:5000"
    assert config.rules[0].cameras == ("front_door",)
    assert [p.show for p in config.pages] == ["photos", "weather", "cameras"]


def test_nothing_set_still_works():
    config = parse({}, {})
    assert config.rules == (Rule(labels=("person",)),) and config.listen == "127.0.0.1"


@pytest.mark.parametrize(("data", "message"), [
    ({"frigate": {"url": "http://192.0.2.1", "camera": []}}, "Did you mean cameras"),
    ({"prot": 1}, "Did you mean port"),
    ({"rules": {"labels": ["person"]}}, r"\[\[rules\]\]"),
    ({"rules": [{"labels": "person"}]}, "list of names"),
    ({"rules": [{"when": "noon"}]}, "always, day, night"),
    ({"rules": [{"hold": -1}]}, "negative"),
    ({"pages": [{"show": "photos", "seconds": 0}]}, "more than zero"),
    ({"pages": []}, "at least one"),
    ({"frigate": {"url": "192.0.2.1:5000"}}, "full address"),
    ({"frigate": {"url": "http://192.0.2.1", "user": "wall"}}, "both user and password"),
    ({"frigate": {}}, "needs url"),
    ({"weather": {"latitude": 91, "longitude": 0}}, "out of range"),
    ({"weather": {"latitude": "51", "longitude": 0}}, "must be a number"),
    ({"checks": [{"name": "x"}]}, "either tcp or http"),
    ({"checks": [{"name": "x", "tcp": "nas"}]}, "host:port"),
    ({"quiet": {"start": "25:00"}}, "24-hour"),
    ({"quiet": {"start": "ten"}}, "24-hour"),
    ({"listen": "0.0.0.0"}, "needs a token"),
    ({"listen": "0.0.0.0", "token": "short"}, "too short"),
])
def test_mistakes_are_explained(data, message):
    with pytest.raises(ConfigError, match=message):
        parse(data, {})


def test_secrets_come_from_the_environment():
    config = parse({"listen": "0.0.0.0", "frigate": {"url": "https://192.0.2.1:8971", "user": "wall"}},
                   {"DOORFRAME_TOKEN": "t" * 20, "DOORFRAME_FRIGATE_PASSWORD": "invented"})
    assert config.token == "t" * 20 and config.frigate.password == "invented"
    open_port = parse({"frigate": {"url": "http://192.0.2.1:5000"}}, {"DOORFRAME_FRIGATE_PASSWORD": "left over"})
    assert open_port.frigate.password == ""


def test_a_missing_or_broken_file_is_explained(tmp_path):
    with pytest.raises(ConfigError, match="doorframe.example.toml"):
        load(tmp_path / "none.toml")
    (tmp_path / "bad.toml").write_text("port = = 1")
    with pytest.raises(ConfigError, match="can't read"):
        load(tmp_path / "bad.toml")


def test_quiet_hours_may_cross_midnight():
    night, nap = Quiet("22:00", "07:00"), Quiet("13:00", "14:30")
    assert [night.covers(h * 60) for h in (21, 22, 0, 6, 7)] == [False, True, True, True, False]
    assert [nap.covers(m) for m in (779, 780, 869, 870)] == [False, True, True, False]
