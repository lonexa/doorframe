"""The forecast, from Open-Meteo: worldwide, and no account or key for non-commercial use."""

from __future__ import annotations

import json
import time
import urllib.request
from urllib.parse import urlencode

from .config import Weather

API = "https://api.open-meteo.com/v1/forecast"
UNITS = {
    "metric": {"temperature_unit": "celsius", "wind_speed_unit": "kmh"},
    "uk": {"temperature_unit": "celsius", "wind_speed_unit": "mph"},
    "us": {"temperature_unit": "fahrenheit", "wind_speed_unit": "mph"},
}
# WMO weather codes: the words, and which picture to draw.
CODES = {
    0: ("Clear", "clear"), 1: ("Mostly clear", "partly"), 2: ("Partly cloudy", "partly"), 3: ("Cloudy", "cloud"),
    45: ("Fog", "fog"), 48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "rain"), 53: ("Drizzle", "rain"), 55: ("Heavy drizzle", "rain"),
    56: ("Freezing drizzle", "sleet"), 57: ("Freezing drizzle", "sleet"),
    61: ("Light rain", "rain"), 63: ("Rain", "rain"), 65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "sleet"), 67: ("Freezing rain", "sleet"),
    71: ("Light snow", "snow"), 73: ("Snow", "snow"), 75: ("Heavy snow", "snow"), 77: ("Snow grains", "snow"),
    80: ("Light showers", "rain"), 81: ("Showers", "rain"), 82: ("Heavy showers", "rain"),
    85: ("Snow showers", "snow"), 86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorm", "storm"), 96: ("Thunderstorm, hail", "storm"), 99: ("Thunderstorm, hail", "storm"),
}


def address(place: Weather) -> str:
    return API + "?" + urlencode({
        "latitude": place.latitude, "longitude": place.longitude, "timezone": "auto", "forecast_days": 4,
        "forecast_hours": 13, "current": "temperature_2m,apparent_temperature,weather_code,is_day,wind_speed_10m",
        "hourly": "temperature_2m,weather_code,precipitation_probability,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        **UNITS[place.units],
    })


def describe(code) -> dict:
    text, icon = CODES.get(code, ("", "cloud"))
    return {"text": text, "icon": icon}


def _whole(value) -> int | None:
    return None if value is None else round(value)


def simplify(answer: dict, units: str) -> dict:
    """What the page draws. Times stay in the place's own time zone, as Open-Meteo wrote them."""
    now, hourly, daily = answer["current"], answer["hourly"], answer["daily"]
    return {
        "now": {"temp": _whole(now["temperature_2m"]), "feels": _whole(now["apparent_temperature"]),
                "wind": _whole(now["wind_speed_10m"]), "wind_unit": "km/h" if units == "metric" else "mph",
                "day": bool(now["is_day"]), **describe(now["weather_code"])},
        "hours": [{"time": t, "temp": _whole(temp), "rain": rain, "day": bool(day), **describe(code)}
                  for t, temp, rain, day, code in list(zip(
                      hourly["time"], hourly["temperature_2m"], hourly["precipitation_probability"],
                      hourly["is_day"], hourly["weather_code"], strict=True))[1:11]],
        "days": [{"date": d, "high": _whole(high), "low": _whole(low), "rain": rain, **describe(code)}
                 for d, high, low, rain, code in zip(
                     daily["time"], daily["temperature_2m_max"], daily["temperature_2m_min"],
                     daily["precipitation_probability_max"], daily["weather_code"], strict=True)],
    }


def fetch(place: Weather) -> dict:
    request = urllib.request.Request(address(place), headers={"User-Agent": "doorframe"})
    with urllib.request.urlopen(request, timeout=15) as r:
        return simplify(json.load(r), place.units)


def daylight(forecast: dict | None, now: float | None = None) -> bool:
    if forecast:
        return forecast["now"]["day"]
    return 7 <= time.localtime(now).tm_hour < 19
