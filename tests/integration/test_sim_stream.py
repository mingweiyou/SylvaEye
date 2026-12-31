import json
import sqlite3
from copy import deepcopy
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import routes
from app.data_sources.snapshots import load_snapshot
from app.db.migrations import initialize_database
from app.main import app

client = TestClient(app)
SNAPSHOT = load_snapshot(Path("data/seeds"), "liangshan_teaching_v1")


def _plan_mission(monkeypatch) -> str:
    snapshot = deepcopy(SNAPSHOT)
    snapshot.weather.update({"freshness": "fresh", "source_mode": "online"})
    monkeypatch.setattr(routes, "load_snapshot", lambda *args: snapshot)
    response = client.post(
        "/api/v1/patrol/plan",
        json={
            "sector_id": "liangshan-teaching",
            "snapshot_id": "liangshan_teaching_v1",
            "agl_m": 100,
            "uav_count": 1,
            "mission_mode": "wildfire",
            "enable_relay": False,
            "planner": "uniform_single",
            "flight_mode": "terrain_following",
        },
    )
    assert response.status_code == 200
    return response.json()["mission_id"]


def test_console_overview_empty_database_and_required_sector(monkeypatch, tmp_path) -> None:
    # Exercise a known configured version even in a clean install without .env.
    settings = routes.get_settings().model_copy(update={"algorithm_version": "0.1.0-scaffold"})
    monkeypatch.setitem(client.app.dependency_overrides, routes.get_settings, lambda: settings)
    connection = sqlite3.connect(tmp_path / "console-empty.db", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    initialize_database(connection)
    monkeypatch.setattr(routes, "get_connection", lambda settings: connection)

    missing_sector = client.get("/api/v1/console/overview")
    assert missing_sector.status_code == 422
    response = client.get("/api/v1/console/overview", params={"sector_id": "sector-a"}, headers={"X-Request-ID": "console-empty"})

    assert response.status_code == 200
    assert response.json() == {
        "sector_id": "sector-a",
        "snapshot_id": None,
        "missions": [],
        "incidents": [],
        "request_id": "console-empty",
        "algorithm_version": "0.1.0-scaffold",
    }
    connection.close()


def test_console_overview_returns_latest_mission_telemetry_and_scoped_incidents(monkeypatch, tmp_path) -> None:
    connection = sqlite3.connect(tmp_path / "console-data.db", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    initialize_database(connection)
    connection.execute("INSERT INTO forest_sectors VALUES (?, ?, ?, ?, ?, ?, ?)", ("sector-a", "A", "{}", "dem", None, None, "2026-01-01T00:00:00Z"))
    connection.execute("INSERT INTO forest_sectors VALUES (?, ?, ?, ?, ?, ?, ?)", ("sector-b", "B", "{}", "dem", None, None, "2026-01-01T00:00:00Z"))
    connection.execute("INSERT INTO dem_weather_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", ("snapshot-a", "sector-a", "{}", None, "{}", None, "{}", "2026-01-01T00:00:00Z", "checksum-a"))
    connection.execute("INSERT INTO dem_weather_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", ("snapshot-b", "sector-b", "{}", None, "{}", None, "{}", "2026-01-01T00:00:00Z", "checksum-b"))
    connection.execute("INSERT INTO dem_weather_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", ("snapshot-a2", "sector-a", "{}", None, "{}", None, "{}", "2026-01-01T00:00:00Z", "checksum-a2"))
    connection.execute(
        "INSERT INTO patrol_missions (id, sector_id, snapshot_id, uav_count, metrics_json, routes_3d_json, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("mission-a", "sector-a", "snapshot-a", 1, '{"coverage":0.9}', '[{"uav_id":"uav-1"}]', "PLANNED", "2026-01-02T03:04:05Z"),
    )
    connection.execute(
        "INSERT INTO patrol_missions (id, sector_id, snapshot_id, uav_count, metrics_json, routes_3d_json, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("mission-b", "sector-b", "snapshot-b", 1, "{}", "[]", "PLANNED", "2026-01-03T03:04:05Z"),
    )
    connection.execute(
        "INSERT INTO patrol_missions (id, sector_id, snapshot_id, uav_count, metrics_json, routes_3d_json, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("mission-a2", "sector-a", "snapshot-a2", 1, "{}", "[]", "PLANNED", "2026-01-04T03:04:05Z"),
    )
    for event_id, sequence, ts, xyz in (("event-old", 1, "2026-01-02T03:04:06Z", [1, 2, 3]), ("event-new", 2, "2026-01-02T03:04:07Z", [4, 5, 6])):
        connection.execute(
            "INSERT INTO telemetry_events (id, mission_id, uav_id, sequence, xyz_json, agl_m, gsd_m_px, los_margin_m, battery_wh, event_type, ts) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (event_id, "mission-a", "uav-1", sequence, json.dumps(xyz), 100, 0.02, 10, 500, "POSITION", ts),
        )
    connection.execute(
        "INSERT INTO fire_incidents (id, sector_id, snapshot_id, verdict, state, created_at, route_json, evidence_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("incident-a", "sector-a", "snapshot-a", "RECHECK_NEEDED", "ASSESSED", "2026-01-02T04:00:00Z", '{"status":"NO_SAFE_ROUTE"}', '{"inputs":{"location":[102.1,27.1]}}'),
    )
    connection.execute(
        "INSERT INTO fire_incidents (id, sector_id, snapshot_id, verdict, state, created_at, route_json, evidence_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("incident-b", "sector-b", "snapshot-b", "CONFIRMED_WILDFIRE", "ASSESSED", "2026-01-03T04:00:00Z", '{"status":"SAFE_ROUTE_FOUND"}', '{"inputs":{"location":[103,28]}}'),
    )
    connection.commit()
    monkeypatch.setattr(routes, "get_connection", lambda settings: connection)

    response = client.get("/api/v1/console/overview", params={"sector_id": "sector-a", "snapshot_id": "snapshot-a"})

    assert response.status_code == 200
    body = response.json()
    assert body["sector_id"] == "sector-a"
    assert body["snapshot_id"] == "snapshot-a"
    assert [mission["mission_id"] for mission in body["missions"]] == ["mission-a"]
    mission = body["missions"][0]
    assert mission["created_at"] == "2026-01-02T03:04:05Z"
    assert mission["metrics"] == {"coverage": 0.9}
    assert mission["routes"] == [{"uav_id": "uav-1"}]
    assert mission["latest_telemetry"] == [{
        "uav_id": "uav-1", "sequence": 2, "position": [4, 5, 6], "agl_m": 100,
        "gsd_m_px": 0.02, "los_margin_m": 10, "battery_wh": 500,
        "event_type": "POSITION", "ts": "2026-01-02T03:04:07Z",
    }]
    assert body["incidents"] == [{
        "incident_id": "incident-a", "verdict": "RECHECK_NEEDED", "state": "ASSESSED",
        "created_at": "2026-01-02T04:00:00Z", "route_status": "NO_SAFE_ROUTE", "location": [102.1, 27.1],
    }]
    for params in [{"sector_id":"sector-a","snapshot_id":"snapshot-b"},
                   {"sector_id":"林区 O'Brien","snapshot_id":"snapshot-a"},
                   {"sector_id":"sector-a","snapshot_id":"O'Brien %"}]:
        isolated = client.get("/api/v1/console/overview", params=params)
        assert isolated.status_code == 200
        assert isolated.json()["missions"] == [] and isolated.json()["incidents"] == []
    unfiltered_snapshot = client.get("/api/v1/console/overview", params={"sector_id": "sector-a"})
    assert unfiltered_snapshot.status_code == 200
    assert [mission["mission_id"] for mission in unfiltered_snapshot.json()["missions"]] == ["mission-a2", "mission-a"]
    assert [incident["incident_id"] for incident in unfiltered_snapshot.json()["incidents"]] == ["incident-a"]
    connection.close()


def test_sim_stream_emits_ordered_simulated_events(monkeypatch) -> None:
    mission_id = _plan_mission(monkeypatch)
    response = client.get(f"/api/v1/sim/stream/{mission_id}")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    blocks = [block for block in response.text.strip().split("\n\n") if block]
    ids = [int(next(line.split(": ", 1)[1] for line in block.splitlines() if line.startswith("id:"))) for block in blocks]
    event_names = [next(line.split(": ", 1)[1] for line in block.splitlines() if line.startswith("event:")) for block in blocks]
    payloads = [json.loads(next(line.split(": ", 1)[1] for line in block.splitlines() if line.startswith("data:"))) for block in blocks]

    assert ids == list(range(1, len(ids) + 1))
    assert "telemetry" in event_names
    assert event_names[-1] == "complete"
    assert all(payload["simulated"] is True for payload in payloads)

    path = f"/api/v1/sim/stream/{mission_id}"
    resumed = client.get(path, params={"after": 1}, headers={"Last-Event-ID": "2"})
    assert resumed.text.strip().split("\n\n") == blocks[2:]
    assert client.get(path, params={"after": ids[-2]}).text.strip() == blocks[-1]
    assert client.get(path, headers={"Last-Event-ID": str(ids[-1])}).status_code == 204


def test_sim_stream_unknown_mission_returns_404() -> None:
    response = client.get("/api/v1/sim/stream/unknown-mission")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_stream_invalid_cursor_and_terminal_redelivery(monkeypatch, record_property):
    mission_id = _plan_mission(monkeypatch)
    path = "/api/v1/sim/stream/" + mission_id
    for cursor in ("-1", "2.5", "bad", "9"*20):
        response = client.get(path, headers={"Last-Event-ID": cursor})
        assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_CURSOR"
    full = client.get(path)
    blocks = full.text.strip().split("\n\n")
    terminal = len(blocks)
    assert terminal > 2 and full.text.count("event: complete") == 1
    for i, block in enumerate(blocks, 1):
        data = json.loads(block.split("data: ", 1)[1])
        assert data["simulated"] is True and data["event_id"] == i
        assert data["mission_id"] == mission_id and data["total"] == terminal - 1
    for _ in range(2):
        final = client.get(path, params={"after": terminal-1})
        assert final.text.strip() == blocks[-1]
        consumed = client.get(path, params={"after": 1}, headers={"Last-Event-ID": str(terminal)})
        assert consumed.status_code == 204 and not consumed.content
    record_property("stream",json.dumps(dict(telemetry=terminal-1,complete_id=terminal,
                    complete_per_stream=1,acknowledged=consumed.status_code,simulated=True,
                    invalid_cursor=response.status_code)))
