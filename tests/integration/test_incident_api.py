import json

from fastapi.testclient import TestClient

from app.api import routes
from app.core.config import Settings
from app.main import app

client = TestClient(app)


BASE = {
    "sector_id": "liangshan-teaching",
    "snapshot_id": "liangshan_teaching_v1",
    "delta_t_c": 185,
    "smoke_conf": 0.91,
    "location": [102.10, 27.10],
    "wind_ms": 6.2,
    "wind_dir_deg": 225,
    "slope_deg": 20,
}


def test_assess_incident_contract():
    response = client.post("/api/v1/incidents/assess", json=BASE)
    assert response.status_code == 200
    body = response.json()
    assert body["triage"]["sensor_fusion"] is False
    assert body["triage"]["method"] == "dual_indicator_rules"
    assert body["triage"]["input_origin"] == "scenario_input"
    assert body["triage"]["verdict"] == "RECHECK_NEEDED"
    assert body["state"] == "ASSESSED"
    assert body["spread"]["status"] == "UNAVAILABLE_WEATHER"
    assert "spread" not in body["spread"]
    assert body["routing"]["status"] == "UNAVAILABLE_WEATHER"
    assert body["routing"]["confirmation_token"] is None
    assert body["triage"]["inputs"]["location"] == BASE["location"]
    assert body["triage"]["inputs"]["wind_ms"] == 5
    assert body["request_id"]


def test_assess_rejects_invalid_weather():
    payload = {**BASE, "wind_ms": 60.1}
    response = client.post("/api/v1/incidents/assess", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_incident_assessment_rejects_coordinate_outside_exact_bbox():
    response = client.post("/api/v1/incidents/assess", json={**BASE, "location": [102.21, 27.1]})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "LOCATION_OUTSIDE_SNAPSHOT"


def test_registered_burn_id_is_marked_unverified_and_not_trusted():
    response = client.post("/api/v1/incidents/assess", json={**BASE, "registered_burn_id": "invented-id"})
    assert response.status_code == 200
    body = response.json()
    assert body["triage"]["sensor_fusion"] is False
    assert body["triage"]["method"] == "dual_indicator_rules"
    assert body["triage"]["input_origin"] == "scenario_input"
    assert body["triage"]["verdict"] == "RECHECK_NEEDED"
    assert body["triage"]["registered_burn_verification"] == {"claimed_id": "invented-id", "status": "UNVERIFIED"}
    assert any("未经核验" in warning for warning in body["warnings"])


def test_missing_snapshot_weather_does_not_invent_zero_wind_or_direction(monkeypatch):
    snapshot = routes.load_snapshot(__import__("pathlib").Path("data/seeds"), BASE["snapshot_id"])
    snapshot.weather.pop("gust_mps", None)
    monkeypatch.setattr(routes, "load_snapshot", lambda root, snapshot_id: snapshot)
    response = client.post("/api/v1/incidents/assess", json=BASE)
    assert response.status_code == 200
    body = response.json()
    assert body["triage"]["sensor_fusion"] is False
    assert body["triage"]["method"] == "dual_indicator_rules"
    assert body["triage"]["input_origin"] == "scenario_input"
    assert body["triage"]["verdict"] == "RECHECK_NEEDED"
    assert "wind_ms" not in body["triage"]["inputs"]
    assert "wind_dir_deg" not in body["triage"]["inputs"]
    assert body["spread"]["status"] == "UNAVAILABLE_WEATHER"
    assert body["routing"]["status"] == "UNAVAILABLE_WEATHER"


def test_dispatch_reject_flows_through_pending_approval_and_audit_verifies(monkeypatch):
    from pathlib import Path

    snapshot = routes.load_snapshot(Path("data/seeds"), BASE["snapshot_id"])
    snapshot.weather["wind_direction_deg"] = 225
    monkeypatch.setattr(routes, "load_snapshot", lambda root, snapshot_id: snapshot)
    monkeypatch.setattr(routes, "assess_roads", lambda *args: {"status": "SAFE_ROUTE_FOUND", "route": None, "warnings": []})
    assessed = client.post("/api/v1/incidents/assess", json=BASE).json()
    routing = assessed["routing"]
    response = client.post("/api/v1/hitl/dispatch", json={
        "incident_id": assessed["incident_id"], "action": "reject",
        "route_id": "unavailable", "confirmation_token": "reject-token",
        "commander_name": "演示指挥员", "reason": "人工拒绝",
    })
    assert response.status_code == 200
    assert response.json()["state"] == "REJECTED"
    audit = client.get(f"/api/v1/audit/dispatch/{assessed['incident_id']}").json()
    assert audit["valid"] is True
    assert all(event["valid"] for event in audit["events"])


def test_dispatch_approve_requires_token_and_safe_context():
    assessed = client.post("/api/v1/incidents/assess", json=BASE).json()
    routing = assessed["routing"]
    payload = {
        "incident_id": assessed["incident_id"], "action": "approve",
        "route_id": routing["route_id"] or "unavailable", "confirmation_token": "wrong-token",
        "commander_name": "演示指挥员", "reason": "错误令牌拒绝路径", "manual_confirmed": True,
    }
    response = client.post("/api/v1/hitl/dispatch", json=payload)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "GUARD_BLOCKED"


def test_dispatch_approve_is_blocked_without_same_snapshot_safe_mission():
    assessed = client.post("/api/v1/incidents/assess", json=BASE).json()
    routing = assessed["routing"]
    assert routing["status"] == "UNAVAILABLE_WEATHER"
    assert routing["route_id"] is None
    assert routing["confirmation_token"] is None
    response = client.post("/api/v1/hitl/dispatch", json={
        "incident_id": assessed["incident_id"], "action": "approve",
        "route_id": "forged-route", "confirmation_token": "forged",
        "commander_name": "教学模拟指挥员", "reason": "安全边界拒绝路径", "manual_confirmed": True,
    })
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "GUARD_BLOCKED"


def test_dispatch_approve_requires_commander_signature():
    assessed = client.post("/api/v1/incidents/assess", json=BASE).json()
    routing = assessed["routing"]
    response = client.post("/api/v1/hitl/dispatch", json={
        "incident_id": assessed["incident_id"], "action": "approve",
        "route_id": routing["route_id"], "confirmation_token": routing["confirmation_token"],
    })
    assert response.status_code == 422


def test_registered_burn_does_not_enter_pending_dispatch():
    payload = {**BASE, "registered_burn_id": "burn-1"}
    response = client.post("/api/v1/incidents/assess", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["triage"]["sensor_fusion"] is False
    assert body["triage"]["method"] == "dual_indicator_rules"
    assert body["triage"]["input_origin"] == "scenario_input"
    assert body["triage"]["verdict"] == "RECHECK_NEEDED"
    assert body["triage"]["registered_burn_verification"]["status"] == "UNVERIFIED"
    assert body["state"] == "ASSESSED"
    assert body["routing"]["confirmation_token"] is None
