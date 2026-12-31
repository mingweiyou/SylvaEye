from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Any

from app.core.errors import ApiError
from app.risk_layers import adjusted_grid, high_threshold
from app.station import station_cell
from app.models.contracts import RiskLayer
from app.data_sources.snapshots import SnapshotData, validate_dem
from app.sector_ingest import compute_snapshot

ALGORITHM_VERSION = "0.2.0-fr02"


@dataclass(frozen=True)
class PlannerConfig:
    battery_capacity_wh: float = 600.0
    reserve_fraction: float = 0.20
    min_agl_m: float = 40.0
    max_agl_m: float = 180.0
    pixel_pitch_um: float = 12.0
    focal_length_mm: float = 13.0
    max_gsd_m_px: float = 0.17
    max_gust_mps: float = 12.0
    max_precipitation_mm: float = 10.0
    clearance_m: float = 15.0
    mass_kg: float = 6.5
    cruise_speed_mps: float = 12.0
    min_ground_speed_mps: float = 4.0
    base_power_w: float = 240.0
    climb_efficiency: float = 0.65

    @property
    def usable_energy_wh(self) -> float:
        return self.battery_capacity_wh * (1 - self.reserve_fraction)

    @property
    def min_remaining_wh(self) -> float:
        return self.battery_capacity_wh * self.reserve_fraction


def gsd_m_per_px(agl_m: float, config: PlannerConfig = PlannerConfig()) -> float:
    return agl_m * config.pixel_pitch_um / (config.focal_length_mm * 1000)


def _grid_point(row: int, col: int, spacing: float) -> tuple[float, float]:
    return col * spacing, row * spacing


def _dem_at(values: list[list[float]], x: float, y: float, spacing: float) -> float:
    max_row, max_col = len(values) - 1, len(values[0]) - 1
    col = min(max(x / spacing, 0.0), max_col)
    row = min(max(y / spacing, 0.0), max_row)
    r0, c0 = min(int(row), max_row), min(int(col), max_col)
    r1, c1 = min(r0 + 1, max_row), min(c0 + 1, max_col)
    fr, fc = row - r0, col - c0
    return (
        values[r0][c0] * (1 - fr) * (1 - fc)
        + values[r1][c0] * fr * (1 - fc)
        + values[r0][c1] * (1 - fr) * fc
        + values[r1][c1] * fr * fc
    )


def _ridge_margins(values, start, end, spacing, clearance_m, distance):
    # Bresenham cells complement the interpolated samples on oblique rays.
    x0, y0, x1, y1 = [round(v / spacing) for v in (*start[:2], *end[:2])]
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx + dy
    while (x0, y0) != (x1, y1):
        twice = 2 * err
        if twice >= dy:
            err += dy
            x0 += sx
        if twice <= dx:
            err += dx
            y0 += sy
        if (x0, y0) != (x1, y1):
            t = (
                (x0 * spacing - start[0]) * (end[0] - start[0]) + (y0 * spacing - start[1]) * (end[1] - start[1])
            ) / (distance * distance)
            yield start[2] + t * (end[2] - start[2]) - values[y0][x0] - clearance_m


def los_profile(
    values: list[list[float]],
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    spacing: float,
    clearance_m: float = 15.0,
) -> dict[str, Any]:
    distance = math.dist(start[:2], end[:2])
    sample_count = max(3, math.ceil(distance / spacing) + 1)
    margins = []
    for index in range(1, sample_count - 1):
        fraction = index / (sample_count - 1)
        x = start[0] + (end[0] - start[0]) * fraction
        y = start[1] + (end[1] - start[1]) * fraction
        if not 0 <= x / spacing <= len(values[0]) - 1 or not 0 <= y / spacing <= len(values) - 1:
            raise ApiError("INVALID_PROFILE", "LOS 路径超出 DEM 网格", {}, 422)
        terrain_z = _dem_at(values, x, y, spacing)
        ray_z = start[2] + (end[2] - start[2]) * fraction
        margins.append(ray_z - terrain_z - clearance_m)
    margins.extend(_ridge_margins(values, start, end, spacing, clearance_m, distance))
    min_margin = min(margins)
    return {
        "los": min_margin >= 0,
        "status": "LOS_CLEAR" if min_margin >= 0 else "COMM_OCCLUDED",
        "min_margin_m": min_margin,
        "samples": sample_count,
        "clearance_m": clearance_m,
    }


