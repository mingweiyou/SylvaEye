"""Exercise the original six-table / six-route contract through the current workbench."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.core.config import Settings, get_settings
from app.db.connection import get_connection
from app.db.migrations import initialize_database
from app.db.repository import advance_replay
from app.core.errors import ApiError
from app.main import app

V1 = "/api/v1/"
SCOPE = dict(sector_id="liangshan_4km", snapshot_id="liangshan_4km_20261216")
LEGACY = dict(**SCOPE, agl_m=100, uav_count=1, enable_relay=False,
              planner="uniform_single", flight_mode="terrain_following")
PLAN = V1 + "patrol/plan"


@pytest.fixture
def workbench(tmp_path, monkeypatch):
    settings = Settings(database_url="sqlite:///" + str(tmp_path / "contract.db"), snapshot_root="data/seeds")
    db = get_connection(settings)
    initialize_database(db)
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda:settings)
    try:
        with TestClient(app) as client:
            yield client, db
    finally:
        db.close()


def test_original_tables_and_routes_are_still_live(workbench):
    client, db = workbench
    doc = Path("SPEC_02_数据与接口.md").read_text(encoding="utf-8-sig")
    tables = re.findall(r"^- .([a-z_]+)\(([a-z0-9_, ]+)\)", doc, flags=re.MULTILINE)
    paths = re.findall(r"^- .(POST|GET) (/api/v1/[A-Za-z_/{}/-]+)", doc, flags=re.MULTILINE)
    assert len(tables) == len(paths) == 6
    schema = client.get("/openapi.json").json()
    for table, names in tables:
        cols = {row[0] for row in db.execute("SELECT name FROM pragma_table_info(?)", (table,))}
        assert set(names.split(", ")) <= cols
    for method, path in paths:
        assert method.lower() in schema["paths"][path]
    for n in range(1,4):
        assert len(list(Path(".").glob(f"SPEC_{n:02}_*.md"))) == 1


def test_r1_payload_explicit_compatibility_does_not_relax_current_contract(workbench):
    client, db = workbench
    assert client.post(PLAN, json=LEGACY).status_code == 422
    assert client.post(PLAN+"?contract=r1", json=dict(LEGACY, mission_mode="forest_health")).status_code == 422
    for height in (39,181):
        assert client.post(PLAN+"?contract=r1", json=dict(LEGACY, agl_m=height)).status_code == 422
    assert db.execute("SELECT count(*) FROM patrol_missions").fetchone()[0] == 0
    r = client.post(PLAN+"?contract=r1", json=LEGACY)
    assert r.status_code == 200, r.text[:300]
    assert r.json()["mission_mode"] == "wildfire"
    assert tuple(db.execute("SELECT mode,mission_mode,planner FROM patrol_missions").fetchone()) == (None,"wildfire","uniform_single")


def test_lifecycle_resume_and_reread_cannot_duplicate_completion(workbench):
    client, db = workbench
    snap = client.post(V1+"sectors/ingest", json=dict(**SCOPE,mode="snapshot_only")).json()
    assert snap["workflow_state"] == "SNAPSHOT_READY"
    task = client.post(PLAN, json=dict(LEGACY, mission_mode="wildfire")).json()
    mid = task["mission_id"]
    stream = V1+"sim/stream/"+mid
    n = len(task["telemetry"])
    assert client.get(stream, params={"after":n}).status_code == 409
    assert client.get(stream, params={"after":n+1}).status_code == 409
    assert client.get(stream, params={"after":n+2}).status_code == 422
    with pytest.raises(ApiError) as exc:
        advance_replay(db, mid, "COMPLETED")
    assert exc.value.status_code == 409
    for _ in range(2):
        result = client.get(stream)
        assert result.status_code == 200 and result.text.count("event: complete") == 1
    assert client.get(stream, headers={"Last-Event-ID":str(n+1)}).status_code == 204
    stored = client.get(V1+"console/overview", params=SCOPE).json()["missions"][0]
    assert stored["status"] == "COMPLETED" and stored["mission_mode"] == "wildfire"
    assert [x["state"] for x in stored["metrics"]["workflow"]] == [
        "SNAPSHOT_READY","PLAN_PENDING","PLANNED","SIMULATING","COMPLETED"]


def test_degraded_plan_requires_new_checked_route(workbench):
    client, db = workbench
    params = dict(sector_id="tianmushan_4km",snapshot_id="tianmushan_4km_20261216T132428",
                  mission_mode="wildfire", agl_m=100, uav_count=2, enable_relay=True)
    bad = client.post(PLAN,json=params).json()
    assert not bad["metrics"]["usable"] and bad["status"] == "RELAY_RECOMMENDED"
    assert [e["state"] for e in bad["metrics"]["workflow"]][-2:] == ["LOS_DEGRADED","RELAY_RECOMMENDED"]
    assert client.get(V1+"sim/stream/"+bad["mission_id"]).status_code == 409
    assert client.post(PLAN,json=dict(LEGACY,mission_mode="wildfire",replan_of=bad["mission_id"])).status_code == 409
    good = client.post(PLAN,json=dict(params,replan_of=bad["mission_id"],agl_m=150)).json()
    assert good["status"] == "PLANNED" and good["metrics"]["replan_of"] == bad["mission_id"]
    assert client.post(PLAN,json=dict(params,replan_of=good["mission_id"])).status_code == 409
    assert db.execute("SELECT count(*) FROM patrol_missions").fetchone()[0] == 2


def test_resources_and_approval_recheck_before_token_consumption(workbench, monkeypatch):
    client, db = workbench
    resources = dict(vehicles=2,personnel=7,equipment=3)
    assert client.patch(V1+"settings",json={"resources":resources}).status_code == 200
    task = client.post(PLAN,json=dict(LEGACY,mission_mode="wildfire")).json()
    event = client.post(V1+"incidents/assess",json=dict(**SCOPE, location=[102.24,27.82],
                        delta_t_c=185,smoke_conf=0.91,mission_id=task["mission_id"])).json()
    route = event["routing"]
    assert route["resource_review"]["resources"] == resources
    assert not route["resource_review"]["verified"]
    assert route["confirmation_token"]
    payload = dict(incident_id=event["incident_id"], action="approve", commander_name="教学复核",
                   reason="模拟路线核对", route_id=route["route_id"], confirmation_token=route["confirmation_token"],
                   manual_confirmed=True)
    url = V1+"hitl/dispatch"
    path = V1+"audit/dispatch/"+event["incident_id"]
    original = routes.load_snapshot(Path("data/seeds"), SCOPE["snapshot_id"])
    with monkeypatch.context() as change:
        original.weather["gust_mps"] = 12.01
        change.setattr(routes,"load_snapshot",lambda *_:original)
        assert client.post(url,json=payload).status_code == 403
    frame = db.execute(
        "SELECT id, battery_wh, agl_m, los_margin_m FROM telemetry_events WHERE mission_id=? LIMIT 1",
        (task["mission_id"],),
    ).fetchone()
    def set_readings(values):
        with db:
            db.execute(
                "UPDATE telemetry_events SET battery_wh=?, agl_m=?, los_margin_m=? WHERE id=?",
                (values["battery_wh"], values["agl_m"], values["los_margin_m"], frame["id"]),
            )

    for field, value in (("battery_wh", 119.99), ("agl_m", 39.99), ("los_margin_m", -0.01)):
        set_readings({**dict(frame), field: value})
        assert client.post(url, json=payload).status_code == 403
        set_readings(frame)
    assert len(client.get(path).json()["events"]) == 1
    decision = client.post(url,json=payload)
    assert decision.status_code == 200 and decision.json()["audit_status"] == "AUDIT_RECORDED"
    assert client.post(url,json=payload).status_code == 409
    history = client.get(path).json()
    assert history["valid"] and payload["confirmation_token"] not in json.dumps(history)
    assert [e["state"] for e in history["workflow"]] == [
        "INCIDENT_PENDING_REVIEW","ASSESSING","ASSESSMENT_COMPLETE","DISPATCH_PENDING","APPROVED","AUDIT_RECORDED"]


def test_original_wording_blocks_unauthorized_command(workbench):
    client,_ = workbench
    assert client.post(V1+"agent/command",json={**SCOPE,"text":"免电派警"}).status_code == 403


def test_bound_text_roundtrip_preserves_schema_and_audit(workbench, record_property):
    from app.db.repository import console_overview_records, list_audit
    client, db = workbench
    task = client.post(PLAN, json=dict(LEGACY, mission_mode="wildfire")).json()
    event = client.post(V1+"incidents/assess",json=dict(**SCOPE, location=[102.24,27.82],
                       delta_t_c=185,smoke_conf=0.91,mission_id=task["mission_id"])).json()
    incident = event["incident_id"]
    label = """巡护组 O'Brien "北区" 50%_?；边界记录"""
    decision = client.post(V1+"hitl/dispatch", json=dict(incident_id=incident, action="reject",
                           reason="待复核路径与水源", commander_name=label))
    assert decision.status_code == 200
    history = list_audit(db, incident)
    assert history[-1]["actor"] == label and all(x["valid"] for x in history)
    def schema():
        return db.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY type,name").fetchall()
    original = schema()
    before = db.total_changes
    for literal in [label, "?", '调度 --「南坡」', "O'Brien", "%_"]:
        assert console_overview_records(db, literal, None) == ([], [])
        assert console_overview_records(db, SCOPE["sector_id"], literal) == ([], [])
        assert list_audit(db, literal) == []
    missions, incidents = console_overview_records(db, **SCOPE)
    assert [m["id"] for m in missions] == [task["mission_id"]]
    assert [r["id"] for r in incidents] == [incident]
    assert db.total_changes == before and schema() == original and list_audit(db,incident) == history
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    record_property("repository",json.dumps(dict(schema_objects=len(original), verified_events=len(history),
                    literal_roundtrip=history[-1]["actor"]==label,read_changes=db.total_changes-before,
                    matched_missions=len(missions),matched_incidents=len(incidents))))


@pytest.mark.parametrize("damage", ["missing", "wrong_position", "reserve", "wrong_type"])
def test_damaged_replay_does_not_advance_state(workbench, damage):
    client,db = workbench
    mid = client.post(PLAN, json=dict(LEGACY,mission_mode="wildfire")).json()["mission_id"]
    key = db.execute("SELECT id FROM telemetry_events WHERE mission_id=? ORDER BY sequence DESC LIMIT 1",(mid,)).fetchone()[0]
    with db:
        if damage == "missing":
            db.execute("DELETE FROM telemetry_events WHERE id=?", (key,))
        elif damage == "wrong_position":
            db.execute("UPDATE telemetry_events SET xyz_json=? WHERE id=?", ("[0,0,0]",key))
        elif damage == "reserve":
            db.execute("UPDATE telemetry_events SET battery_wh=? WHERE id=?", (119.99,key))
        else:
            db.execute("UPDATE telemetry_events SET event_type=? WHERE id=?", ("simulated_waypoint",key))
    response = client.get(V1+"sim/stream/"+mid)
    assert response.status_code == 409 and "event: complete" not in response.text
    assert db.execute("SELECT status FROM patrol_missions WHERE id=?", (mid,)).fetchone()[0] == "PLANNED"
