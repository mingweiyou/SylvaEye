"""Read-only, multi-battery grid study rooted in a saved single flight."""
import json
import math

from app.core.errors import ApiError
from app.data_sources.snapshots import validate_dem
from app.mountain_planner import _covered_cells, plan_patrol
from app.risk_layers import adjusted_grid, check_revision, high_threshold
from app.sector_ingest import compute_snapshot


def coverage_study(snapshot, mission, layer):
    metrics = json.loads(mission["metrics_json"])
    check_revision(layer.revision, metrics.get("risk_revision"))
    if not metrics.get("usable") or mission["status"] not in {"PLANNED", "SIMULATING", "COMPLETED"}:
        raise ApiError("PLAN_UNAVAILABLE", "首轮任务不可用，请先复核通信与规划条件", {}, 409)
    if not {"agl_m", "enable_relay", "risk_revision"} <= metrics.keys():
        raise ApiError("REPLAN_REQUIRED", "历史任务缺少规划参数，请重新规划", {}, 409)
    agl = metrics["agl_m"]
    targets = {(t["row"], t["col"]): t["anomaly_ids"] for t in metrics.get("forest_revisits", [])}
    values, _ = validate_dem(snapshot.dem)
    rows, cols = len(values), len(values[0])
    spacing = snapshot.manifest["grid_spacing_m"]
    radius = max(1, round(agl / spacing))
    grid = {(r, c) for r in range(rows) for c in range(cols)}
    original = compute_snapshot(snapshot)["risk_grid"]
    risk = adjusted_grid(original, layer)
    cutoff = high_threshold(original)
    high = {(r, c) for r, c in grid if risk[r][c] >= cutoff and risk[r][c] > 0}
    visited, covered = set(), set()
    rounds = []
    reason = None

    def cell(xyz):
        return round(xyz[1] / spacing), round(xyz[0] / spacing)

    # Revalidate even the first round (including weather freshness). Refuse a
    # different starting route rather than combining unrelated planning results.
    while visited != grid:
        if len(rounds) >= 64:
            reason = "ROUND_LIMIT"
            break
        try:
            # Separate distant shadows into shorter sorties when one relay cannot
            # serve them all. Recheck both legs, the return and the battery each time.
            retry = rounds and metrics["enable_relay"] and mission["planner"] == "risk_weighted_multi"
            for limit in ((32000, 16000, 8000, 4000) if retry else (32000,)):
                plan = plan_patrol(snapshot, agl, mission["uav_count"], mission["planner"],
                                   metrics["enable_relay"], "terrain_following", risk_layer=layer,
                                   forest_targets=targets, completed=visited if rounds else None,
                                   sortie_limit_m=limit)
                if plan["metrics"]["usable"]:
                    break
        except ApiError as exc:
            if not rounds or exc.code not in {"COMM_OCCLUDED", "INSUFFICIENT_ENERGY", "RANGE_EXCEEDED"}:
                raise
            reason = exc.code
            break
        if not plan["metrics"]["usable"]:
            reason = "COMM_OCCLUDED"
            break
        if not rounds:
            stored = json.loads(mission["routes_3d_json"])
            def signature(routes):
                return [(r["uav_id"], r["waypoints"]) for r in routes]
            if signature(stored) != signature(plan["routes"]):
                raise ApiError("REPLAN_REQUIRED", "首轮航点与当前快照不一致，请重新规划", {}, 409)
        stops = {cell(p) for route in plan["routes"] for p in route["waypoints"]}
        if not stops - visited:
            reason = "NO_PROGRESS"
            break
        visited.update(stops)
        samples = {cell(p["xyz"]) for r in plan["routes"] for p in r["profile"]}
        covered.update(_covered_cells(list(samples), rows, cols, radius))
        for r in plan["routes"]:
            r["distance_m"] = sum(math.dist(a[:2], b[:2]) for a, b in zip(r["waypoints"], r["waypoints"][1:]))
        rounds.append(dict(routes=plan["routes"], relay=plan["relay"],
                           visited_count=len(visited), covered_count=len(covered),
                           high_risk_visited=len(visited & high), sortie_limit_m=limit,
                           fleet_energy_wh=plan["metrics"]["fleet_energy_wh"],
                           min_remaining_wh=plan["metrics"]["min_remaining_wh"]))
    if not rounds:
        raise ApiError("PLAN_UNAVAILABLE", "首轮未通过复核，请重新规划", {}, 409)
    return dict(mission_id=mission["id"], simulated=True, preview_only=True,
                planner=mission["planner"], high_risk_count=len(high),
                risk_revision=layer.revision, uav_count=mission["uav_count"], total_cells=len(grid),
                rounds=rounds, complete=visited == grid, stop_reason=reason, remaining_cells=sorted(grid - visited))
