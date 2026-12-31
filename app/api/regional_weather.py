"""Read-only regional reference. The bound snapshot supplies only the query area."""
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Response

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.data_sources.online import HttpxTransport, OpenMeteoAdapter
from app.data_sources.snapshots import load_sector_snapshot
from app.models.contracts import RegionalWeather
from app.sector_ingest import _open_meteo_weather

regional_weather_router = APIRouter()
_UNITS = {
    "temperature_2m": "°C", "relative_humidity_2m": "%", "precipitation": "mm",
    "wind_speed_10m": "km/h", "wind_gusts_10m": "km/h", "wind_direction_10m": "°",
}


@regional_weather_router.get("/sectors/{sector_id}/weather", response_model=RegionalWeather)
def regional_weather(sector_id: str, snapshot_id: str, response: Response,
                     settings: Settings = Depends(get_settings)) -> RegionalWeather:
    response.headers["Cache-Control"] = "no-store"
    snapshot = load_sector_snapshot(Path(settings.snapshot_root), sector_id, snapshot_id)
    adapter = OpenMeteoAdapter(HttpxTransport(), settings.open_meteo_url, history_days=0)
    result = adapter.fetch(snapshot.manifest["bbox"], retries=0, timeout=settings.request_timeout_seconds)
    if result.payload is None:
        raise ApiError("REGIONAL_WEATHER_OFFLINE", "地区气象暂时无法连接，请稍后刷新", {}, 503)
    try:
        raw = result.payload.json()
        current, units = raw["current"], raw["current_units"]
        for field, unit in _UNITS.items():
            if field == "wind_gusts_10m" and current.get(field) is None:
                continue
            if type(current[field]) not in (int, float) or units[field] != unit:
                raise ValueError
        values = _open_meteo_weather(raw)
        model_time = datetime.fromisoformat(values["observed_at"].replace("Z", "+00:00"))
        fetched = datetime.now(UTC)
        expires = model_time + timedelta(minutes=min(settings.weather_freshness_minutes, 30))
        if not model_time <= fetched < expires:
            raise ApiError("REGIONAL_WEATHER_STALE", "气象资料已过期或时间异常，请稍后刷新", {}, 503)
        return RegionalWeather(
            sector_id=sector_id, snapshot_id=snapshot_id, model_time=model_time, fetched_at=fetched,
            expires_at=expires, interval_seconds=current["interval"], temperature_c=values["temperature_c"],
            relative_humidity_pct=values["relative_humidity_pct"], wind_speed_mps=values["wind_speed_mps"],
            gust_mps=values.get("gust_mps"), wind_direction_deg=values["wind_direction_deg"],
            precipitation_mm=values["precipitation_mm"],
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise ApiError("REGIONAL_WEATHER_INVALID", "地区气象数据缺失或格式异常，请稍后刷新", {}, 502) from None
