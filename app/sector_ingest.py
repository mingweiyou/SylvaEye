from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pyproj import Geod, Transformer

from app.core.config import Settings
from app.core.errors import ApiError
from app.data_sources.online import (
    ElevationAdapter,
    FirmsAdapter,
    HttpxTransport,
    OpenMeteoAdapter,
    OverpassAdapter,
)
from app.data_sources.snapshots import not_ready, SnapshotData, load_sector_snapshot, persist_online_snapshot, validate_dem


def terrain_metrics(dem: dict[str, Any], spacing_m: float) -> dict[str, Any]:
    values, relief = validate_dem(dem)
    rows, cols = len(values), len(values[0])
    slopes: list[list[float]] = []
    aspects: list[list[float | None]] = []
    for r in range(rows):
        slope_row: list[float] = []
        aspect_row: list[float | None] = []
        for c in range(cols):
            left = values[r][c - 1] if c > 0 else values[r][c]
            right = values[r][c + 1] if c < cols - 1 else values[r][c]
            up = values[r - 1][c] if r > 0 else values[r][c]
            down = values[r + 1][c] if r < rows - 1 else values[r][c]
            dz_dx = (right - left) / (spacing_m * (2 if 0 < c < cols - 1 else 1))
            dz_dy = (down - up) / (spacing_m * (2 if 0 < r < rows - 1 else 1))
            magnitude = math.hypot(dz_dx, dz_dy)
            slope_row.append(math.degrees(math.atan(magnitude)))
            aspect_row.append(None if magnitude == 0 else math.degrees(math.atan2(dz_dy, -dz_dx)) % 360)
        slopes.append(slope_row)
        aspects.append(aspect_row)
    return {"elevation_min_m": min(map(min, values)), "elevation_max_m": max(map(max, values)), "relief_m": relief, "slope_deg": slopes, "aspect_deg": aspects, "grid_spacing_m": spacing_m}


def weather_freshness(weather: dict[str, Any], now: datetime, threshold_minutes: int) -> str:
    if not isinstance(weather.get("observed_at"), str):
        raise ApiError("WEATHER_UNAVAILABLE", "缺少气象观测时间，无法判断时效", {}, 503)
    observed = datetime.fromisoformat(weather["observed_at"].replace("Z", "+00:00")).astimezone(UTC)
    age_minutes = (now.astimezone(UTC) - observed).total_seconds() / 60
    return "fresh" if 0 <= age_minutes <= threshold_minutes else "stale"


