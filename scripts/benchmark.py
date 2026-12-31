from pathlib import Path
from time import perf_counter
from statistics import median
import platform
from app.data_sources.snapshots import load_sector_snapshot
from app.mountain_planner import plan_patrol
from app.fire_assessment import simplified_rothermel_v1
from app.geo_routing import assess_roads
from app.sector_ingest import compute_snapshot
from app.experiments import comparison, ABLATION_GROUPS
from app.core.errors import ApiError
import json


def measure():
    report = []
    for sector in ("liangshan", "tianmushan", "daxinganling"):
        snap = load_sector_snapshot(Path("data/seeds"), sector + "_4km")
        m = snap.manifest
        bounds = m["bbox"]
        location = ((bounds["west"] + bounds["east"]) / 2, (bounds["north"] + bounds["south"]) / 2)
        slope = compute_snapshot(snap)["terrain"]["slope_deg"][20][20]
        t = perf_counter()
        spread = simplified_rothermel_v1(
            location, snap.weather["gust_mps"], snap.weather["wind_direction_deg"], slope, bounds
        )
        roads = assess_roads(snap.osm, spread["spread"]["30"], location)
        record = {
            "snapshot": m["snapshot_id"],
            "firms": len(snap.firms),
            "road_status": roads["status"],
            "response_ms": round((perf_counter() - t) * 1000, 1),
            "trials": [],
        }
        for strategy, count, relay in ABLATION_GROUPS:
            row = dict(strategy=strategy, count=count, relay=relay, agl_m=100)
            t = perf_counter()
            try:
                r = plan_patrol(snap, 100, count, strategy, relay, "terrain_following")
                row.update(
                    {
                        k: r["metrics"][k]
                        for k in (
                            "high_risk_coverage",
                            "direct_los_rate",
                            "los_pass_rate",
                            "min_remaining_wh",
                            "total_energy_wh",
                            "relay_hover_wh",
                            "fleet_energy_wh",
                            "usable",
                            "excluded_candidates",
                        )
                    }
                )
            except ApiError as error:
                row.update(error=error.code)
            row["elapsed_ms"] = round((perf_counter() - t) * 1000, 1)
            record["trials"].append(row)
            print(
                record["snapshot"],
                strategy,
                count,
                relay,
                row.get("usable"),
                row.get("high_risk_coverage"),
                row["elapsed_ms"],
                flush=True,
            )
        if not record["trials"][-1].get("usable"):
            r = plan_patrol(snap, 150, 2, "risk_weighted_multi", True, "terrain_following")
            record["separate_altitude_trial"] = {
                "agl_m": 150,
                "usable": r["metrics"]["usable"],
                "coverage": r["metrics"]["high_risk_coverage"],
                "relay": r["relay"]["status"],
            }
        # Repeated warm process timings. No HTTP, DB writes, model calls or network.
        for name, fn in [
            ("planning", lambda: plan_patrol(snap, 100, 2, "risk_weighted_multi", True, "terrain_following")),
            (
                "spread_and_roads",
                lambda: assess_roads(
                    snap.osm,
                    simplified_rothermel_v1(
                        location, snap.weather["gust_mps"], snap.weather["wind_direction_deg"], slope, bounds
                    )["spread"]["30"],
                    location,
                ),
            ),
        ]:
            timings = []
            for _ in range(10):
                t = perf_counter()
                fn()
                timings.append(round((perf_counter() - t) * 1000, 1))
            record[name] = dict(
                n=len(timings), median_ms=median(timings), p95_nearest_rank_ms=max(timings), samples_ms=timings
            )
        report.append(record)
    return dict(
        system=platform.system(),
        cpu=platform.processor(),
        python=platform.python_version(),
        agl_m=100,
        per_aircraft_wh=480,
        sites=report,
        fire=comparison(),
    )


if __name__ == "__main__":
    Path("spec/experiment-results.json").write_text(
        json.dumps(measure(), ensure_ascii=False, indent=2), encoding="utf8"
    )
