import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.migrations import initialize_database
from app.main import app

client = TestClient(app)


@pytest.fixture

def anomaly_api(monkeypatch, tmp_path):
    from app.api import routes

    connection = sqlite3.connect(tmp_path / "forest-health.db", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    initialize_database(connection)
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'forest-health.db'}", snapshot_root="data/seeds")
    previous_override = app.dependency_overrides.get(get_settings)
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    monkeypatch.setattr(routes, "get_connection", lambda _: connection)
    yield connection
    if previous_override is None:
        app.dependency_overrides.pop(get_settings, None)
    else:
        app.dependency_overrides[get_settings] = previous_override
    connection.close()


def create_payload(**overrides):
    return {
        "sector_id": "liangshan-teaching",
        "snapshot_id": "liangshan_teaching_v1",
        "location": [102.1, 27.1],
        "severity": "high",
        "uncertainty": 0.4,
        "evidence": ["人工观察到疑似冠层变色"],
        "notes": "需现场复核",
        **overrides,
    }


def test_create_list_and_review_anomaly_appends_verified_audit(anomaly_api):
    created = client.post("/api/v1/forest-health/anomalies", json=create_payload())
    assert created.status_code == 200
    record = created.json()["anomaly"]
    assert record["annotation_status"] == "pending_review"
    assert record["assessment_type"] == "suspected_anomaly_manual_review"
    assert "未进行自动识别或诊断" in record["classification_notice"]
    assert created.json()["identity_note"] == "未认证模拟身份"

    reviewed = client.patch(
        f"/api/v1/forest-health/anomalies/{record['anomaly_id']}/review",
        params={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1"},
        json={"annotation_status": "confirmed", "actor": "教学模拟核验员"},
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["anomaly"]["annotation_status"] == "confirmed"

    listed = client.get(
        "/api/v1/forest-health/anomalies",
        params={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1"},
    )
    assert listed.status_code == 200
    assert listed.json()["anomalies"][0]["annotation_status"] == "confirmed"
    rows = anomaly_api.execute("SELECT incident_id, action, payload_json FROM dispatch_audit_logs ORDER BY rowid").fetchall()
    assert [row["action"] for row in rows] == ["CREATE", "REVIEW"]
    assert all(row["incident_id"] is None for row in rows)
    assert json.loads(rows[0]["payload_json"])["anomaly"]["anomaly_id"] == record["anomaly_id"]


def test_update_is_audited_and_filter_does_not_leak_other_scopes(anomaly_api):
    first = client.post("/api/v1/forest-health/anomalies", json=create_payload()).json()["anomaly"]
    second = client.post("/api/v1/forest-health/anomalies", json=create_payload(location=[102.15, 27.15])).json()["anomaly"]
    updated = client.patch(
        f"/api/v1/forest-health/anomalies/{first['anomaly_id']}",
        params={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1"},
        json={"severity": "critical"},
    )
    assert updated.status_code == 200
    assert updated.json()["anomaly"]["priority"] == "P1"
    assert [row[0] for row in anomaly_api.execute("SELECT action FROM dispatch_audit_logs ORDER BY rowid")] == ["CREATE", "CREATE", "UPDATE"]
    hidden = client.patch(
        f"/api/v1/forest-health/anomalies/{second['anomaly_id']}",
        params={"sector_id": "liangshan-teaching", "snapshot_id": "other_snapshot"},
        json={"severity": "low"},
    )
    assert hidden.status_code == 422


def test_create_rejects_snapshot_scope_and_invalid_manual_input(anomaly_api):
    mismatch = client.post("/api/v1/forest-health/anomalies", json=create_payload(sector_id="tianmushan"))
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "SNAPSHOT_SECTOR_MISMATCH"
    invalid = client.post("/api/v1/forest-health/anomalies", json=create_payload(severity="unknown"))
    assert invalid.status_code == 422
    empty = client.patch(
        "/api/v1/forest-health/anomalies/not-found",
        params={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1"},
        json={},
    )
    assert empty.status_code == 422
    assert anomaly_api.execute("SELECT COUNT(*) FROM dispatch_audit_logs").fetchone()[0] == 0


def test_anomaly_records_are_only_visible_in_requested_scope(anomaly_api):
    anomaly = client.post("/api/v1/forest-health/anomalies", json=create_payload()).json()["anomaly"]
    not_found = client.patch(
        f"/api/v1/forest-health/anomalies/{anomaly['anomaly_id']}/review",
        params={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1"},
        json={"annotation_status": "rejected"},
    )
    assert not_found.status_code == 200
    wrong_sector = client.get(
        "/api/v1/forest-health/anomalies",
        params={"sector_id": "tianmushan", "snapshot_id": "liangshan_teaching_v1"},
    )
    assert wrong_sector.status_code == 422
    assert anomaly_api.execute("SELECT COUNT(*) FROM dispatch_audit_logs").fetchone()[0] == 2


def test_revisit_priority_rejection_and_grid_scope(anomaly_api):
    url = "/api/v1/forest-health/anomalies"
    invalid = client.post(url, json=create_payload(location=[102.9, 27.1]))
    assert invalid.status_code == 422
    mark = client.post(url, json=create_payload()).json()["anomaly"]
    scope = {"sector_id": mark["sector_id"], "snapshot_id": mark["snapshot_id"]}
    plan = dict(**scope, agl_m=100, uav_count=1, mission_mode="forest_health", enable_relay=True)
    result = client.post("/api/v1/patrol/plan", json=plan).json()
    target, = result["metrics"]["forest_revisits"]
    assert target["planned"] and target["anomaly_ids"] == [mark["anomaly_id"]]
    from pathlib import Path
    spacing = json.loads(Path("data/seeds/liangshan_teaching_v1/manifest.json").read_text(encoding="utf-8-sig"))["grid_spacing_m"]
    assert result["telemetry"][0]["xyz"][:2] == [target["col"] * spacing, target["row"] * spacing]
    review = url + "/" + mark["anomaly_id"] + "/review"
    assert client.patch(review, params=scope, json=dict(actor=" ", annotation_status="rejected")).status_code == 422
    assert client.patch(review, params=scope, json=dict(actor="模拟员", annotation_status="rejected")).status_code == 200
    assert client.post("/api/v1/patrol/plan", json=plan).json()["metrics"]["forest_revisits"] == []
    assert client.post("/api/v1/patrol/plan", json=dict(plan, thermal_case="smoke")).status_code == 422


def test_thermal_reconnect_resumes_before_and_after_alert(anomaly_api):
    plan = dict(sector_id="liangshan-teaching", snapshot_id="liangshan_teaching_v1",
                agl_m=100, uav_count=1, mission_mode="wildfire", enable_relay=True, thermal_case="smoke")
    result = client.post("/api/v1/patrol/plan", json=plan).json()
    url = "/api/v1/sim/stream/" + result["mission_id"]
    frames = client.get(url).text.strip().split("\n\n")
    assert sum("event: incident" in f for f in frames) == 1
    assert sum("event: complete" in f for f in frames) == 1
    index = next(i for i, f in enumerate(frames) if "event: incident" in f)
    for n, frame in enumerate(frames, 1):
        assert frame.startswith(f"id: {n}\n")
        d = json.loads(frame.split("data: ")[1])
        assert d["simulated"] is True
        if "event: telemetry" in frame:
            assert d["z_uav_m"] - d["dem_z_m"] == pytest.approx(d["agl_m"])
    assert client.get(url, params={"after":index}).text.strip().split("\n\n") == frames[index:]
    assert client.get(url, headers={"Last-Event-ID":str(index+1)}).text.strip().split("\n\n") == frames[index+1:]
    assert client.get(url, params={"after":len(frames)}).status_code == 204


def test_mcp_does_not_create_a_mission_or_approve(anomaly_api):
    args = dict(sector_id="liangshan-teaching", snapshot_id="liangshan_teaching_v1", agl_m=100, uav_count=1)
    url = "/api/v1/agent/mcp-study"
    r = client.post(url, json=args)
    assert r.status_code == 200, r.text[:200]
    assert r.json()["read_only"] and r.json()["plan_patrol"]["metrics"]["usable"]
    assert client.post(url, json=dict(args, agl_m=181)).status_code == 422
    assert client.post(url, json=dict(args, tool="approve")).status_code == 422
    assert anomaly_api.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0


def test_seasons_merge_grid_and_never_infer_recovery_from_absence(anomaly_api):
    url = "/api/v1/forest-health/anomalies"
    for season, level, point in [("2026-03","low",102.1),("2026-03","high",102.15),
                                 ("2026-10","critical",102.1),("2026-10","medium",102.1)]:
        r = client.post(url, json=create_payload(notes=season, severity=level, location=[point,27.1]))
        assert r.status_code == 200
    result = client.get(url,params=dict(sector_id="liangshan-teaching",snapshot_id="liangshan_teaching_v1")).json()
    comparison = result["comparison"]
    assert (comparison["earlier"],comparison["later"]) == ("2026-03","2026-10")
    assert [(c["previous"], c["current"]) for c in comparison["cells"]] == [("P4","P1"),("P2",None)]


def test_interactive_ablation_preserves_unsafe_trials_and_guard(anomaly_api):
    body = dict(sector_id="tianmushan_4km", snapshot_id="tianmushan_4km_20261216T132428", agl_m=100)
    url = "/api/v1/patrol/ablation"
    r = client.post(url,json=body)
    assert r.status_code == 200, r.text[:200]
    trials = r.json()["trials"]
    assert len(trials) == 5 and not trials[-1]["usable"]
    assert trials[-1]["los_pass_rate"] < 1
    assert client.post(url,json=dict(body,agl_m=220)).status_code == 422
    assert anomaly_api.execute("SELECT count(*) FROM patrol_missions").fetchone()[0] == 0
