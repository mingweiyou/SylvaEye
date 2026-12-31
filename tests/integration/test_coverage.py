"""Battery-limited sorties and read-only all-map planning."""
from math import dist
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.connection import get_connection
from app.db.migrations import initialize_database
from app.data_sources.snapshots import load_snapshot
from app.main import app
from app.risk_layers import high_threshold
from app.sector_ingest import compute_snapshot

SCOPE = dict(sector_id="liangshan_4km", snapshot_id="liangshan_4km_20261216")
STUDY = "/api/v1/patrol/coverage"


@pytest.fixture
def service(tmp_path, monkeypatch):
    cfg = Settings(database_url="sqlite:///" + str(tmp_path / "study.db"), snapshot_root="data/seeds")
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: cfg)
    with get_connection(cfg) as db, TestClient(app) as client:
        initialize_database(db)
        yield client, db


def plan(client, count=1, relay=True, strategy="uniform_single"):
    r = client.post("/api/v1/patrol/plan", json=dict(**SCOPE, mission_mode="wildfire", agl_m=100,
                                                     planner=strategy, uav_count=count, enable_relay=relay))
    assert r.status_code == 200
    return r.json()


@pytest.mark.parametrize("count,strategy", [(1,"uniform_single"), (2,"uniform_single"), (3,"uniform_single"),
                                             (1,"risk_weighted_multi"), (2,"risk_weighted_multi")])
def test_battery_rounds_cover_grid_without_mutating_saved_task(service, count, strategy):
    client, db = service
    first = plan(client, count, strategy=strategy)
    frames = db.execute("SELECT COUNT(*) FROM telemetry_events").fetchone()[0]
    response = client.post(STUDY, json=dict(**SCOPE, mission_id=first["mission_id"]))
    assert response.status_code == 200, response.text[:300]
    data = response.json()
    rounds = data["rounds"]
    assert data["planner"] == strategy
    snapshot = load_snapshot(Path("data/seeds"), SCOPE["snapshot_id"])
    risk = compute_snapshot(snapshot)["risk_grid"]
    cutoff = high_threshold(risk)
    spacing = snapshot.manifest["grid_spacing_m"]
    scores = {(c*spacing, r*spacing): v for r,row in enumerate(risk) for c,v in enumerate(row)}
    high = {p for p,v in scores.items() if v >= cutoff and v > 0}
    assert data["high_risk_count"] == len(high)
    assert data["complete"] and not data["remaining_cells"] and data["stop_reason"] is None
    assert data["simulated"] and data["preview_only"] and data["uav_count"] == count
    assert len(rounds) > 1 and len(rounds[0]["routes"]) == count
    assert [r["waypoints"] for r in rounds[0]["routes"]] == [r["waypoints"] for r in first["routes"]]
    base = first["routes"][0]["waypoints"][0]
    seen = set()
    for index,batch in enumerate(rounds):
        assert 0 < len(batch["routes"]) <= count
        ids = set()
        assert batch["min_remaining_wh"] >= 120
        for route in batch["routes"]:
            aircraft = route["uav_id"]
            assert aircraft in {f"uav-{i+1}" for i in range(count)} - ids
            ids.add(aircraft)
            pts = route["waypoints"]
            assert pts[0] == pts[-1] == base
            assert route["distance_m"] == pytest.approx(sum(dist(a[:2], b[:2]) for a,b in zip(pts,pts[1:])))
            assert route["distance_m"] <= 32000.00001
            assert route["distance_m"] <= batch["sortie_limit_m"] + 0.00001
            if index and count == 1 and strategy == "risk_weighted_multi":
                # The first target after every swap is the highest remaining
                # priority, even after exhausting the top fifth of the map.
                pending = scores.keys() - seen - {tuple(base[:2])}
                assert scores[tuple(pts[1][:2])] == max(scores[p] for p in pending)
            assert route["return_reserve_wh"] >= 120
            assert 0 < route["return_wh"] <= route["energy_wh"] <= 480
            assert route["return_reserve_wh"] + route["energy_wh"] == pytest.approx(600)
            assert all(p["link"]["los"] and p["link"]["min_margin_m"] >= 0 and 40 <= p["agl_m"] <= 180
                       for p in route["profile"])
            for x,y,_ in pts[1:-1]:
                assert (x,y) not in seen
                seen.add((x,y))
        assert batch["visited_count"] == len(seen)+1 <= batch["covered_count"] <= data["total_cells"]
        assert batch["high_risk_visited"] == len(high & (seen | {tuple(base[:2])}))
    if count == 2 and strategy == "risk_weighted_multi":
        assert any(batch["sortie_limit_m"] < 32000 for batch in rounds[1:])
    assert len(seen)+1 == data["total_cells"] == 41*41
    assert db.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM telemetry_events").fetchone()[0] == frames


def test_failed_communication_is_not_counted_as_complete(service):
    client, _ = service
    first = plan(client, relay=False)
    data = client.post(STUDY, json=dict(**SCOPE, mission_id=first["mission_id"])).json()
    assert not data["complete"] and data["stop_reason"] == "COMM_OCCLUDED"
    assert data["remaining_cells"]
    assert len(data["remaining_cells"]) + data["rounds"][-1]["visited_count"] == data["total_cells"]


def test_reject_mismatched_or_stale_and_unsafe_task(service):
    client, _ = service
    assert client.post(STUDY, json={}).status_code == 422
    assert client.post(STUDY, json=dict(**SCOPE, mission_id="missing")).status_code == 404
    blocked = plan(client, 3, strategy="risk_weighted_multi")
    assert not blocked["metrics"]["usable"]
    assert client.post(STUDY, json=dict(**SCOPE, mission_id=blocked["mission_id"])).status_code == 409
    recovered = client.post("/api/v1/patrol/plan",json=dict(**SCOPE, mission_mode="wildfire", agl_m=110,
                            planner="risk_weighted_multi", uav_count=3, enable_relay=True)).json()
    result = client.post(STUDY,json=dict(**SCOPE,mission_id=recovered["mission_id"])).json()
    assert result["complete"] and len(result["rounds"]) > 1
    first = plan(client)
    ref = dict(**SCOPE, mission_id=first["mission_id"])
    assert client.post(STUDY, json=dict(ref, uav_count=3)).status_code == 422
    changed = client.put("/api/v1/settings/risk-layer", json=dict(**SCOPE,revision=0,operator="教学复核员",
                         reason="测试换电版本", cells=[dict(row=1,col=1,level="high")]))
    assert changed.status_code == 200
    assert client.post(STUDY, json=ref).status_code == 409