def _segment_energy(
    start: tuple[float, float, float], end: tuple[float, float, float], headwind: float, config: PlannerConfig
) -> tuple[float, float, float]:
    horizontal_distance = math.hypot(end[0] - start[0], end[1] - start[1])
    ground_speed = max(config.cruise_speed_mps - headwind, config.min_ground_speed_mps)
    cruise = config.base_power_w * (1 + 0.04 * max(headwind, 0)) * horizontal_distance / ground_speed / 3600
    climb = config.mass_kg * 9.81 * max(end[2] - start[2], 0) / (config.climb_efficiency * 3600)
    return cruise + climb, cruise, climb


def _cell_risk(risk_grid: list[list[float]], row: int, col: int) -> float:
    return (
        max(0.0, float(risk_grid[row][col]))
        if risk_grid and row < len(risk_grid) and col < len(risk_grid[row])
        else 0.0
    )


def _covered_cells(selected: list[tuple[int, int]], rows: int, cols: int, radius_cells: int) -> set[tuple[int, int]]:
    return {
        (row, col)
        for r, c in selected
        for row in range(max(0, r - radius_cells), min(rows, r + radius_cells + 1))
        for col in range(max(0, c - radius_cells), min(cols, c + radius_cells + 1))
    }


def _coverage_metrics(
    risk_grid: list[list[float]], selected: list[tuple[int, int]], radius_cells: int, threshold: float | None = None
) -> dict[str, Any]:
    rows, cols = len(risk_grid), len(risk_grid[0])
    covered = _covered_cells(selected, rows, cols, radius_cells)
    total_risk = sum(_cell_risk(risk_grid, row, col) for row in range(rows) for col in range(cols))
    covered_risk = sum(_cell_risk(risk_grid, row, col) for row, col in covered)
    if threshold is None:
        threshold = high_threshold(risk_grid)
    high_risk = {
        (row, col)
        for row in range(rows)
        for col in range(cols)
        if _cell_risk(risk_grid, row, col) >= threshold and threshold > 0
    }
    uncovered_high = sorted(high_risk - covered)
    return {
        "coverage_rate": covered_risk / total_risk if total_risk else len(covered) / (rows * cols),
        "geometric_coverage_rate": len(covered) / (rows * cols),
        "high_risk_count": len(high_risk),
        "high_risk_coverage": len(high_risk & covered) / len(high_risk) if high_risk else None,
        "covered_risk_weight": covered_risk,
        "total_risk_weight": total_risk,
        "uncovered_high_risk_cells": [
            {"row": row, "col": col, "risk": _cell_risk(risk_grid, row, col)} for row, col in uncovered_high
        ],
    }


def _wind_headwind(
    start: tuple[float, float, float], end: tuple[float, float, float], wind_speed: float, wind_direction_deg: float
) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    bearing = math.degrees(math.atan2(dx, -dy)) % 360
    return wind_speed * math.cos(math.radians((wind_direction_deg - bearing) % 360))


