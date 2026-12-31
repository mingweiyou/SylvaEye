from copy import deepcopy
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.core.config import Settings
from app.data_sources.snapshots import load_snapshot
from app.db.migrations import initialize_database
from app.main import app
from app.sector_ingest import compute_snapshot


@pytest.fixture
def patrol_client(monkeypatch, tmp_path):
    connection = sqlite3.connect(tmp_path / "patrol-test.db", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    initialize_database(connection)
    base = load_snapshot(Path("data/seeds"), "liangshan_teaching_v1")
    snapshot = deepcopy(base)
    snapshot.weather.update({"freshness": "fresh", "source_mode": "online", "wind_speed_mps": 3, "wind_direction_deg": 270})
    snapshot.manifest["sector_id"] = "test-sector"
    connection.execute(
        "INSERT INTO forest_sectors (id, name, bbox_json, dem_source, captured_at) VALUES (?, ?, ?, ?, ?)",
        ("test-sector", "测试教学样区", json.dumps(snapshot.manifest["bbox"]), "synthetic teaching data", "2026-01-01T00:00:00Z"),
    )
    connection.execute(
        "INSERT INTO dem_weather_snapshots (id, sector_id, dem_grid_json, firms_hotspots_json, weather_json, fwi_level, source_metadata_json, fetched_at, checksum) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("liangshan_teaching_v1", "test-sector", json.dumps(snapshot.dem), json.dumps(snapshot.firms), json.dumps(snapshot.weather), 3, "{}", "2026-01-01T00:00:00Z", "teaching"),
    )
    connection.commit()
    monkeypatch.setattr(routes, "get_connection", lambda settings: connection)
    monkeypatch.setattr(routes, "get_settings", lambda: Settings(snapshot_root="data/seeds"))
    monkeypatch.setattr(routes, "load_snapshot", lambda root, snapshot_id: snapshot)
    monkeypatch.setattr(routes, "load_sector_snapshot", lambda root, sector_id, snapshot_id=None: snapshot)
    with TestClient(app) as client:
        yield client, connection, snapshot
    connection.close()


def plan_payload(**updates):
    return {
        "sector_id": "test-sector",
        "snapshot_id": "liangshan_teaching_v1",
        "agl_m": 100,
        "uav_count": 2,
        "mission_mode": "wildfire",
        "enable_relay": True,
        "planner": "risk_weighted_multi",
        "flight_mode": "terrain_following",
        **updates,
    }


def test_empty_patrol_post_is_live_schema_validation(patrol_client):
    client, connection, _ = patrol_client
    response = client.post("/api/v1/patrol/plan", json={})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert response.json()["request_id"]
    assert connection.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0


@pytest.mark.parametrize("gust, status, code", [(12.0, 200, None), (12.01, 403, "STOP_WEATHER"), (None, 503, "WEATHER_UNAVAILABLE")])
def test_patrol_ab_compares_snapshot_without_saving_mission(patrol_client, gust, status, code):
    client, connection, snapshot = patrol_client
    snapshot.weather["gust_mps"] = gust
    payload = {key: plan_payload()[key] for key in ("sector_id", "snapshot_id", "agl_m", "uav_count")}
    response = client.post("/api/v1/patrol/ab-compare", json=payload)

    assert response.status_code == status, response.text
    result = response.json()
    if code:
        assert result["error"]["code"] == code
    else:
        assert result["simulated"] is True
        assert result["sector_id"] == payload["sector_id"]
        assert result["snapshot_id"] == payload["snapshot_id"]
        assert result["request_id"] and result["algorithm_version"]
        assert len(result["baseline"]["energy_by_uav_wh"]) == 1
        assert len(result["proposed"]["energy_by_uav_wh"]) == 2
        for key in ("coverage_rate", "geometric_coverage_rate", "total_energy_wh", "los_pass_rate"):
            assert result["delta"][key] == pytest.approx(result["proposed"][key] - result["baseline"][key])
    assert connection.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0


def test_patrol_ab_rejects_snapshot_owned_by_another_sector(patrol_client):
    client, _, _ = patrol_client
    response = client.post("/api/v1/patrol/ab-compare", json={
        "sector_id": "different-sector", "snapshot_id": "liangshan_teaching_v1", "agl_m": 100, "uav_count": 2,
    })
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SNAPSHOT_SECTOR_MISMATCH"


def test_incident_assessment_rejects_coordinate_outside_exact_bbox(patrol_client):
    client, connection, _ = patrol_client
    response = client.post("/api/v1/incidents/assess", json={
        "sector_id": "test-sector", "snapshot_id": "liangshan_teaching_v1", "delta_t_c": 185,
        "smoke_conf": 0.91, "location": [102.21, 27.1], "wind_ms": 6.2,
        "wind_dir_deg": 225, "slope_deg": 20,
    })
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "LOCATION_OUTSIDE_SNAPSHOT"
    assert connection.execute("SELECT COUNT(*) FROM fire_incidents").fetchone()[0] == 0


def test_patrol_rejects_invalid_mission_mode(patrol_client):
    client, connection, _ = patrol_client
    invalid = client.post("/api/v1/patrol/plan", json=plan_payload(mission_mode="imagery"))
    missing = client.post("/api/v1/patrol/plan", json=plan_payload_without_mission_mode())

    assert invalid.status_code == 422
    assert missing.status_code == 422
    assert connection.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0


def plan_payload_without_mission_mode():
    payload = plan_payload()
    payload.pop("mission_mode")
    return payload


def test_forest_health_mission_mode_is_persisted_separately_from_planner(patrol_client):
    client, connection, _ = patrol_client
    response = client.post("/api/v1/patrol/plan", json=plan_payload(mission_mode="forest_health"))

    assert response.status_code == 200, response.text
    row = connection.execute("SELECT mode, mission_mode, planner FROM patrol_missions").fetchone()
    assert tuple(row) == (None, "forest_health", "risk_weighted_multi")


def test_patrol_rejects_snapshot_owned_by_another_sector(patrol_client):
    client, connection, snapshot = patrol_client
    snapshot.manifest["sector_id"] = "different-sector"
    response = client.post("/api/v1/patrol/plan", json=plan_payload())

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SNAPSHOT_SECTOR_MISMATCH"
    assert connection.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0


def test_patrol_api_enforces_agl_and_gust_boundaries(patrol_client):
    client, connection, snapshot = patrol_client

    low = client.post("/api/v1/patrol/plan", json=plan_payload(agl_m=39.99))
    high = client.post("/api/v1/patrol/plan", json=plan_payload(agl_m=180.01))
    assert low.status_code == 422
    assert low.json()["error"]["code"] == "TERRAIN_COLLISION_RISK"
    assert high.status_code == 422
    assert high.json()["error"]["code"] == "THERMAL_GSD_BLUR"

    snapshot.weather["gust_mps"] = 12.01
    gust = client.post("/api/v1/patrol/plan", json=plan_payload())
    assert gust.status_code == 403
    assert gust.json()["error"]["code"] == "STOP_WEATHER"
    assert connection.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0


def test_risk_weighted_multi_patrol_prioritizes_highest_risk_cell(patrol_client):
    client, connection, snapshot = patrol_client
    response = client.post("/api/v1/patrol/plan", json=plan_payload())

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["simulated"] is True
    assert result["planner"] == "risk_weighted_multi"
    mission = connection.execute("SELECT mode, mission_mode, planner FROM patrol_missions").fetchone()
    assert tuple(mission) == (None, "wildfire", "risk_weighted_multi")
    assert len(result["routes"]) == 2
    assert len(result["metrics"]["energy_by_uav_wh"]) == 2
    assert result["metrics"]["usable_energy_wh"] == 480
    assert result["metrics"]["min_remaining_wh"] >= 120
    assert "relay_available" in result["relay"]
    assert result["communication"]["clearance_assumption_m"] == 15

    risks = compute_snapshot(snapshot)["risk_grid"]
    selected = result["routes"][0]["waypoints"][1]
    expected_row, expected_col = sorted(
        ((row, col) for row in range(len(risks)) for col in range(len(risks[0])) if (row, col) != (0, 0)),
        key=lambda cell: (-risks[cell[0]][cell[1]], cell[0], cell[1]),
    )[0]
    assert round(selected[0] / 30) == expected_col
    assert round(selected[1] / 30) == expected_row
    assert connection.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 1


def test_incident_assessment_rejects_snapshot_owned_by_another_sector(patrol_client):
    client, connection, snapshot = patrol_client
    snapshot.manifest["sector_id"] = "different-sector"
    response = client.post(
        "/api/v1/incidents/assess",
        json={
            "sector_id": "test-sector",
            "snapshot_id": "liangshan_teaching_v1",
            "delta_t_c": 185,
            "smoke_conf": 0.91,
            "location": [102.1, 27.1],
            "wind_ms": 6.2,
            "wind_dir_deg": 225,
            "slope_deg": 20,
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SNAPSHOT_SECTOR_MISMATCH"
    assert connection.execute("SELECT COUNT(*) FROM fire_incidents").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM dispatch_audit_logs").fetchone()[0] == 0


def test_incident_approval_uses_same_snapshot_mission_and_verified_token(patrol_client, monkeypatch):
    client, connection, snapshot = patrol_client
    snapshot.weather.update({"gust_mps": 5, "wind_direction_deg": 270})
    monkeypatch.setattr(
        routes,
        "assess_roads",
        lambda *args: {"status": "SAFE_ROUTE_FOUND", "route": {"geometry": {"type": "LineString", "coordinates": []}}, "warnings": []},
    )
    planned = client.post("/api/v1/patrol/plan", json=plan_payload(uav_count=1, enable_relay=False))
    assert planned.status_code == 200, planned.text
    mission_id = planned.json()["mission_id"]
    assessed_response = client.post("/api/v1/incidents/assess", json={
        "sector_id": "test-sector", "snapshot_id": "liangshan_teaching_v1", "delta_t_c": 185,
        "smoke_conf": 0.91, "location": [102.1, 27.1], "mission_id": mission_id,
    })
    assert assessed_response.status_code == 200, assessed_response.text
    assessed = assessed_response.json()
    routing = assessed["routing"]
    assert assessed["triage"]["method"] == "dual_indicator_rules"
    assert assessed["triage"]["sensor_fusion"] is False
    assert assessed["triage"]["input_origin"] == "scenario_input"
    assert assessed["triage"]["verdict"] == "CONFIRMED_WILDFIRE"
    assert routing["status"] == "SAFE_ROUTE_FOUND"
    assert routing["safety_context"]["flight_check_passed"] is True
    assert routing["safety_context"]["mission_id"] == mission_id
    assert routing["safety_context"]["snapshot_id"] == assessed["snapshot_id"]
    assert routing["confirmation_token"]

    approval = client.post("/api/v1/hitl/dispatch", json={
        "incident_id": assessed["incident_id"], "action": "approve", "route_id": routing["route_id"],
        "confirmation_token": routing["confirmation_token"], "commander_name": "教学模拟指挥员",
        "reason": "同快照任务安全校验通过", "manual_confirmed": True,
    })
    assert approval.status_code == 200, approval.text
    assert approval.json()["state"] == "APPROVED"
    assert client.get(f"/api/v1/audit/dispatch/{assessed['incident_id']}").json()["valid"] is True
    assert connection.execute("SELECT COUNT(*) FROM telemetry_events WHERE mission_id=?", (mission_id,)).fetchone()[0] > 0


def test_agent_incident_result_never_contains_approval_token(patrol_client, monkeypatch):
    client, _, snapshot = patrol_client
    snapshot.weather.update({"gust_mps": 5, "wind_direction_deg": 270})
    monkeypatch.setattr(
        routes,
        "assess_roads",
        lambda *args: {"status": "SAFE_ROUTE_FOUND", "route": {"geometry": {"type": "LineString", "coordinates": []}}, "warnings": []},
    )
    response = client.post("/api/v1/agent/command", json={
        "text": "研判火情：温升 90°C，烟雾置信度 0.82，坐标 102.1,27.1",
        "agent_mode": "template", "sector_id": "test-sector",
    })
    assert response.status_code == 200, response.text
    result = response.json()["tool_result"]
    assert result["approval_available"] is False
    assert result["routing"]["route_id"] is None
    assert result["routing"]["confirmation_token"] is None


def test_incident_rejects_mission_from_another_snapshot(patrol_client):
    client, _, snapshot = patrol_client
    snapshot.weather.update({"gust_mps": 5, "wind_direction_deg": 270})
    response = client.post("/api/v1/incidents/assess", json={
        "sector_id": "test-sector", "snapshot_id": "liangshan_teaching_v1", "delta_t_c": 185,
        "smoke_conf": 0.91, "location": [102.1, 27.1], "mission_id": "nonexistent",
    })
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "MISSION_SNAPSHOT_MISMATCH"


def test_no_safe_route_approval_rolls_back_state_and_audit(patrol_client, monkeypatch):
    client, connection, _ = patrol_client
    monkeypatch.setattr(
        routes,
        "assess_roads",
        lambda *args: {"status": "NO_SAFE_ROUTE", "route_id": None, "confirmation_token": None, "warnings": ["NO_SAFE_ROUTE"]},
    )
    assessed_response = client.post(
        "/api/v1/incidents/assess",
        json={
            "sector_id": "test-sector",
            "snapshot_id": "liangshan_teaching_v1",
            "delta_t_c": 185,
            "smoke_conf": 0.91,
            "location": [102.1, 27.1],
            "wind_ms": 6.2,
            "wind_dir_deg": 225,
            "slope_deg": 20,
        },
    )
    assert assessed_response.status_code == 200, assessed_response.text
    assessed = assessed_response.json()
    audit_before = connection.execute("SELECT COUNT(*) FROM dispatch_audit_logs WHERE incident_id = ?", (assessed["incident_id"],)).fetchone()[0]
    state_before = connection.execute("SELECT state FROM fire_incidents WHERE id = ?", (assessed["incident_id"],)).fetchone()[0]

    blocked = client.post(
        "/api/v1/hitl/dispatch",
        json={
            "incident_id": assessed["incident_id"],
            "action": "approve",
            "route_id": "unsafe-route",
            "confirmation_token": "unsafe-token",
            "commander_name": "教学指挥员",
            "reason": "测试无安全路线审批拦截",
        },
    )

    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "GUARD_BLOCKED"
    assert connection.execute("SELECT state FROM fire_incidents WHERE id = ?", (assessed["incident_id"],)).fetchone()[0] == state_before == "ASSESSED"
    assert connection.execute("SELECT COUNT(*) FROM dispatch_audit_logs WHERE incident_id = ?", (assessed["incident_id"],)).fetchone()[0] == audit_before


def test_patrol_rejects_gust_strictly_above_12_and_accepts_boundary(patrol_client):
    client, _, snapshot = patrol_client
    snapshot.weather["gust_mps"] = 12.0
    accepted = client.post("/api/v1/patrol/plan", json=plan_payload(uav_count=1, enable_relay=False))
    assert accepted.status_code == 200, accepted.text
    assert "GUST_BOUNDARY_12_MPS" in accepted.json()["warnings"]

    snapshot.weather["gust_mps"] = 12.01
    rejected = client.post("/api/v1/patrol/plan", json=plan_payload(uav_count=1, enable_relay=False))
    assert rejected.status_code == 403
    assert rejected.json()["error"]["code"] == "STOP_WEATHER"

def test_agent_command_executes_patrol_tool_with_parsed_arguments(patrol_client):
    client, connection, _ = patrol_client
    response = client.post(
        "/api/v1/agent/command",
        json={"text": "对凉山样区规划 AGL 120m 双机巡查", "agent_mode": "template", "sector_id": "test-sector"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool_name"] == "plan_patrol"
    assert body["tool_payload"] == {
        "sector_id": "test-sector",
        "snapshot_id": "liangshan_teaching_v1",
        "agl_m": 120.0,
        "uav_count": 2,
        "mission_mode": "wildfire",
        "enable_relay": False,
        "planner": "risk_weighted_multi",
        "flight_mode": "terrain_following",
    }
    assert body["tool_result"]["mission_id"]
    assert body["tool_result"]["routes"]
    assert connection.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 1


def test_agent_fire_assessment_requires_observed_inputs(patrol_client):
    client, connection, _ = patrol_client
    response = client.post(
        "/api/v1/agent/command",
        json={"text": "请研判凉山样区火情", "agent_mode": "template", "sector_id": "test-sector"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["clarification_required"] is True
    assert body["tool_payload"] is None
    assert "不会假定未观测数据" in body["message"]
    assert connection.execute("SELECT COUNT(*) FROM fire_incidents").fetchone()[0] == 0


def test_agent_fire_assessment_explains_deterministic_triage(patrol_client):
    client, connection, _ = patrol_client
    response = client.post(
        "/api/v1/agent/command",
        json={
            "text": "研判火情：温升 90°C，烟雾置信度 0.82，坐标 102.1,27.1，风速 4 m/s，风向 45 度，坡度 12 度",
            "agent_mode": "template",
            "sector_id": "test-sector",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["clarification_required"] is False
    assert body["tool_name"] == "assess_incident"
    assert body["tool_result"]["triage"]["verdict"] == "CONFIRMED_WILDFIRE"
    assert "教学近似研判" in body["message"]
    assert "不是真实预测" in body["message"]
    assert "未批准或触发处置" in body["message"]
    assert connection.execute("SELECT COUNT(*) FROM fire_incidents").fetchone()[0] == 0


def test_agent_command_requires_altitude_and_uav_count_before_planning(patrol_client):
    client, connection, _ = patrol_client
    response = client.post(
        "/api/v1/agent/command",
        json={"text": "帮我规划一次巡检", "agent_mode": "template", "sector_id": "test-sector"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["clarification_required"] is True
    assert body["tool_payload"] is None
    assert connection.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0


@pytest.mark.parametrize("height,gust,status",[(39,8,422),(40,12,200),(180,12,200),(181,8,422),(100,12.01,403),(100,None,503)])
def test_snapshot_replay_guard_matrix(patrol_client,record_property,height,gust,status):
    c,db,snapshot=patrol_client
    snapshot.weather.update(gust_mps=gust, freshness="historical", source_mode="snapshot")
    r=c.post("/api/v1/patrol/plan",json=plan_payload(agl_m=height,uav_count=1,planner="uniform_single"))
    assert r.status_code == status, r.text[:200]
    saved=db.execute("SELECT count(*) FROM patrol_missions").fetchone()[0]
    evidence=dict(agl=height,gust=gust,status=r.status_code,missions=saved)
    if status!=200:
        assert saved==0
        evidence["code"]=r.json()["error"]["code"]
    else:
        result=r.json()
        frames=result["telemetry"]
        assert frames and all(40<=e["agl_m"]<=180 for e in frames)
        remaining=min(e["battery_wh"] for e in frames)
        assert remaining>=120
        margin=min(e["los_margin_m"] for e in frames)
        assert saved==1 and (not result["metrics"]["usable"] or margin>=0)
        evidence.update(min_battery_wh=remaining,min_los_margin_m=margin,usable=result["metrics"]["usable"])
    record_property("guard",json.dumps(evidence))


@pytest.mark.parametrize("key,value", [("relative_humidity_pct",110),("temperature_c",None),
                                         ("wind_speed_mps",-1),("precipitation_mm",False)])
def test_invalid_offline_weather_is_not_a_safe_plan(patrol_client,key,value):
    c,db,snapshot=patrol_client
    snapshot.weather[key]=value
    r=c.post("/api/v1/patrol/plan",json=plan_payload())
    assert r.status_code==422 and r.json()["error"]["code"]=="INVALID_WEATHER"
    assert db.execute("SELECT count(*) FROM patrol_missions").fetchone()[0]==0
