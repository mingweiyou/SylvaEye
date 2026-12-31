"""Bind teaching observations to the actual snapshot grid and simulated waypoints."""
import json
import re
from random import SystemRandom

from pyproj import Transformer

from app.db.repository import list_manual_anomalies, mission_event
from app.core.errors import ApiError
from app.sector_ingest import terrain_metrics
from app.station import station_cell, waypoint_location
from app.mountain_planner import plan_patrol
from app.risk_layers import read_layer, check_revision

# Explicit synthetic inputs for the dual-indicator exercise. Never infer them from DEM/FIRMS.
CASES = {"rock": (31, 0.12), "smoke": (92, 0.81), "recheck": (54, 0.36)}


def grid_cell(snapshot, location):
    lon, lat = location
    b, d = snapshot.manifest["bbox"], snapshot.dem
    if b["west"] <= lon <= b["east"] and b["south"] <= lat <= b["north"]:
        rows, cols = len(d["values"]), len(d["values"][0])
        if "grid_projected_crs" in d:
            x, y = Transformer.from_crs(4326, d["grid_projected_crs"], always_xy=True).transform(lon, lat)
            row = round((d["grid_y_max"] - y) / d["grid_spacing_projected_m"])
            col = round((x - d["grid_x_min"]) / d["grid_spacing_projected_m"])
        else:
            row = round((b["north"] - lat) * (rows - 1) / (b["north"] - b["south"]))
            col = round((lon - b["west"]) * (cols - 1) / (b["east"] - b["west"]))
        if 0 <= row < rows and 0 <= col < cols:
            return row, col
    raise ApiError("LOCATION_OUTSIDE_SNAPSHOT", "标注位置超出样区地形网格", {}, 422)


def plan_with_evidence(snapshot, payload, connection):
    workflow = [mission_event("SNAPSHOT_READY")]
    if payload.replan_of:
        parent = connection.execute(
            "SELECT status FROM patrol_missions WHERE id=? AND sector_id=? AND snapshot_id=? AND mission_mode=?",
            (payload.replan_of, payload.sector_id, payload.snapshot_id, payload.mission_mode),
        ).fetchone()
        if not parent or parent[0] != "RELAY_RECOMMENDED" or payload.flight_mode != "terrain_following":
            raise ApiError("INVALID_STATE_TRANSITION", "仅可对同快照、同任务类型的通信受阻方案重新规划", {}, 409)
    workflow.append(mission_event("PLAN_PENDING"))
    forest = payload.mission_mode == "forest_health"
    if payload.thermal_case != "none" and (forest or payload.flight_mode != "terrain_following"):
        raise ApiError("INVALID_EXERCISE", "模拟热异常仅用于仿地防火巡检", {}, 422)
    targets = {} if forest else None
    if forest:
        for mark in list_manual_anomalies(connection, payload.sector_id, payload.snapshot_id):
            if mark["annotation_status"] != "rejected":
                targets.setdefault(grid_cell(snapshot, mark["location"]), []).append(mark["anomaly_id"])
    layer = read_layer(connection, snapshot)
    check_revision(layer.revision, payload.risk_revision)
    result = plan_patrol(snapshot, payload.agl_m, payload.uav_count, payload.planner, payload.enable_relay,
                         payload.flight_mode, forest_targets=targets, risk_layer=layer)
    result["metrics"]["workflow"] = workflow
    if payload.replan_of:
        result["metrics"]["replan_of"] = payload.replan_of
    return result


def bind_exercise(snapshot, payload, result, connection):
    """Pick once under the mission save lock, never on replay or reassessment."""
    if payload.thermal_case == "none" or not result["metrics"]["usable"]:
        return
    stops = [e for e in result["telemetry"] if e["event_type"] == "simulated_waypoint"]
    recent = []
    if payload.exercise_position == "preset":
        # Keep the original repeatable classroom scenario available.
        index = 2 if payload.snapshot_id == "liangshan_4km_20261216" else 4
        stops = [stops[min(index, len(stops) - 1)]] if stops else []
    else:
        rows = connection.execute(
            "SELECT json_extract(metrics_json, '$.exercise.location') FROM patrol_missions "
            "WHERE sector_id=? AND snapshot_id=? AND json_extract(metrics_json, '$.exercise.location') IS NOT NULL "
            "ORDER BY rowid DESC LIMIT 3", (payload.sector_id, payload.snapshot_id),
        )
        recent = [json.loads(row[0]) for row in rows]
        SystemRandom().shuffle(stops)

    # Consider only recorded patrol positions. Never move a point to fit the DEM.
    spacing = snapshot.manifest["grid_spacing_m"]
    slopes = terrain_metrics(snapshot.dem, spacing)["slope_deg"]
    station = station_cell(snapshot)
    best = None
    best_rank = -1
    for frame in stops:
        location = waypoint_location(snapshot, frame["xyz"])
        try:
            cell = grid_cell(snapshot, location)
        except ApiError as exc:
            if exc.code != "LOCATION_OUTSIDE_SNAPSHOT":
                raise
            continue
        if cell == station or not 0 <= slopes[cell[0]][cell[1]] <= 60:
            continue
        # Short routes may exhaust all distinct positions. Prefer the least recent one.
        rank = recent.index(location) if location in recent else len(recent)
        if rank > best_rank:
            best, best_rank = (frame, location), rank
        if rank == len(recent):
            break
    if best is None:
        raise ApiError("NO_EXERCISE_WAYPOINT", "无可用演练航点，请调整航线或选择只回放航线", {}, 422)
    stop, location = best
    delta, smoke = CASES[payload.thermal_case]
    result["metrics"]["exercise"] = {
        "thermal_case": payload.thermal_case, "uav_id": stop["uav_id"], "sequence": stop["sequence"],
        "location": location, "delta_t_c": delta, "smoke_conf": smoke, "simulated": True,
    }


def season_comparison(snapshot, records):
    """Compare the two latest recorded months in a single snapshot, one priority per cell."""
    months = {}
    for item in records:
        key = item["notes"]
        if not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", key):
            continue
        month = months.setdefault(key, {})
        if item["annotation_status"] == "rejected":
            continue
        cell = grid_cell(snapshot, item["location"])
        if cell not in month or item["priority"] < month[cell]["priority"]:
            month[cell] = item
    if len(months) < 2:
        return None
    earlier, later = sorted(months)[-2:]
    cells = []
    for cell in sorted(months[earlier].keys() | months[later].keys()):
        before, after = months[earlier].get(cell, {}), months[later].get(cell, {})
        cells.append(dict(row=cell[0], col=cell[1], previous=before.get("priority"),
                          current=after.get("priority"), anomaly_id=(after or before)["anomaly_id"]))
    return dict(earlier=earlier, later=later, cells=cells)