def simplified_fwi(weather: dict[str, Any]) -> int:
    required = ("temperature_c", "relative_humidity_pct", "wind_speed_mps", "precipitation_mm")
    if any(key not in weather for key in required):
        raise ApiError("INVALID_WEATHER", "天气缺少 FWI 必需字段", {"missing": [key for key in required if key not in weather]}, 422)
    numeric = (*required, *(("consecutive_dry_days",) if "consecutive_dry_days" in weather else ()))
    if (any(type(weather[k]) not in (int, float) or not math.isfinite(weather[k]) for k in numeric)
            or not 0 <= weather["relative_humidity_pct"] <= 100
            or weather["wind_speed_mps"] < 0 or weather["precipitation_mm"] < 0):
        raise ApiError("INVALID_WEATHER", "气象值缺失、非有限或超出范围，无法计算简化 FWI", {}, 422)
    score = float(weather["temperature_c"]) * 0.04 + (100 - float(weather["relative_humidity_pct"])) * 0.03 + float(weather["wind_speed_mps"]) * 0.08 - float(weather["precipitation_mm"]) * 0.2
    if "consecutive_dry_days" in weather:
        score += .1*min(10,max(0,float(weather["consecutive_dry_days"])))
    return max(1, min(5, int(score // 2) + 1))


def risk_grid(terrain: dict[str, Any], fwi_level: int, firms: list[dict[str, Any]], bounds: dict[str, float] | None = None, dem: dict[str, Any] | None = None) -> list[list[float]]:
    slopes = terrain["slope_deg"]
    rows, cols = len(slopes), len(slopes[0])
    max_slope = max(1.0, max(map(max, slopes)))
    slope_norm = [[min(1.0, max(0.0, float(value) / max_slope)) for value in row] for row in slopes]
    fwi_norm = min(1.0, max(0.0, (fwi_level - 1) / 4))
    projected_grid = dem if dem and all(key in dem for key in ("grid_projected_crs", "grid_x_min", "grid_y_max", "grid_spacing_projected_m")) else None
    to_grid = Transformer.from_crs("EPSG:4326", projected_grid["grid_projected_crs"], always_xy=True) if projected_grid else None
    weights: dict[tuple[int, int], float] = {}
    for item in firms:
        if item.get("_window", item.get("window", "history")) != "history":
            continue
        if "_grid_row" in item and "_grid_col" in item:
            row, col = int(item["_grid_row"]), int(item["_grid_col"])
            if not 0 <= row < rows or not 0 <= col < cols:
                continue
        elif "latitude" in item and "longitude" in item and projected_grid:
            x, y = to_grid.transform(float(item["longitude"]), float(item["latitude"]))
            spacing = float(projected_grid["grid_spacing_projected_m"])
            col = int((x - float(projected_grid["grid_x_min"])) / spacing + 0.5)
            row = int((float(projected_grid["grid_y_max"]) - y) / spacing + 0.5)
            if not 0 <= row < rows or not 0 <= col < cols:
                continue
        elif bounds and "latitude" in item and "longitude" in item:
            latitude, longitude = float(item["latitude"]), float(item["longitude"])
            if not bounds["south"] <= latitude <= bounds["north"] or not bounds["west"] <= longitude <= bounds["east"]:
                continue
            row = int((bounds["north"] - latitude) / (bounds["north"] - bounds["south"]) * (rows - 1) + 0.500000001)
            col = int((longitude - bounds["west"]) / (bounds["east"] - bounds["west"]) * (cols - 1) + 0.500000001)
        else:
            continue
        cell = (row, col)
        weights[cell] = weights.get(cell, 0.0) + 1.0 + min(1.0, float(item.get("frp") or 0) / 10.0)
    maximum_weight = max(weights.values(), default=1.0)
    fuel_factor = 0.5
    return [[min(1.0, max(0.0, 0.40 * fwi_norm + 0.30 * slope_norm[r][c] + 0.20 * weights.get((r, c), 0.0) / maximum_weight + 0.10 * fuel_factor)) for c in range(len(row))] for r, row in enumerate(slopes)]


def _response_payload(response: Any) -> Any:
    return response.json() if callable(getattr(response, "json", None)) else response


def _open_meteo_weather(payload: Any) -> dict[str, Any]:
    current = payload.get("current") if isinstance(payload, dict) else None
    if not isinstance(current, dict):
        raise ValueError("missing_current_weather")
    observed_at = current.get("time")
    required = {
        "temperature_c": current.get("temperature_2m"),
        "relative_humidity_pct": current.get("relative_humidity_2m"),
        "wind_speed_mps": current.get("wind_speed_10m"),
        "wind_direction_deg": current.get("wind_direction_10m"),
        "precipitation_mm": current.get("precipitation"),
    }
    if not isinstance(observed_at, str) or any(value is None for value in required.values()):
        raise ValueError("incomplete_current_weather")
    parsed_time = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    if parsed_time.tzinfo is None:
        offset_seconds = int(payload.get("utc_offset_seconds", 0)) if isinstance(payload, dict) else 0
        parsed_time = parsed_time.replace(tzinfo=UTC) - timedelta(seconds=offset_seconds)
    observed_at = parsed_time.astimezone(UTC).isoformat().replace("+00:00", "Z")
    weather = {key: float(value) for key, value in required.items() if value is not None}
    if not all(math.isfinite(v) for v in weather.values()) or weather["wind_speed_mps"] < 0:
        raise ValueError("invalid_weather_value")
    weather["wind_speed_mps"] /= 3.6
    raw_gust = current.get("wind_gusts_10m")
    if raw_gust is not None:
        gust_mps = float(raw_gust) / 3.6
        if not math.isfinite(gust_mps) or gust_mps < 0:
            raise ValueError("invalid_wind_gust")
        weather["gust_mps"] = gust_mps
    daily = payload.get("daily", {}) if isinstance(payload, dict) else {}
    rain = daily.get("precipitation_sum", []) if isinstance(daily, dict) else []
    dry_days = 0
    for amount in reversed(rain[:-1] if rain else []):
        if amount is None or float(amount) >= 1.0:
            break
        dry_days += 1
    if not 0 <= weather["relative_humidity_pct"] <= 100 or weather["precipitation_mm"] < 0 or not 0 <= weather["wind_direction_deg"] <= 360:
        raise ValueError("invalid_current_weather")
    fetched_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    return {"observed_at": observed_at, **weather, "consecutive_dry_days": dry_days, "source": "open_meteo", "fetched_at": fetched_at}


def _firms_rows(payload: Any) -> list[dict[str, Any]]:
    if hasattr(payload, "text"):
        content = payload.text
    elif isinstance(payload, str):
        content = payload
    elif isinstance(payload, list):
        return [dict(row) for row in payload if isinstance(row, dict)]
    else:
        raise ValueError("invalid_firms_payload")
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames or not {"latitude", "longitude"}.issubset(reader.fieldnames):
        raise ValueError("invalid_firms_csv")
    rows = []
    for row in reader:
        latitude, longitude = float(row["latitude"]), float(row["longitude"])
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError("invalid_firms_coordinates")
        if row.get("confidence"):
            confidence_value = row["confidence"].strip().lower()
            if confidence_value in {"low", "l"}:
                row["confidence"] = 0.4
            elif confidence_value in {"nominal", "n"}:
                row["confidence"] = 0.7
            elif confidence_value in {"high", "h"}:
                row["confidence"] = 0.9
            else:
                confidence = float(confidence_value)
                row["confidence"] = confidence / 100 if confidence > 1 else confidence
        for field in ("frp", "bright_ti4"):
            row[field] = float(row[field]) if row.get(field) not in (None, "") else None
        rows.append({**row, "latitude": latitude, "longitude": longitude})
    return rows


def _fire_features(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    features = []
    for row in rows:
        properties = {key: value for key, value in row.items() if key not in {"latitude", "longitude"}}
        features.append({"type": "Feature", "properties": properties, "geometry": {"type": "Point", "coordinates": [row["longitude"], row["latitude"]]}})
    return features


def _overpass_features(payload: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    elements = payload.get("elements") if isinstance(payload, dict) else None
    if not isinstance(elements, list):
        raise ValueError("invalid_overpass_payload")
    roads: list[dict[str, Any]] = []
    water: list[dict[str, Any]] = []
    forests: list[dict[str, Any]] = []
    towers: list[dict[str, Any]] = []
    topology: list[dict[str, Any]] = []
    for element in elements:
        if not isinstance(element, dict):
            continue
        tags = element.get("tags") if isinstance(element.get("tags"), dict) else {}
        geometry = None
        if element.get("type") == "node" and isinstance(element.get("lon"), (int, float)) and isinstance(element.get("lat"), (int, float)):
            geometry = {"type": "Point", "coordinates": [element["lon"], element["lat"]]}
        elif element.get("type") in {"way", "relation"} and isinstance(element.get("geometry"), list):
            coords = [[p["lon"], p["lat"]] for p in element["geometry"] if isinstance(p, dict) and isinstance(p.get("lon"), (int, float)) and isinstance(p.get("lat"), (int, float))]
            if len(coords) >= 2:
                geometry = {"type": "LineString", "coordinates": coords}
        if geometry is None:
            continue
        feature = {"type": "Feature", "properties": {"osm_type": element.get("type"), "osm_id": element.get("id"), **tags}, "geometry": geometry}
        if tags.get("landuse") == "forest" or tags.get("natural") == "wood":
            forests.append(feature)
        if tags.get("man_made") == "tower":
            towers.append(feature)
        highway = tags.get("highway")
        if highway in {"track", "path"} and geometry["type"] == "LineString":
            roads.append(feature)
            topology.append({"osm_type": element.get("type"), "osm_id": element.get("id"), "highway": highway, "coordinates": geometry["coordinates"], "length_degrees": sum(math.dist(a, b) for a, b in zip(geometry["coordinates"], geometry["coordinates"][1:]))})
        if tags.get("natural") == "water" or tags.get("waterway") or tags.get("water") or tags.get("amenity") == "drinking_water":
            water.append(feature)
    return roads, water, forests, towers, topology


def _overpass_snapshot(payload: Any, features: tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]) -> dict[str, Any]:
    unique: dict[str, dict[str, Any]] = {}
    for feature in (*features[0], *features[1], *features[2], *features[3]):
        unique[json.dumps(feature, sort_keys=True, ensure_ascii=False)] = feature
    return {"type": "FeatureCollection", "features": list(unique.values())}


def _projected_square(center_lon: float, center_lat: float, width_m: float = 4000.0) -> tuple[int, Transformer, Transformer, float, float, dict[str, float]]:
    zone = int((center_lon + 180) // 6) + 1
    epsg = (32600 if center_lat >= 0 else 32700) + zone
    forward = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    reverse = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    cx, cy = forward.transform(center_lon, center_lat)
    corners = [reverse.transform(cx + dx, cy + dy) for dx in (-width_m / 2, width_m / 2) for dy in (-width_m / 2, width_m / 2)]
    bounds = {"west": min(p[0] for p in corners), "south": min(p[1] for p in corners), "east": max(p[0] for p in corners), "north": max(p[1] for p in corners)}
    return epsg, forward, reverse, cx, cy, bounds


def _dem_grid(center_lon: float, center_lat: float, adapter: ElevationAdapter, retries: int, timeout: float) -> tuple[dict[str, Any], float, dict[str, float]]:
    epsg, forward, reverse, cx, cy, square_bounds = _projected_square(center_lon, center_lat)
    count, width_m = 46, 4000.0
    spacing = width_m / (count - 1)
    coordinates = [reverse.transform(cx - width_m / 2 + c * spacing, cy + width_m / 2 - r * spacing) for r in range(count) for c in range(count)]
    result = adapter.fetch([(lat, lon) for lon, lat in coordinates], retries, timeout)
    if result.payload is None or result.status != "fresh" or len(result.payload) != count * count:
        raise ValueError(result.error or "incomplete_elevation_grid")
    values = [result.payload[i:i + count] for i in range(0, len(result.payload), count)]
    dem = {"rows": count, "cols": count, "values": values, "unit": "m", "grid_crs": "WGS84", "grid_spacing_m": spacing, "grid_projected_crs": f"EPSG:{epsg}", "grid_x_min": cx - width_m / 2, "grid_y_max": cy + width_m / 2, "grid_spacing_projected_m": width_m / (count - 1), "product": "Copernicus GLO-90"}
    corners = [reverse.transform(cx + dx, cy + dy) for dx in (-width_m / 2, width_m / 2) for dy in (-width_m / 2, width_m / 2)]
    geod = Geod(ellps="WGS84")
    row_dists = [geod.inv(coordinates[r * count][0], coordinates[r * count][1], coordinates[r * count + 1][0], coordinates[r * count + 1][1])[2] for r in (0, count - 1)]
    col_dists = [geod.inv(coordinates[c][0], coordinates[c][1], coordinates[count + c][0], coordinates[count + c][1])[2] for c in (0, count - 1)]
    spacing = sum(row_dists + col_dists) / 4
    bounds = {"west": min(p[0] for p in corners), "south": min(p[1] for p in corners), "east": max(p[0] for p in corners), "north": max(p[1] for p in corners)}
    return dem, spacing, bounds



def _snapshot_features(snapshot: SnapshotData) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    roads, water, forests, towers, topology = [], [], [], [], []
    for feature in snapshot.osm.get("features", []):
        properties = feature.get("properties", {})
        geometry = feature.get("geometry")
        if not isinstance(geometry, dict):
            continue
        kind = str(properties.get("kind", "")).lower()
        if geometry.get("type") in {"LineString", "MultiLineString"} and ("road" in kind or properties.get("highway") in {"track", "path"}):
            roads.append(feature)
        if "water" in kind or properties.get("natural") == "water" or "waterway" in properties:
            water.append(feature)
        if properties.get("landuse") == "forest" or properties.get("natural") == "wood":
            forests.append(feature)
        if properties.get("man_made") == "tower":
            towers.append(feature)
    return roads, water, forests, towers, topology


def _source_state(snapshot: SnapshotData, source: str) -> dict[str, Any]:
    collected_at = snapshot.manifest["files"][source]["collected_at"]
    state = {"source_mode": "snapshot", "status": "historical", "source_time": collected_at,
             "snapshot_time": snapshot.snapshot_time.isoformat().replace("+00:00", "Z"),
             "origin_snapshot_id": snapshot.manifest["snapshot_id"]}
    # A mixed snapshot can be opened again while offline. Keep its original fallback evidence.
    prior = snapshot.manifest.get("fallback_sources", {}).get(source)
    if prior:
        state.update(status="degraded", fallback_reason=prior["fallback_reason"],
                     origin_snapshot_id=prior["origin_snapshot_id"], snapshot_time=prior["snapshot_time"])
    return state


def ingest_snapshot(connection: sqlite3.Connection, settings: Settings, sector_id: str, snapshot_id: str | None = None, request_id: str = "", online: bool = False, transport: Any | None = None) -> dict[str, Any]:
    try:
        snapshot = load_sector_snapshot(Path(settings.snapshot_root), sector_id, snapshot_id)
    except ApiError as error:
        if error.code == "SECTOR_NOT_AVAILABLE":
            not_ready(sector_id, snapshot_id)
        raise
    dem, weather, firms = snapshot.dem, snapshot.weather, snapshot.firms
    roads, water, forests, towers, topology = _snapshot_features(snapshot)
    source_states = {name: _source_state(snapshot, name) for name in ("dem", "weather", "firms", "osm")}
    degradation_reasons = [] if online else [
        f"{name}_online_failed_using_snapshot" for name, state in source_states.items()
        if state["status"] == "degraded"
    ]
    grid_spacing = float(snapshot.manifest["grid_spacing_m"])
    dem_bounds = {key: snapshot.manifest["bbox"][key] for key in ("west", "south", "east", "north")}
    source_metadata: dict[str, Any] = {"snapshot_id": snapshot.manifest["snapshot_id"], "teaching_example": snapshot.teaching_example}
    online_replacements: dict[str, Any] = {}
    online_provenance: dict[str, dict[str, Any]] = {}
    manifest_updates: dict[str, Any] = {}
    if online:
        bbox = snapshot.manifest["bbox"]
        transport = transport or HttpxTransport()
        center_lon = (bbox["west"] + bbox["east"]) / 2
        center_lat = (bbox["south"] + bbox["north"]) / 2
        _, _, _, _, _, bbox = _projected_square(center_lon, center_lat)
        elevation_adapter = ElevationAdapter(transport, settings.elevation_url, settings.elevation_batch_size)
        weather_adapter = OpenMeteoAdapter(transport, settings.open_meteo_url, settings.weather_history_days)
        firms_adapter = FirmsAdapter(transport, settings.firms_url, settings.firms_api_token_env, tuple(settings.firms_datasets), settings.firms_history_days, settings.firms_recent_days)
        osm_adapter = OverpassAdapter(transport, settings.overpass_url)
        fetchers = {
            "dem": lambda: _dem_grid(center_lon, center_lat, elevation_adapter, settings.max_retries, settings.request_timeout_seconds),
            "weather": lambda: weather_adapter.fetch(bbox, settings.max_retries, settings.request_timeout_seconds),
            "firms": lambda: firms_adapter.fetch(bbox, settings.max_retries, settings.request_timeout_seconds),
            "osm": lambda: osm_adapter.fetch(bbox, settings.max_retries, settings.request_timeout_seconds),
        }
        with ThreadPoolExecutor(max_workers=max(1, settings.online_source_concurrency)) as executor:
            futures = {name: executor.submit(fetcher) for name, fetcher in fetchers.items()}
            results = {}
            for name, future in futures.items():
                try:
                    results[name] = future.result()
                except Exception as exc:
                    results[name] = exc
        for source, result in results.items():
            try:
                if isinstance(result, Exception):
                    raise ValueError(str(result))
                if source == "dem":
                    candidate_dem, candidate_spacing, candidate_bounds = result
                    validate_dem(candidate_dem)
                    if candidate_dem["rows"] != len(candidate_dem["values"]) or candidate_dem["cols"] != len(candidate_dem["values"][0]):
                        raise ValueError("invalid_elevation_grid_dimensions")
                    dem, grid_spacing, dem_bounds = candidate_dem, candidate_spacing, candidate_bounds
                    observed = datetime.now(UTC).isoformat().replace("+00:00", "Z")
                    source_metadata["dem"] = {"product": "Copernicus GLO-90", "nominal_resolution_m": 90, "grid_spacing_m": candidate_spacing, "grid_rows": candidate_dem["rows"], "grid_cols": candidate_dem["cols"], "bbox": candidate_bounds, "crs": "EPSG:4326", "source_url": settings.elevation_url, "collected_at": observed}
                    online_replacements["dem"] = candidate_dem
                    online_provenance["dem"] = {"source_url": settings.elevation_url, "collected_at": observed, "license": "教学仿真在线输入", "attribution": "在线接口返回；未作现场验证"}
                    manifest_updates["grid_spacing_m"] = candidate_spacing
                    source_status = "fresh"
                elif result.payload is None or result.status != "fresh":
                    raise ValueError(result.error or "online_unavailable")
                elif source == "weather":
                    candidate = _open_meteo_weather(_response_payload(result.payload))
                    weather = candidate
                    observed = candidate["observed_at"]
                    source_status = weather_freshness(candidate, datetime.now(UTC), settings.weather_freshness_minutes)
                    source_metadata["weather"] = {"source_url": settings.open_meteo_url, "collected_at": candidate["fetched_at"], "history_days": settings.weather_history_days}
                    online_replacements["weather"] = candidate
                    online_provenance["weather"] = {"source_url": settings.open_meteo_url, "collected_at": candidate["fetched_at"], "license": "在线接口条款", "attribution": "Open-Meteo 在线返回；未作现场验证"}
                elif source == "firms":
                    candidate_rows: list[dict[str, Any]] = []
                    for item in result.payload:
                        parsed = _firms_rows(item["payload"])
                        resolution = 375 if "VIIRS" in item["dataset"] else 1000
                        for row in parsed:
                            if any(row.get(field) in (None, "") for field in ("acq_datetime", "confidence", "frp")):
                                raise ValueError("incomplete_firms_row")
                            parsed_time = datetime.fromisoformat(str(row["acq_datetime"]).replace("Z", "+00:00"))
                            if parsed_time.tzinfo is None:
                                raise ValueError("firms_timestamp_without_timezone")
                            row.update({"_window": item["window"], "instrument": item["dataset"], "nominal_resolution_m": resolution})
                        candidate_rows.extend(parsed)
                    firms = candidate_rows
                    recent = [str(row["acq_datetime"]) for row in candidate_rows if row.get("_window") == "recent" and row.get("acq_datetime")]
                    observed = max(recent) if recent else datetime.now(UTC).isoformat().replace("+00:00", "Z")
                    source_status = "fresh"
                    source_metadata["firms"] = {"source_url": settings.firms_url, "collected_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"), "recent_window_days": settings.firms_recent_days, "history_window_days": settings.firms_history_days, "weight_algorithm": "historical_frequency_frp_v1"}
                    online_replacements["firms"] = candidate_rows
                    online_provenance["firms"] = {"source_url": settings.firms_url, "collected_at": source_metadata["firms"]["collected_at"], "license": "FIRMS 接口条款", "attribution": "FIRMS 在线返回；未作现场验证"}
                else:
                    payload = _response_payload(result.payload)
                    if not isinstance(payload.get("elements"), list) or payload.get("remark"):
                        raise ValueError("invalid_overpass_response")
                    online_osm = _overpass_features(payload)
                    roads, water, forests, towers, topology = online_osm
                    observed = datetime.now(UTC).isoformat().replace("+00:00", "Z")
                    source_status = "fresh"
                    source_metadata["osm"] = {"source_url": settings.overpass_url, "collected_at": observed, "license": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"}
                    online_replacements["osm"] = _overpass_snapshot(payload, online_osm)
                    online_provenance["osm"] = {"source_url": settings.overpass_url, "collected_at": observed, "license": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"}
                source_states[source].update({"source_mode": "online", "status": source_status, "source_time": observed})
                for key in ("origin_snapshot_id", "snapshot_time", "fallback_reason"):
                    source_states[source].pop(key, None)
                if getattr(result, "error", None):
                    source_states[source]["fallback_reason"] = result.error
            except (ApiError, TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError) as exc:
                reason = getattr(result, "error", None) or str(exc)
                # Never expose a transport URL (FIRMS embeds credentials) or malformed response data.
                if "timeout" in reason.lower() or "timed out" in reason.lower():
                    reason = "timeout"
                elif not reason or len(reason) > 80 or not reason.replace("_", "").isalnum():
                    reason = "invalid_online_payload"
                source_states[source].update({"status": "degraded", "fallback_reason": reason})
                degradation_reasons.append(f"{source}_online_failed_using_snapshot")
    if online and online_replacements:
        manifest_updates["captured_at"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        if "dem" in online_replacements:
            manifest_updates["bbox"] = dem_bounds
        manifest_updates["fallback_sources"] = {
            name: {key: state[key] for key in ("origin_snapshot_id", "snapshot_time", "fallback_reason")}
            for name, state in source_states.items() if name not in online_replacements
        }
        snapshot = persist_online_snapshot(Path(settings.snapshot_root), snapshot, manifest_updates,
                                           online_replacements, online_provenance)
    for name, state in source_states.items():
        source = snapshot.manifest["files"][name]
        if source.get("status") in {"missing", "unavailable"}:
            state.clear()
            state.update(source_mode="none", status="unavailable", fallback_reason="snapshot_source_missing")
            degradation_reasons.append(f"{name}_unavailable")
        state.update(source_name=source.get("source_name") or source["source_url"],
                     license_attribution=" · ".join(filter(None, [source["license"], source["attribution"]])))
    computed = _compute(dem, weather, firms, grid_spacing, settings.weather_freshness_minutes, dem_bounds)
    manifest = snapshot.manifest
    dem_values, _ = validate_dem(dem)
    fire_points = _fire_features(firms)
    source_metadata.update({"snapshot_id": manifest["snapshot_id"], "manifest": manifest, "sources": source_states, "terrain": computed["terrain"], "risk_grid": computed["risk_grid"], "teaching_example": snapshot.teaching_example})
    serialized = json.dumps({"manifest": manifest, "computed": computed, "weather": weather, "firms": firms, "roads": roads, "water_points": water}, sort_keys=True, ensure_ascii=False).encode()
    checksum = hashlib.sha256(serialized).hexdigest()
    with connection:
        connection.execute("INSERT OR IGNORE INTO forest_sectors (id, name, bbox_json, dem_source, osm_roads_json, water_points_json, captured_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (manifest["sector_id"], manifest["name"], json.dumps(dem_bounds), "online" if source_states["dem"]["source_mode"] == "online" else "teaching_example" if snapshot.teaching_example else "snapshot", json.dumps(roads), json.dumps(water), manifest["captured_at"]))
        connection.execute("INSERT OR IGNORE INTO dem_weather_snapshots (id, sector_id, dem_grid_json, firms_hotspots_json, weather_json, fwi_level, source_metadata_json, fetched_at, checksum) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (manifest["snapshot_id"], manifest["sector_id"], json.dumps(dem), json.dumps(firms), json.dumps(weather), computed["fwi_level"], json.dumps(source_metadata, ensure_ascii=False), datetime.now(UTC).isoformat().replace("+00:00", "Z") if online else manifest["captured_at"], checksum))
    return {"snapshot": snapshot, "computed": computed, "checksum": checksum, "source_states": source_states, "degradation_reasons": degradation_reasons, "weather": weather, "dem_values": dem_values, "dem_bounds": dem_bounds, "elevation": dem, "roads": {"type": "FeatureCollection", "features": roads}, "water_points": {"type": "FeatureCollection", "features": water}, "forest_areas": {"type": "FeatureCollection", "features": forests}, "lookout_towers": {"type": "FeatureCollection", "features": towers}, "road_topology": topology, "fire_points": {"type": "FeatureCollection", "features": fire_points}, "source_metadata": source_metadata}


def _compute(dem: dict[str, Any], weather: dict[str, Any], firms: list[dict[str, Any]], spacing_m: float, freshness_minutes: int, dem_bounds: dict[str, float] | None = None) -> dict[str, Any]:
    now = datetime.now(UTC)
    terrain = terrain_metrics(dem, float(spacing_m))
    fwi = simplified_fwi(weather)
    return {"terrain": terrain, "fwi_level": fwi, "risk_grid": risk_grid(terrain, fwi, firms, dem_bounds, dem), "weather_freshness": weather_freshness(weather, now, freshness_minutes)}


def compute_snapshot(snapshot: SnapshotData, now: datetime | None = None, freshness_minutes: int = 30) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    terrain = terrain_metrics(snapshot.dem, float(snapshot.manifest["grid_spacing_m"]))
    fwi = simplified_fwi(snapshot.weather)
    return {"terrain": terrain, "fwi_level": fwi, "risk_grid": risk_grid(terrain, fwi, snapshot.firms, snapshot.manifest["bbox"], snapshot.dem), "weather_freshness": weather_freshness(snapshot.weather, now, freshness_minutes)}