def _weather_guard(
    weather: dict[str, Any], config: PlannerConfig, teaching_example: bool = False
) -> tuple[float, float, float, list[str], dict[str, str]]:
    freshness = weather.get("freshness", weather.get("status"))
    source_mode = weather.get("source_mode")
    warnings: list[str] = []
    if freshness != "fresh" or source_mode != "online":
        if not teaching_example:
            raise ApiError(
                "WEATHER_UNAVAILABLE",
                "缺少明确标记为实时且新鲜的天气数据，无法安全规划",
                {"weather_status": freshness or "missing", "source_mode": source_mode or "unknown"},
                503,
            )
        warnings.append("TEACHING_HISTORICAL_WEATHER")
    gust_value = weather.get("gust_mps", weather.get("wind_gust_mps"))
    wind_value = weather.get("wind_speed_mps")
    if any(
        type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in (gust_value, wind_value)
    ):
        raise ApiError("WEATHER_UNAVAILABLE", "快照缺少有效阵风或风速，无法安全规划", {}, 503)
    wind_speed = float(wind_value)
    gust = float(gust_value)
    direction = weather.get("wind_direction_deg", weather.get("wind_direction_10m_deg"))
    if direction is None and teaching_example:
        warnings.append("WIND_DIRECTION_MISSING_MAX_HEADWIND")
    elif type(direction) not in (int, float) or not 0 <= direction <= 360:
        raise ApiError("WEATHER_UNAVAILABLE", "缺少有效风向", {}, 503)
    precipitation = weather.get("precipitation_mm")
    if type(precipitation) not in (int, float) or not math.isfinite(precipitation) or precipitation < 0:
        raise ApiError("WEATHER_UNAVAILABLE", "缺少有效降水", {}, 503)
    heavy_precipitation = bool(weather.get("heavy_precipitation")) or precipitation >= config.max_precipitation_mm
    if (
        max(gust, wind_speed) > config.max_gust_mps
        or bool(weather.get("is_thunderstorm"))
        or bool(weather.get("thunderstorm"))
        or heavy_precipitation
    ):
        raise ApiError(
            "STOP_WEATHER",
            "天气条件触发停飞锁",
            {
                "wind_speed_mps": wind_speed,
                "gust_mps": gust,
                "precipitation_mm": precipitation,
                "heavy_precipitation": heavy_precipitation,
            },
            403,
        )
    if max(gust, wind_speed) == config.max_gust_mps:
        warnings.append("GUST_BOUNDARY_12_MPS")
    state = (
        {"status": "fresh", "source_mode": "online"}
        if not warnings or "TEACHING_HISTORICAL_WEATHER" not in warnings
        else {"status": "historical", "source_mode": source_mode or "snapshot", "teaching_example": True}
    )
    return gust, wind_speed, direction, warnings, state


