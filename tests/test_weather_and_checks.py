import http.server
import threading
from urllib.parse import parse_qs, urlsplit

from doorframe import weather
from doorframe.checks import CheckList, answers
from doorframe.config import Check, Weather

HOURS = [f"2026-03-01T{h:02}:00" for h in range(9, 22)]
ANSWER = {
    "current": {"temperature_2m": 9.6, "apparent_temperature": 7.2, "weather_code": 61, "is_day": 1, "wind_speed_10m": 14.4},
    "hourly": {"time": HOURS, "temperature_2m": [9.6] * 13, "weather_code": [3] * 13,
               "precipitation_probability": [40] * 12 + [None], "is_day": [1] * 9 + [0] * 4},
    "daily": {"time": ["2026-03-01", "2026-03-02"], "weather_code": [61, 0], "temperature_2m_max": [11.2, 13.8],
              "temperature_2m_min": [3.1, None], "precipitation_probability_max": [80, 0]},
}


def test_the_forecast_is_reduced_to_what_shows():
    w = weather.simplify(ANSWER, "metric")
    assert w["now"] == {"temp": 10, "feels": 7, "wind": 14, "wind_unit": "km/h", "day": True,
                        "text": "Light rain", "icon": "rain"}
    assert len(w["hours"]) == 10 and w["hours"][0]["time"] == "2026-03-01T10:00"
    assert w["days"][1]["high"] == 14 and w["days"][1]["low"] is None


def test_units_and_place_are_asked_for():
    query = parse_qs(urlsplit(weather.address(Weather(40.0, -75.5, "us"))).query)
    assert query["temperature_unit"] == ["fahrenheit"] and query["longitude"] == ["-75.5"]


def test_an_unknown_code_is_not_an_error():
    assert weather.describe(1234)["icon"] == "cloud"


def test_a_check_flips_only_after_a_second_try():
    results = iter([True, False, True, False, False])
    checks = CheckList((Check("NAS", tcp="192.0.2.1:80"),), ask=lambda c: next(results), pause=lambda s: None)
    assert checks.look(1) and checks.list() == [{"name": "NAS", "up": True, "since": 1}]
    assert not checks.look(2)
    assert checks.look(3) and checks.list() == [{"name": "NAS", "up": False, "since": 3}]


def test_what_counts_as_up():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(int(self.path[1:]))
            self.end_headers()

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_port
    assert answers(Check("a", tcp=f"127.0.0.1:{port}"))
    assert [answers(Check("a", http=f"http://127.0.0.1:{port}/{code}")) for code in (200, 401, 503)] == [True, True, False]
    server.shutdown()
    server.server_close()
    assert not answers(Check("a", tcp=f"127.0.0.1:{port}"))
