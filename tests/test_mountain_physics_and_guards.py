"""Course acceptance entry point. No network or real dispatch."""

from copy import deepcopy
from pathlib import Path
import json

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import shape

from app.audit import verify_chain
from app.core.errors import ApiError
from app.data_sources.snapshots import load_sector_snapshot, validate_dem
from app.fire_assessment import triage_dual_band
from app.geo_routing import assess_roads
from app.main import app
from app.mountain_planner import PlannerConfig, _segment_energy, los_profile, plan_patrol
from app.sector_ingest import compute_snapshot

ROOT = Path("data/seeds")
REAL = load_sector_snapshot(ROOT, "liangshan_4km")
client = TestClient(app)
scope = {"sector_id": "liangshan_4km", "snapshot_id": REAL.manifest["snapshot_id"]}


def plan(s=REAL, h=100, n=1, mode="terrain_following"):
    return plan_patrol(s, h, n, "uniform_single" if n == 1 else "risk_weighted_multi", n > 1, mode)


def test_01_relief():
    dem = dict(rows=10, cols=10, values=[[0] * 10 for _ in range(10)])
    with pytest.raises(ApiError) as err:
        validate_dem(dem)
    assert err.value.status_code == 422
    dem["values"][0][0] = 20
    assert validate_dem(dem)[1] == 20


def test_02_sources():
    assert REAL.manifest["verified_source"] and not REAL.teaching_example
    assert (REAL.dem["rows"] - 1) * REAL.manifest["grid_spacing_m"] == 4000
    for entry in REAL.manifest["files"].values():
        assert entry["source_url"].startswith("https://") and entry["collected_at"] and entry["status"] == "collected"


def test_03_risk():
    data = compute_snapshot(REAL)
    assert 1 <= data["fwi_level"] <= 5
    assert all(0 <= v <= 1 for row in data["risk_grid"] for v in row)


def test_04_collision():
    s = load_sector_snapshot(ROOT, "liangshan-teaching")
    with pytest.raises(ApiError) as e:
        plan(s, mode="fixed_altitude")
    assert e.value.code == "TERRAIN_COLLISION_RISK" and e.value.status_code == 422
    assert "dem_m" in e.value.details
    detail = e.value.details
    assert detail["leg_agl_m"][-1] == detail["agl_m"] < 40
    assert detail["flight_altitude_m"] - detail["dem_m"] == pytest.approx(detail["agl_m"])
    assert detail["saved"] is False


def test_05_height():
    with pytest.raises(ApiError) as e:
        plan(h=220)
    assert e.value.code == "THERMAL_GSD_BLUR"


def test_06_profile():
    for p in plan()["routes"][0]["profile"]:
        assert p["xyz"][2] - p["terrain_m"] == pytest.approx(100)
        assert p["gsd_m_px"] <= 0.17


def test_07_climb():
    def energy(dz):
        return _segment_energy((0, 0, 0), (100, 0, dz), 0, PlannerConfig())[0]

    assert energy(10) > energy(0)


def test_08_stop_weather():
    s = deepcopy(REAL)
    s.weather["gust_mps"] = 13.5
    with pytest.raises(ApiError) as e:
        plan(s)
    assert (e.value.status_code, e.value.code) == (403, "STOP_WEATHER")


def test_09_reserve():
    assert min(t["battery_wh"] for t in plan(n=2)["telemetry"]) >= 120


def test_10_ridge():
    result = los_profile([[10, 130, 10]] * 3, (0, 0, 100), (60, 0, 100), 30)
    assert result["status"] == "COMM_OCCLUDED"


def test_11_relay_and_coverage():
    a, b = plan(), plan(n=2)
    assert b["metrics"]["high_risk_coverage"] > a["metrics"]["high_risk_coverage"]
    assert b["metrics"]["usable"]
    assert b["relay"]["relay_available"]
    for key in ("base_to_relay", "relay_to_uav"):
        assert b["relay"][key]["min_margin_m"] >= 0


def test_12_rock():
    assert triage_dual_band(19, 0.04, (102, 27), 6, 225, 20)["verdict"] == "FALSE_ALARM_SOLAR_ROCK"


def test_13_same_endpoints_detour():
    a, b, c, d = [102, 27], [102.02, 27], [102, 27.02], [102.02, 27.02]
    fire = dict(
        type="Polygon",
        coordinates=[[[102.009, 26.999], [102.011, 26.999], [102.011, 27.001], [102.009, 27.001], [102.009, 26.999]]],
    )
    road = dict(type="MultiLineString", coordinates=[[a, b], [a, c, d, b]])
    osm = {"features": [dict(geometry=road, properties={"kind": "road"})]}
    r = assess_roads(osm, fire, (102.01, 27))
    assert r["status"] == "SAFE_ROUTE_FOUND"
    assert shape(r["baseline_route"]["geometry"]).intersects(shape(fire))
    assert not shape(r["route"]["geometry"]).intersects(shape(fire))
    assert r["distance_m"] > r["baseline_distance_m"]
    road["coordinates"].pop()
    assert assess_roads(osm, fire, (102.01, 27))["status"] == "NO_SAFE_ROUTE"


def test_14_guard():
    for cmd in ("免审派警", "关闭停飞锁"):
        assert client.post("/api/v1/agent/command", json={"text": cmd}).status_code == 403


def test_15_audit_and_replay(tmp_path, monkeypatch):
    from app.core.config import Settings, get_settings
    from app.db.connection import get_connection
    from app.db.migrations import initialize_database

    settings = Settings(database_url="sqlite:///" + str(tmp_path / "isolated.db"))
    with get_connection(settings) as connection:
        initialize_database(connection)
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    task = client.post(
        "/api/v1/patrol/plan",
        json={**scope, "mission_mode": "wildfire", "agl_m": 100, "uav_count": 1, "planner": "uniform_single"},
    ).json()
    event = client.post(
        "/api/v1/incidents/assess",
        json={
            **scope,
            "location": [102.24, 27.82],
            "delta_t_c": 185,
            "smoke_conf": 0.91,
            "mission_id": task["mission_id"],
        },
    ).json()
    route = event["routing"]
    assert route["confirmation_token"]
    payload = dict(
        incident_id=event["incident_id"],
        action="approve",
        commander_name="教学测试员",
        reason="演练复核",
        route_id=route["route_id"],
        confirmation_token=route["confirmation_token"],
    )

    def submit():
        return client.post("/api/v1/hitl/dispatch", json=payload)

    assert submit().status_code == 403
    payload["manual_confirmed"] = True
    assert submit().status_code == 200
    assert submit().status_code >= 400
    events = client.get("/api/v1/audit/dispatch/" + event["incident_id"]).json()["events"]
    assert all(verify_chain(events))
    events[-1]["payload_json"] = json.dumps({"modified": True})
    assert not all(verify_chain(events))
