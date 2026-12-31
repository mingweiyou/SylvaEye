from __future__ import annotations

import math
from typing import Any

from app.core.errors import ApiError

ALGORITHM_VERSION = "0.1.0-fr03"
MODEL_VERSION = "simplified_rothermel_v1"


def _finite(value: float, name: str) -> float:
    value = float(value)
    if not math.isfinite(value):
        raise ApiError("VALIDATION_ERROR", f"{name} 必须是有限数值", {"field": name}, 422)
    return value


def validate_assessment_inputs(delta_t_c: float, smoke_conf: float, location: tuple[float, float], wind_ms: float, wind_dir_deg: float, slope_deg: float) -> None:
    delta_t_c = _finite(delta_t_c, "delta_t_c")
    smoke_conf = _finite(smoke_conf, "smoke_conf")
    wind_ms = _finite(wind_ms, "wind_ms")
    wind_dir_deg = _finite(wind_dir_deg, "wind_dir_deg")
    slope_deg = _finite(slope_deg, "slope_deg")
    if not 0 <= smoke_conf <= 1:
        raise ApiError("VALIDATION_ERROR", "smoke_conf 必须在 0 到 1 之间", {"field": "smoke_conf"}, 422)
    if wind_ms < 0 or wind_ms > 60:
        raise ApiError("VALIDATION_ERROR", "wind_ms 必须在 0 到 60 之间", {"field": "wind_ms"}, 422)
    if wind_dir_deg < 0 or wind_dir_deg > 359:
        raise ApiError("VALIDATION_ERROR", "wind_dir_deg 必须在 0 到 359 之间", {"field": "wind_dir_deg"}, 422)
    if slope_deg < 0 or slope_deg > 60:
        raise ApiError("VALIDATION_ERROR", "slope_deg 必须在 0 到 60 之间", {"field": "slope_deg"}, 422)
    if len(location) != 2 or not all(math.isfinite(float(item)) for item in location):
        raise ApiError("VALIDATION_ERROR", "location 必须是有限 WGS84 坐标", {"field": "location"}, 422)
    lon, lat = map(float, location)
    if not -180 <= lon <= 180 or not -90 <= lat <= 90:
        raise ApiError("VALIDATION_ERROR", "location 超出 WGS84 范围", {"field": "location"}, 422)


def triage_dual_band(delta_t_c: float, smoke_conf: float, location: tuple[float, float], wind_ms: float, wind_dir_deg: float, slope_deg: float, registered_burn_id: str | None = None) -> dict[str, Any]:
    validate_assessment_inputs(delta_t_c, smoke_conf, location, wind_ms, wind_dir_deg, slope_deg)
    if registered_burn_id:
        verdict = "REGISTERED_BURN_MATCH"
        reason = "命中合法报备烧除围栏"
    elif delta_t_c < 40 and smoke_conf < 0.20:
        verdict = "FALSE_ALARM_SOLAR_ROCK"
        reason = "温升和烟羽置信度均低于裸岩误报阈值"
    elif delta_t_c >= 80 and smoke_conf >= 0.55:
        verdict = "CONFIRMED_WILDFIRE"
        reason = "输入的温升和烟羽置信度均达到教学告警阈值，需人工复核"
    else:
        verdict = "RECHECK_NEEDED"
        reason = "输入的双指标处于待复核区间"
    return {"method": "dual_indicator_rules", "input_origin": "scenario_input",
            "sensor_fusion": False, "verdict": verdict, "reason": reason, "registered_burn_id": registered_burn_id, "inputs": {"delta_t_c": delta_t_c, "smoke_conf": smoke_conf, "location": list(location), "wind_ms": wind_ms, "wind_dir_deg": wind_dir_deg, "slope_deg": slope_deg}}


def _utm_epsg(longitude: float, latitude: float) -> int:
    zone = int((longitude + 180) // 6) + 1
    return (32600 if latitude >= 0 else 32700) + zone


def simplified_rothermel_v1(location: tuple[float, float], wind_ms: float, wind_dir_deg: float, slope_deg: float, bbox: dict[str, float]) -> dict[str, Any]:
    validate_assessment_inputs(80.0, 0.55, location, wind_ms, wind_dir_deg, slope_deg)
    from pyproj import Transformer
    from shapely.geometry import Polygon

    lon, lat = map(float, location)
    epsg = _utm_epsg(lon, lat)
    forward = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    inverse = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    cx, cy = forward.transform(lon, lat)
    v0 = 3.2
    speed_m_min = v0 * (1 + 0.22 * wind_ms**1.35 + 5.275 * math.tan(math.radians(slope_deg))**1.8)
    outputs: dict[str, Any] = {}
    for minutes in (15, 30, 60):
        along = speed_m_min * minutes
        cross = along * 0.45
        angle = math.radians(90 - (wind_dir_deg+180))
        points = []
        for index in range(72):
            theta = 2 * math.pi * index / 72
            x = cx + along * (math.cos(theta)+0.45) * math.cos(angle) - cross * math.sin(theta) * math.sin(angle)
            y = cy + along * (math.cos(theta)+0.45) * math.sin(angle) + cross * math.sin(theta) * math.cos(angle)
            points.append(inverse.transform(x, y))
        projected_polygon = Polygon([(forward.transform(*point)) for point in points])
        outputs[str(minutes)] = {"type": "Feature", "properties": {"minutes": minutes, "area_m2": projected_polygon.area, "area_ha": projected_polygon.area / 10000}, "geometry": {"type": "Polygon", "coordinates": [points + [points[0]]]}}
    return {"model_version": MODEL_VERSION, "teaching_approximation": True, "warning": "教学级经验近似，不是真实火灾预测", "projection_epsg": epsg, "parameters": {"v0_m_min": v0, "wind_ms": wind_ms, "wind_dir_deg": wind_dir_deg, "slope_deg": slope_deg, "crosswind_ratio": 0.45, "downwind_deg": (wind_dir_deg + 180) % 360, "semi_major_rate_m_min": speed_m_min}, "spread": outputs}
