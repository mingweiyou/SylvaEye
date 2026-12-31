"""Exercise the actual snapshot, SQLite, planner and read-only comparisons together."""
import json

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.connection import get_connection
from app.db.migrations import initialize_database
from app.main import app

SCOPE = dict(sector_id="liangshan_4km", snapshot_id="liangshan_4km_20261216")
PLAN = dict(**SCOPE, mission_mode="wildfire", agl_m=100, uav_count=2, enable_relay=True)
LAYER = "/api/v1/settings/risk-layer"
FLY = "/api/v1/patrol/plan"
INGEST = "/api/v1/sectors/ingest"


def edit(revision, cells):
    return dict(**SCOPE, revision=revision, cells=cells, operator="教学值班员", reason="路演用区域调整")


@pytest.fixture
def service(tmp_path, monkeypatch):
    cfg = Settings(database_url="sqlite:///"+str(tmp_path/"risk.db"), snapshot_root="data/seeds")
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda:cfg)
    with get_connection(cfg) as db, TestClient(app) as client:
        initialize_database(db)
        before = client.post(INGEST, json=SCOPE).json()
        yield client, db, before


def test_revision_route_reduction_and_restore(service, record_property):
    c, db, original = service
    def fly(revision, planner="risk_weighted_multi"):
        r = c.post(FLY, json=dict(PLAN, risk_revision=revision, planner=planner))
        assert r.status_code == 200, r.text[:400]
        response = r.json()
        assert response["metrics"]["risk_revision"] == revision
        assert response["metrics"]["min_remaining_wh"] >= 120
        return response
    def points(plan):
        return [(e["uav_id"],e["xyz"]) for e in plan["telemetry"]]
    first = fly(0)
    uniform = fly(0, "uniform_single")
    patch = [dict(row=r,col=k,level="high") for r in range(17,24) for k in range(17,24)]
    result = c.put(LAYER, json=edit(0, patch))
    assert result.status_code == 200
    high = result.json()
    assert high["high_risk_count"] > original["high_risk_count"]
    assert high["risk_grid"][20][20] == 1 and high["base_risk_grid"] == original["risk_grid"]
    assert c.post(INGEST,json=SCOPE).json()["risk_layer"] == high["risk_layer"]
    second = fly(1)
    assert points(first) != points(second)
    assert second["metrics"]["high_risk_count"] == high["high_risk_count"]
    assert points(uniform) == points(fly(1,"uniform_single"))
    assert c.post(FLY, json=dict(PLAN,risk_revision=0)).status_code == 409
    assert c.post(FLY, json=dict(PLAN,risk_revision=1,agl_m=181)).status_code == 422
    assert c.put(LAYER,json=edit(0, [])).status_code == 409
    low = c.put(LAYER, json=edit(1,[dict(item,level="low") for item in patch])).json()
    third = fly(2)
    assert points(second) != points(third)
    assert low["high_risk_count"] < original["high_risk_count"]
    assert third["metrics"]["high_risk_count"] == low["high_risk_count"]
    recovered = c.put(LAYER,json=edit(2,[])).json()
    assert recovered["risk_grid"] == original["risk_grid"]
    assert points(fly(3)) == points(first)
    assert db.execute("SELECT COUNT(*) FROM risk_layer_versions").fetchone()[0]==3
    assert json.loads(db.execute("SELECT metrics_json FROM patrol_missions WHERE id=?",
                                 (first["mission_id"],)).fetchone()[0])["risk_revision"] == 0
    record_property("risk_adjustment",json.dumps(dict(
        counts=[s["high_risk_count"] for s in (original,high,low,recovered)],
        first_xyz=[p["telemetry"][0]["xyz"] for p in (first,second,third)],
        usable=[p["metrics"]["usable"] for p in (first,second,third)],
        restored=True,uniform_unchanged=True)))


def test_all_read_only_planners_share_layer_and_other_sectors_do_not(service):
    c,db,_=service
    patch = [dict(row=9,col=8,level="high")]
    assert c.put(LAYER,json=edit(0,patch)).status_code==200
    assert c.post(INGEST,json={"sector_id":"tianmushan_4km"}).json()["risk_layer"]["revision"]==0
    payload=dict(SCOPE, agl_m=100, uav_count=2)
    ab=c.post("/api/v1/patrol/ab-compare",json=payload).json()
    assert ab["baseline"]["risk_revision"]==ab["proposed"]["risk_revision"]==1
    assert c.post("/api/v1/patrol/ablation",json=dict(SCOPE,agl_m=100)).json()["risk_revision"]==1
    assert c.post("/api/v1/patrol/altitude-study",json=dict(SCOPE,uav_count=2)).json()["risk_revision"]==1
    assert c.post("/api/v1/agent/mcp-study",json=payload).json()["plan_patrol"]["metrics"]["risk_revision"]==1
    assert db.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0]==0


def test_reject_invalid_layer_and_cross_sector(service):
    c,db,_=service
    cell = dict(row=0,col=0,level="high")
    for value in [dict(cells=[cell,cell]),dict(cells=[dict(cell,row=41)]),dict(cells=[dict(cell,col=-1)]),
                  dict(cells=[dict(cell,row=True)]),dict(cells=[dict(cell,level="safe")]),
                  dict(sector_id="tianmushan_4km"),dict(reason=" "),dict(operator=""),dict(agl_m=10)]:
        assert c.put(LAYER,json=dict(edit(0,[cell]),**value)).status_code==422
    assert db.execute("SELECT COUNT(*) FROM risk_layer_versions").fetchone()[0]==0


def test_fixed_altitude_returns_first_unsafe_sample_without_creating_mission(service):
    client, db, _ = service
    payload = dict(PLAN, planner="risk_weighted_multi", flight_mode="fixed_altitude", risk_revision=0)
    response = client.post(FLY, json=payload)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "THERMAL_GSD_BLUR"
    point = error["details"]
    assert point["saved"] is False
    assert point["flight_altitude_m"] == point["origin_dem_m"] + PLAN["agl_m"]
    assert point["dem_m"] + point["agl_m"] == pytest.approx(point["flight_altitude_m"])
    assert point["agl_m"] == pytest.approx(189.24)
    assert point["leg_agl_m"][-1] == point["agl_m"]
    assert all(40 <= height <= 180 for height in point["leg_agl_m"][:-1])
    assert 0 < point["leg_distance_m"] / (len(point["leg_agl_m"]) - 1) <= 30
    assert db.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0
    invalid = client.post(FLY, json=dict(payload, agl_m=220))
    assert invalid.status_code == 422
    assert "leg_agl_m" not in invalid.json()["error"]["details"]