def plan_patrol(
    snapshot: SnapshotData,
    agl_m: float,
    uav_count: int,
    planner: str,
    enable_relay: bool,
    flight_mode: str,
    config: PlannerConfig = PlannerConfig(),
    *, risk_layer: RiskLayer | None = None, forest_targets: dict[tuple[int, int], list[str]] | None = None,
    completed: set[tuple[int, int]] | None = None,
    sortie_limit_m: float = 32000,
) -> dict[str, Any]:
    if not math.isfinite(agl_m) or agl_m < config.min_agl_m:
        raise ApiError(
            "TERRAIN_COLLISION_RISK", "AGL 低于安全下限", {"agl_m": agl_m, "min_agl_m": config.min_agl_m}, 422
        )
    if agl_m > config.max_agl_m:
        raise ApiError("THERMAL_GSD_BLUR", "AGL 高于安全上限", {"agl_m": agl_m, "max_agl_m": config.max_agl_m}, 422)
    if gsd_m_per_px(agl_m, config) > config.max_gsd_m_px:
        raise ApiError(
            "THERMAL_GSD_BLUR",
            "GSD 超过约束",
            {"gsd_m_px": gsd_m_per_px(agl_m, config), "max_gsd_m_px": config.max_gsd_m_px},
            422,
        )
    if not 1 <= uav_count <= 16:
        raise ApiError("INVALID_UAV_COUNT", "巡检机数量须为 1–16", {}, 422)
    values, _ = validate_dem(snapshot.dem)
    spacing = float(snapshot.manifest["grid_spacing_m"])
    original = compute_snapshot(snapshot)["risk_grid"]
    layer = risk_layer or RiskLayer()
    computed = adjusted_grid(original, layer)
    threshold = high_threshold(original)
    rows, cols = len(values), len(values[0])
    from app.sector_ingest import weather_freshness

    historical = snapshot.manifest.get("historical_replay") and snapshot.manifest["verified_source"]
    if (
        snapshot.manifest.get("snapshot_id", "").startswith("online_")
        and snapshot.weather.get("source") == "open_meteo"
    ):
        from datetime import UTC, datetime

        if weather_freshness(snapshot.weather, datetime.now(UTC), 30) != "fresh":
            raise ApiError("WEATHER_UNAVAILABLE", "在线天气超出时效，请选择有溯源的历史回放", {}, 503)
    if historical and "wind_direction_deg" not in snapshot.weather:
        raise ApiError("WEATHER_UNAVAILABLE", "历史样区缺少风向", {}, 503)
    if historical and weather_freshness(snapshot.weather, snapshot.snapshot_time, 30) != "fresh":
        raise ApiError("WEATHER_UNAVAILABLE", "采集时气象已超时，历史规划不可用", {}, 503)
    _, wind, direction, warnings, weather_state = _weather_guard(
        snapshot.weather, config, bool(snapshot.manifest.get("teaching_example") or historical)
    )
    if historical:
        weather_state.update(teaching_example=False, replay=True)
    if snapshot.manifest["files"]["firms"].get("status") in {"missing", "unavailable"}:
        warnings.append("FIRMS_MISSING")
        if planner == "risk_weighted_multi":
            raise ApiError("RISK_UNAVAILABLE", "FIRMS 缺失，不能执行加权规划", {}, 422)
    warnings.append("FUEL_TEACHING_ASSUMPTION")
    fixed = flight_mode == "fixed_altitude"
    origin = station_cell(snapshot)
    base = (*_grid_point(*origin, spacing), values[origin[0]][origin[1]] + agl_m)
    cells = [(r, c) for r in range(rows) for c in range(cols) if (r, c) != origin]
    weighted = planner == "risk_weighted_multi"
    cells.sort(key=lambda p: (-computed[p[0]][p[1]], *p) if weighted else (p[0], p[1] if p[0] % 2 == 0 else -p[1]))
    # Stable sort preserves the original route heuristic after the priority queue.
    target_rank = {cell: rank for rank, cell in enumerate(forest_targets or {})}
    if target_rank:
        cells.sort(key=lambda cell: target_rank.get(cell, len(target_rank)))
    routes, telemetry, selected, profiles = [], [], [], []
    rejected = 0
    direct_checks = []
    blind = []

    def segment(start, end):
        length = math.dist(start[:2], end[:2])
        steps = max(1, math.ceil(length / 30))
        prev = start
        headwind = _wind_headwind(start, end, wind, direction) if direction is not None else wind
        cruise = climb = 0.0
        profile = []
        for i in range(1, steps + 1):
            x, y = (start[k] + (end[k] - start[k]) * i / steps for k in (0, 1))
            terrain = _dem_at(values, x, y, spacing)
            z = base[2] if fixed else terrain + agl_m
            height = z - terrain if fixed else agl_m
            if not 40 <= height <= 180:
                code = "TERRAIN_COLLISION_RISK" if height < 40 else "THERMAL_GSD_BLUR"
                raise ApiError(
                    code,
                    "定高对照超出允许高度窗",
                    # Equal horizontal steps, from this leg's start through the first violation.
                    dict(
                        x=x, y=y, dem_m=terrain, agl_m=height,
                        gsd_m_px=gsd_m_per_px(height, config) if height > 0 else None,
                        saved=False, flight_altitude_m=z, origin_dem_m=values[origin[0]][origin[1]],
                        leg_distance_m=length * i / steps,
                        leg_agl_m=[
                            z - _dem_at(values, start[0], start[1], spacing),
                            *(sample["agl_m"] for sample in profile),
                            height,
                        ],
                    ),
                    422,
                )
            point = (x, y, z)
            _, flat, up = _segment_energy(prev, point, headwind, config)
            cruise += flat
            climb += up
            profile.append(
                dict(xyz=list(point), terrain_m=terrain, agl_m=height, gsd_m_px=gsd_m_per_px(height, config))
            )
            prev = point
        return dict(cruise=cruise, climb=climb, energy=cruise + climb, profile=profile, wind=headwind, length=length)

    def check(leg, require_all=True):
        for sample in leg["profile"]:
            sample["link"] = los_profile(values, base, sample["xyz"], spacing, config.clearance_m)
            if not require_all and not sample["link"]["los"]:
                return False
        return all(s["link"]["los"] for s in leg["profile"])

    ordered = sorted(cells, key=lambda p: p[1])
    partitions = [
        set(ordered[len(cells) * i // uav_count : len(cells) * (i + 1) // uav_count]) for i in range(uav_count)
    ]
    partitions.sort(key=lambda area: cells[0] not in area)
    # Retain the first flight's compact priority window. For infill, allow more
    # neighbours within the same tier so sparse targets need fewer long jumps.
    window = 24 if completed is None else 160

    def tier(point):
        weight = computed[point[0]][point[1]]
        if weight == 1 or weight == 0:
            return 3 if weight == 1 else 0
        return 2 if completed is not None and weight >= threshold else 1

    for idx, area in enumerate(partitions):
        # Keep the initial partitions and aircraft IDs even if a neighbour has finished.
        pool = [p for p in cells if p in area and (completed is None or p not in completed)]
        # Filtering preserves the original strategy, revisit order and risk edits
        # across battery changes. Only the uniform planner starts in row order.
        if not pool and completed is not None:
            continue
        current = base
        legs = []
        home = None
        spent = distance = 0.0
        while pool:
            if weighted and legs and pool[0] not in target_rank:
                # Select among the highest remaining priorities, preferring nearby grids.
                choices = min(window, len(pool))
                if layer.cells or completed is not None:
                    priority = tier(pool[0])
                    choices = next((j for j in range(1, choices) if tier(pool[j]) != priority), choices)
                slot = min(
                    range(choices),
                    key=lambda i: (
                        math.dist(current[:2], _grid_point(*pool[i], spacing))
                        / (0.01 + computed[pool[i][0]][pool[i][1]])
                    ),
                )
            else:
                slot = 0
            r, c = pool.pop(slot)
            target = (*_grid_point(r, c, spacing), base[2] if fixed else values[r][c] + agl_m)
            if distance + math.dist(current[:2], target[:2]) + math.dist(target[:2], base[:2]) > min(32000, sortie_limit_m):
                if not legs:
                    if completed is not None:
                        continue
                    raise ApiError("RANGE_EXCEEDED", "首段及返程超出航程上限", {}, 422)
                break
            leg = segment(current, target)
            back = segment(target, base)
            if spent + leg["energy"] + back["energy"] > config.usable_energy_wh:
                if not legs:
                    raise ApiError("INSUFFICIENT_ENERGY", "首段及返程超出预算", {"required_reserve_wh": 120}, 422)
                warnings.append("RETURN_BUDGET")
                break
            clear = check(leg, enable_relay or fixed)
            if not enable_relay and not fixed and not clear:
                rejected += 1
                if rejected > 400 * (idx + 1) and legs:
                    break
                continue
            legs.append(leg)
            current, home = target, back
            spent += leg["energy"]
            distance += leg["length"]
            selected.append((r, c))
        if not home:
            if completed is not None:
                continue
            raise ApiError("COMM_OCCLUDED", "无可用直连巡检段，请复核中继", {}, 422)
        while not check(home) and not enable_relay and not fixed:
            legs.pop()
            selected.pop()
            rejected += 1
            if not legs:
                if completed is not None:
                    break
                raise ApiError("COMM_OCCLUDED", "返航段不可通视", {}, 422)
            home = segment(legs[-1]["profile"][-1]["xyz"], base)
        if not legs:
            continue
        legs.append(home)
        waypoints = [list(base)]
        links = []
        remaining = config.battery_capacity_wh
        name = f"uav-{idx + 1}"
        for seq, leg in enumerate(legs):
            samples = leg["profile"]
            profiles.extend(samples)
            end = samples[-1]
            waypoints.append(end["xyz"])
            remaining -= leg["energy"]
            for sample in samples:
                link = sample["link"]
                direct_checks.append(link["los"])
                if not link["los"]:
                    blind.append(sample)
            links.append(min((p["link"] for p in samples), key=lambda l: l["min_margin_m"]))
            telemetry.append(
                dict(
                    id=str(uuid.uuid4()),
                    uav_id=name,
                    sequence=seq,
                    xyz=end["xyz"],
                    agl_m=end["agl_m"],
                    gsd_m_px=end["gsd_m_px"],
                    los_margin_m=links[-1]["min_margin_m"],
                    battery_wh=remaining,
                    segment_energy_wh=leg["energy"],
                    climb_energy_wh=leg["climb"],
                    headwind_mps=leg["wind"],
                    event_type="simulated_return" if leg is home else "simulated_waypoint",
                )
            )
        routes.append(
            dict(
                uav_id=name,
                waypoints=waypoints,
                los=links,
                sizes=[len(l["profile"]) for l in legs],
                return_reserve_wh=remaining,
                energy_wh=sum(l["energy"] for l in legs),
                cruise_energy_wh=sum(l["cruise"] for l in legs),
                climb_energy_wh=sum(l["climb"] for l in legs),
                return_wh=home["energy"],
                profile=[p for l in legs for p in l["profile"]],
            )
        )
    if not routes:
        raise ApiError("COMM_OCCLUDED", "余下网格暂无可用往返航线", {}, 422)
    minimum_remaining = min(r["return_reserve_wh"] for r in routes)
    if minimum_remaining < config.min_remaining_wh:
        raise ApiError("INSUFFICIENT_ENERGY", "返程储备不足", {}, 422)
    relay = dict(relay_available=False, position_xyz=None, status="COMM_OCCLUDED" if blind else "LOS_CLEAR")
    if blind and enable_relay:
        blind.sort(key=lambda p: p["link"]["min_margin_m"])
        candidates = sorted(((values[r][c], r, c) for r, c in cells), reverse=True)
        # Fail fast on the last obstruction without excluding any candidate or skipping a required link.
        blocker = blind[0]
        for elevation, r, c in candidates:
            station = (*_grid_point(r, c, spacing), elevation + 180)
            # Only prune on a proven obstruction. Accepted sites still pass the full two-hop profile.
            target = blocker["xyz"]
            if any(m < 0 for m in _ridge_margins(values, station, target, spacing, config.clearance_m,
                                                 math.dist(station[:2], target[:2]))):
                continue
            if not los_profile(values, station, target, spacing, config.clearance_m)["los"]:
                continue
            first = los_profile(values, base, station, spacing, config.clearance_m)
            if not first["los"]:
                continue
            second = []
            for index, sample in enumerate(blind):
                hop = los_profile(values, station, sample["xyz"], spacing, config.clearance_m)
                if not hop["los"]:
                    # Promote a failed sample so nearby candidates meet difficult ridges first.
                    # A successful candidate must still clear ALL original samples.
                    blocker = blind.pop(index)
                    blind.insert(0, blocker)
                    break
                second.append(hop)
            else:
                relay.update(
                    relay_available=True,
                    position_xyz=list(station),
                    status="RELAY_TWO_HOP_CLEAR",
                    base_to_relay=first,
                    relay_to_uav=min(second, key=lambda h: h["min_margin_m"]),
                )
                for sample, hop in zip(blind, second):
                    sample["link"].update(
                        los=True,
                        status="RELAY_TWO_HOP_CLEAR",
                        direct_margin_m=sample["link"]["min_margin_m"],
                        min_margin_m=min(first["min_margin_m"], hop["min_margin_m"]),
                    )
                break
    for r in routes:
        # Recompute segment minima after restoration, including previously clear samples.
        offset = 0
        for k, (a, b) in enumerate(zip(r["waypoints"], r["waypoints"][1:])):
            size = r["sizes"][k]
            r["los"][k] = min(
                (p["link"] for p in r["profile"][offset : offset + size]), key=lambda l: l["min_margin_m"]
            )
            offset += size
    routes_by_id = {r["uav_id"]: r for r in routes}
    for event in telemetry:
        event["los_margin_m"] = routes_by_id[event["uav_id"]]["los"][event["sequence"]]["min_margin_m"]
    if rejected:
        warnings.append("DIRECT_BLIND_CELLS_EXCLUDED")
    los_links = [p["link"] for p in profiles]
    if not all(l["los"] for l in los_links):
        warnings.append("COMM_OCCLUDED")
    total_energy = sum(r["energy_wh"] for r in routes)
    if relay["relay_available"]:
        duration = max(
            sum(
                math.dist(a[:2], b[:2])
                / max(config.min_ground_speed_mps, config.cruise_speed_mps - event["headwind_mps"])
                for a, b, event in zip(
                    r["waypoints"], r["waypoints"][1:], (e for e in telemetry if e["uav_id"] == r["uav_id"])
                )
            )
            for r in routes
        )
        relay["hover_wh"] = duration * config.base_power_w / 3600
        relay["return_reserve_wh"] = config.battery_capacity_wh - relay["hover_wh"]
        if relay["hover_wh"] > config.usable_energy_wh:
            raise ApiError("INSUFFICIENT_ENERGY", "中继机悬停预算不足", {}, 422)
        minimum_remaining = min(minimum_remaining, relay["return_reserve_wh"])
    coverage_extra = relay.get("hover_wh", 0.0)
    scanned = {(round(p["xyz"][1] / spacing), round(p["xyz"][0] / spacing)) for p in profiles}
    coverage = _coverage_metrics(computed, list(scanned), max(1, round(agl_m / spacing)), threshold)
    coverage.update(
        relay_hover_wh=coverage_extra,
        fleet_energy_wh=total_energy + coverage_extra,
        direct_los_rate=sum(direct_checks) / len(direct_checks),
        excluded_candidates=rejected,
        usable=all(l["los"] for l in los_links) and not fixed,
        profile_samples=len(profiles),
    )
    metrics = {
        **coverage,
        "risk_revision": layer.revision,
        "agl_m": agl_m,
        "enable_relay": enable_relay,
        "manual_high_cells": sum(cell.level == "high" for cell in layer.cells),
        "manual_low_cells": sum(cell.level == "low" for cell in layer.cells),
        "total_energy_wh": total_energy,
        "energy_by_uav_wh": [route["energy_wh"] for route in routes],
        "climb_energy_wh": sum(route["climb_energy_wh"] for route in routes),
        "usable_energy_wh": config.usable_energy_wh,
        "usable_energy_wh_per_uav": config.usable_energy_wh,
        "min_remaining_wh": minimum_remaining,
        "los_pass_rate": sum(bool(item["los"]) for item in los_links) / max(1, len(los_links)),
        "los_occluded_links": sum(not bool(item["los"]) for item in los_links),
        "weather_status": weather_state["status"],
    }
    if forest_targets is not None:
        visited = {(round(e["xyz"][1]/spacing), round(e["xyz"][0]/spacing)) for e in telemetry
                   if e["event_type"] == "simulated_waypoint"} if metrics["usable"] else set()
        # Count explicit stops only. A fly-by or an unavailable preview is not a revisit.
        metrics["forest_revisits"] = [
            {"row": r, "col": c, "anomaly_ids": ids, "planned": (r, c) in visited}
            for (r, c), ids in forest_targets.items()
        ]
    return {
        "mission_id": str(uuid.uuid4()),
        "algorithm_version": ALGORITHM_VERSION,
        "simulated": True,
        "planner": planner,
        "flight_mode": flight_mode,
        "agl_m": agl_m,
        "gsd_m_px": gsd_m_per_px(agl_m, config),
        "z_reference": "FIXED_PREVIEW" if fixed else "DEM_PLUS_AGL",
        "weather": weather_state,
        "routes": routes,
        "telemetry": telemetry,
        "relay": relay,
        "communication": {
            "status": "COMM_OCCLUDED" if metrics["los_occluded_links"] else "LOS_CLEAR",
            "los_pass_rate": metrics["los_pass_rate"],
            "min_clearance_m": min((link["min_margin_m"] for link in los_links), default=None),
            "clearance_assumption_m": config.clearance_m,
        },
        "metrics": metrics,
        "warnings": warnings,
    }


def compare_planners(
    snapshot: SnapshotData, agl_m: float, uav_count: int, config: PlannerConfig = PlannerConfig(), *,
    risk_layer: RiskLayer | None = None,
) -> dict[str, Any]:
    baseline = plan_patrol(snapshot, agl_m, 1, "uniform_single", False, "terrain_following", config, risk_layer=risk_layer)
    proposed = plan_patrol(snapshot, agl_m, uav_count, "risk_weighted_multi", True, "terrain_following", config, risk_layer=risk_layer)
    baseline_metrics, proposed_metrics = baseline["metrics"], proposed["metrics"]
    return {
        "algorithm_version": ALGORITHM_VERSION,
        "simulated": True,
        "baseline": baseline_metrics,
        "proposed": proposed_metrics,
        "explanation": {
            "baseline": "单机按栅格顺序均匀巡查；风险权重不参与选点。",
            "proposed": "多机按风险权重降序选点并分配航线；覆盖率按风险权重计算。",
        },
        "delta": {
            "coverage_rate": proposed_metrics["coverage_rate"] - baseline_metrics["coverage_rate"],
            "geometric_coverage_rate": proposed_metrics["geometric_coverage_rate"]
            - baseline_metrics["geometric_coverage_rate"],
            "total_energy_wh": proposed_metrics["total_energy_wh"] - baseline_metrics["total_energy_wh"],
            "los_pass_rate": proposed_metrics["los_pass_rate"] - baseline_metrics["los_pass_rate"],
        },
    }
