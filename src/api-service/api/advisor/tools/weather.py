"""Forecast for the hours of the ride, from Open-Meteo (free for non-commercial use, CC BY 4.0, no key)."""
from datetime import datetime, timedelta

import httpx
from google.genai import types

from api.advisor.tools import Tool, ToolContext, ToolResult, ride
from api.logging import log_event

URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = ("temperature_2m", "apparent_temperature", "precipitation_probability", "precipitation", "wind_speed_10m",
          "wind_gusts_10m", "weather_code")
SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow",
       73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers", 82: "heavy showers",
       85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm", 96: "thunderstorm with hail",
       99: "thunderstorm with hail"}


def _range(values, unit):
    low, high = round(min(values)), round(max(values))
    return f"{low} {unit}" if low == high else f"{low} to {high} {unit}"


def _run(args: dict, ctx: ToolContext) -> ToolResult:
    start, end = ride.window(args, ctx)
    lat, lon = ride.middle(ctx)
    try:
        response = httpx.get(URL, timeout=8, params={
            "latitude": round(lat, 2), "longitude": round(lon, 2),      # about 1 km: enough for weather, less revealing
            "hourly": ",".join(HOURLY), "timezone": str(start.tzinfo),
            "start_date": start.date().isoformat(), "end_date": end.date().isoformat()})
        response.raise_for_status()
        hourly = response.json()["hourly"]
        first = start.replace(minute=0, second=0, microsecond=0, tzinfo=None)
        last = (end.replace(tzinfo=None) + timedelta(minutes=59)).replace(minute=0, second=0, microsecond=0)
        hours = [i for i, t in enumerate(hourly["time"]) if first <= datetime.fromisoformat(t) <= last]
        values = {name: [hourly[name][i] for i in hours] for name in HOURLY}
        if not hours or any(v is None for series in values.values() for v in series):
            return ToolResult.failed("out_of_range", "No forecast for that time", "No forecast for the time of the ride.")
    except Exception as error:
        log_event("advisor_tool_failed", "Advisor tool failed", severity="WARNING", tool="get_weather",
                  error_type=type(error).__name__)
        return ToolResult.failed("weather_unavailable", "The weather forecast is unavailable",
                                 "The weather service did not answer.")
    facts = [
        ["Ride time", f"{start:%H:%M} to {end:%H:%M}"],
        ["Temperature", _range(values["temperature_2m"], "°C")],
        ["Feels like", _range(values["apparent_temperature"], "°C")],
        ["Wind", f"{_range(values['wind_speed_10m'], 'km/h')}, gusts up to {round(max(values['wind_gusts_10m']))} km/h"],
        ["Chance of rain", f"{round(max(values['precipitation_probability']))}%"],
        ["Sky", SKY.get(max(values["weather_code"]), "unsettled")],
    ]
    if sum(values["precipitation"]) > 0:
        facts.append(["Rain or snow", f"{sum(values['precipitation']):.1f} mm"])
    summary = (f"Weather {start:%H:%M}–{end:%H:%M}: {facts[1][1]}, feels like {facts[2][1]}, "
               f"{facts[5][1]}, rain chance {facts[4][1]}.")
    return ToolResult(data={"forecast": dict(facts), "assumed_speed_kmh": ride.speed(ctx)}, summary=summary, scores=facts,
                      sources=[ride.source("open-meteo", "Weather forecast by Open-Meteo.com", "https://open-meteo.com/")])


tool = Tool(
    declaration=types.FunctionDeclaration(
        name="get_weather",
        description="Weather forecast for the hours of the ride on the chosen route: temperature, feels-like, wind, rain. "
                    "Call it for anything about weather, clothing, rain, wind or whether to set off.",
        parameters={"type": "object", "properties": {"start_in_minutes": ride.START_ARGUMENT}}),
    run=_run, key="weather", starting="Checking the weather for your ride…", timeout_s=10, topic="weather")
