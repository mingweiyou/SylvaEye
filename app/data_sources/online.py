from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Protocol


class Transport(Protocol):
    def request(self, method: str, url: str, *, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None, data: str | None = None, timeout: float) -> Any: ...


@dataclass
class SourceResult:
    name: str
    payload: Any
    status: str = "fresh"
    attempts: int = 1
    error: str | None = None


class HttpxTransport:
    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        import httpx
        with httpx.Client(timeout=kwargs.pop("timeout")) as client:
            return client.request(method, url, **kwargs)


def fetch_with_retry(name: str, request: Any, retries: int, timeout: float) -> SourceResult:
    attempts = 0
    last_error = "unknown"
    for attempts in range(1, retries + 2):
        try:
            response = request(timeout=timeout)
            if response.status_code >= 500:
                raise RuntimeError(f"HTTP_{response.status_code}")
            if response.status_code >= 400:
                return SourceResult(name, None, "unavailable", attempts, f"HTTP_{response.status_code}")
            return SourceResult(name, response, "fresh", attempts)
        except Exception as exc:
            if "timeout" in type(exc).__name__.lower() or any(x in str(exc).lower() for x in ("timeout", "timed out")):
                last_error = "timeout"
            elif isinstance(exc, RuntimeError) and str(exc).startswith("HTTP_") and str(exc)[5:].isdigit():
                last_error = str(exc)
            else:
                last_error = "transport_unavailable"
            if attempts >= retries + 1:
                return SourceResult(name, None, "timeout" if "timeout" in last_error.lower() else "unavailable", attempts, last_error)
            time.sleep(0)
    return SourceResult(name, None, "unavailable", attempts, last_error)


class ElevationAdapter:
    def __init__(self, transport: Transport, url: str, batch_size: int = 100):
        self.transport, self.url, self.batch_size = transport, url, min(100, max(1, batch_size))

    def fetch(self, coordinates: list[tuple[float, float]], retries: int, timeout: float) -> SourceResult:
        samples: list[float] = []
        attempts = 0
        for start in range(0, len(coordinates), self.batch_size):
            batch = coordinates[start:start + self.batch_size]
            result = fetch_with_retry("dem", lambda timeout, batch=batch: self.transport.request("GET", self.url, params={"latitude": ",".join(str(lat) for lat, _ in batch), "longitude": ",".join(str(lon) for _, lon in batch)}, timeout=timeout), retries, timeout)
            attempts += result.attempts
            if result.payload is None:
                return SourceResult("dem", None, result.status, attempts, result.error)
            try:
                payload = result.payload.json()
                elevations = payload["elevation"]
                if not isinstance(elevations, list) or len(elevations) != len(batch):
                    raise ValueError("elevation_sample_count_mismatch")
                batch_values = [float(value) for value in elevations]
                if any(not (-500 <= value <= 9000) for value in batch_values):
                    raise ValueError("invalid_elevation_value")
                samples.extend(batch_values)
            except (TypeError, ValueError, KeyError, AttributeError) as exc:
                return SourceResult("dem", None, "unavailable", attempts, str(exc))
        return SourceResult("dem", samples, "fresh", attempts)


class OpenMeteoAdapter:
    def __init__(self, transport: Transport, url: str, history_days: int = 10):
        self.transport, self.url, self.history_days = transport, url, history_days

    def fetch(self, bbox: dict[str, float], retries: int, timeout: float) -> SourceResult:
        params = {
            "latitude": (bbox["south"] + bbox["north"]) / 2,
            "longitude": (bbox["west"] + bbox["east"]) / 2,
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_gusts_10m,wind_direction_10m,precipitation",
            "daily": "precipitation_sum",
            "past_days": self.history_days,
            "forecast_days": 1,
            "timezone": "UTC",
        }
        return fetch_with_retry("weather", lambda timeout: self.transport.request("GET", self.url, params=params, timeout=timeout), retries, timeout)


class FirmsAdapter:
    def __init__(self, transport: Transport, url: str, token_env: str = "FIRMS_API_TOKEN", datasets: tuple[str, ...] = ("VIIRS_NOAA20_NRT", "MODIS_NRT"), archive_days: int = 1825, recent_days: int = 10):
        self.transport, self.url, self.token_env = transport, url, token_env
        self.datasets, self.archive_days, self.recent_days = datasets, archive_days, recent_days

    def fetch(self, bbox: dict[str, float], retries: int, timeout: float) -> SourceResult:
        token = os.getenv(self.token_env)
        if not token:
            return SourceResult("firms", None, "unavailable", 0, "missing_token")
        results: list[dict[str, Any]] = []
        attempts = 0
        errors = []
        for dataset in self.datasets:
            for window, days in (("recent", self.recent_days), ("history", self.archive_days)):
                result = fetch_with_retry("firms", lambda timeout, dataset=dataset, window=window, days=days: self.transport.request("GET", self.url, headers={"Authorization": f"Bearer {token}"}, params={"bbox": bbox, "dataset": dataset, "window": window, "days": days}, timeout=timeout), retries, timeout)
                attempts += result.attempts
                if result.payload is None:
                    errors.append(result.error or result.status)
                    continue
                results.append({"dataset": dataset, "window": window, "payload": result.payload})
        # Several satellite products and time windows can report the same failure.
        reasons = sorted(set(errors))
        reason = "_and_".join(reasons) or None
        if not results:
            return SourceResult("firms", None, "unavailable", attempts, reason)
        return SourceResult("firms", results, "fresh" if not errors else "degraded", attempts, reason)


class OverpassAdapter:
    def __init__(self, transport: Transport, url: str):
        self.transport, self.url = transport, url

    def fetch(self, bbox: dict[str, float], retries: int, timeout: float) -> SourceResult:
        south, west, north, east = (bbox[key] for key in ("south", "west", "north", "east"))
        area = f"({south},{west},{north},{east})"
        query = f"[out:json];(way[landuse=forest]{area};relation[landuse=forest]{area};way[highway~\"^(track|path)$\"]{area};way[natural=water]{area};way[waterway]{area};node[natural=water]{area};node[man_made=tower]{area};way[man_made=tower]{area};);out geom;"
        return fetch_with_retry("osm", lambda timeout: self.transport.request("POST", self.url, data=query, timeout=timeout), retries, timeout)
