import math

import pytest
from fastapi.testclient import TestClient

from app.review import create_review_app


@pytest.mark.parametrize("origin", ["null", "https://classroom.example"])
def test_review_preflight_and_contract_only(origin):
    client = TestClient(create_review_app(), headers={"Origin": origin})
    for method, path in [("GET", "/openapi.json"), ("GET", "/api/v1/health"),
                         ("POST", "/api/v1/patrol/plan"), ("POST", "/api/v1/sectors/ingest")]:
        pre = client.options(path, headers={"Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "content-type", "Access-Control-Request-Private-Network": "true"})
        assert pre.status_code == 200
        assert pre.headers["access-control-allow-private-network"] == "true"
        if method == "GET":
            response = client.get(path)
            assert response.status_code == 200
        else:
            response = client.post(path, json={})
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"
            assert response.json()["request_id"] == response.headers["x-request-id"]
        assert response.headers["access-control-allow-origin"] in ("*", origin)
    assert client.post("/api/v1/sectors/ingest", json={"sector_id": "liangshan_4km"}).status_code == 403
    assert client.post("/api/v1/hitl/dispatch", json={}).status_code == 403
    assert client.get("/api/v1/settings").status_code == 403


def test_three_public_snapshots_and_return_distance():
    client = TestClient(create_review_app(), headers={"Origin": "http://127.0.0.1:8000"})
    catalog = {s["id"]: s for s in client.get("/api/v1/sectors").json()["sectors"]}
    for sector in ("liangshan_4km", "tianmushan_4km", "daxinganling_4km"):
        item = catalog[sector]
        assert item["available"] and item["verified_source"] and not item["teaching_example"]
        payload = dict(sector_id=sector, snapshot_id=item["snapshot_id"], mission_mode="wildfire",
                       agl_m=100, uav_count=2, enable_relay=True)
        plan = client.post("/api/v1/patrol/plan", json=payload).json()
        for route in plan["routes"]:
            points = route["waypoints"]
            assert points[0] == points[-1]
            assert sum(math.dist(a[:2], b[:2]) for a, b in zip(points, points[1:])) <= 32000.0001
        if sector == "liangshan_4km":
            assert plan["metrics"]["usable"]
            assert plan["metrics"]["high_risk_coverage"] >= .85
            path = "/api/v1/sim/stream/" + plan["mission_id"]
            n = len(plan["telemetry"])
            res = client.get(path, params={"after":n-3, "pace_ms":1}, headers={"Last-Event-ID":str(n-2)})
            assert "event: ping" in res.text
            assert res.text.count("event: telemetry") == 2
            assert res.text.count("event: complete") == 1
            assert [int(line[4:]) for line in res.text.splitlines() if line.startswith("id: ")] == [n-1,n,n+1]
            assert client.get(path, params={"after":n+1}).status_code == 204
            assert client.get(path, params={"pace_ms":-1}).status_code == 422


def test_altitude_study_never_issues_a_mission():
    c = TestClient(create_review_app())
    catalog = c.get("/api/v1/sectors").json()["sectors"]
    sector = "tianmushan_4km"
    version = next(s["snapshot_id"] for s in catalog if s["id"] == sector)
    scope = {"sector_id": sector, "snapshot_id": version}

    def missions():
        return c.get("/api/v1/console/overview", params=scope).json()["missions"]

    path = "/api/v1/patrol/altitude-study"
    before = missions()
    response = c.post(path, json={**scope, "uav_count": 2})
    assert response.status_code == 200
    result = response.json()
    assert result["preview_only"] and result["simulated"]
    assert "mission_id" not in response.text and "confirmation_token" not in response.text
    trials = result["trials"]
    assert [r["agl_m"] for r in trials] == [100, 130, 150, 180]
    assert not trials[0]["usable"] and trials[0]["los_occluded_links"] > 0
    assert trials[2]["usable"] and trials[2]["min_remaining_wh"] >= 120
    assert all(t["los_occluded_links"] == 0 for t in trials if t["usable"])
    assert c.post(path, json={**scope, "uav_count": 4}).status_code == 422
    assert c.post(path, json={**scope, "uav_count": 2, "sector_id": "liangshan_4km"}).status_code == 422
    assert before == missions()


def test_private_diagnostic_history_tracks_actual_external_requests_only():
    c = TestClient(create_review_app())
    remote = {"Origin":"https://example.invalid"}
    assert c.get("/review/status", headers=remote).status_code == 403
    assert c.get("/api/v1/health", headers=remote).status_code == 200
    assert c.post("/api/v1/patrol/plan", headers=remote, json={}).status_code == 422
    r = c.get("/review/status").json()
    assert [item["status"] for item in r["records"]] == [200,422]
    assert all(item["source"] == "外部页面" for item in r["records"])
    assert "example.invalid" not in str(r)


def test_same_path_public_catalog_and_validation(monkeypatch, tmp_path):
    from app.main import app
    from app.core.config import Settings, get_settings
    from app.db.connection import get_connection
    from app.db.migrations import initialize_database
    options = Settings(database_url="sqlite:///" + str(tmp_path / "review.db"), snapshot_root="data/seeds")
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: options)
    with get_connection(options) as db:
        initialize_database(db)
        c = TestClient(create_review_app(), headers={"Origin":"https://classroom.example"})
        paths = c.get("/openapi.json").json()["paths"]
        path = next(p for p, methods in paths.items() if "get" in methods and "post" in methods)
        assert path == "/api/v1/patrol/plan"
        for method in ("GET", "POST"):
            pre = c.options(path, headers={"Access-Control-Request-Method":method,
                "Access-Control-Request-Headers":"content-type", "Access-Control-Request-Private-Network":"true"})
            assert pre.status_code == 200 and pre.headers["access-control-allow-private-network"] == "true"
        catalog = c.get(path)
        assert catalog.status_code == 200 and catalog.headers["access-control-allow-origin"] == "*"
        assert {s["id"] for s in catalog.json()} == {"liangshan_4km","tianmushan_4km","daxinganling_4km"}
        assert all(s["verified_source"] and s["snapshot_id"] and s["captured_at"] for s in catalog.json())
        invalid = c.post(path, json={})
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "VALIDATION_ERROR"
        assert "sector_id" in {e["loc"][-1] for e in invalid.json()["error"]["details"]["errors"]}
        assert c.get("/api/v1/settings/routes").status_code == 403
        assert c.post(path,json={"sector_id":"liangshan_4km"}).status_code == 403
        assert db.execute("SELECT COUNT(*) FROM patrol_missions").fetchone()[0] == 0
        monkeypatch.setitem(app.dependency_overrides, get_settings,
                            lambda: options.model_copy(update={"snapshot_root":str(tmp_path)}))
        assert c.get(path).json() == []


def test_diagnostic_pair_requires_same_origin_but_does_not_store_its_name():
    client=TestClient(create_review_app())
    path="/api/v1/patrol/plan"
    origin={"Origin":"https://course.example"}
    assert client.get(path,headers=origin).status_code==200
    assert client.post(path,json={},headers={"Origin":"https://other.example"}).status_code==422
    assert client.post(path,json={},headers=origin).status_code==422
    result=client.get("/review/status").json()
    get,other,post=result["records"]
    assert get["rows"]==3 and post["empty_object"] and post["code"]=="VALIDATION_ERROR"
    assert get["request_body"] is None and post["request_body"] == {}
    assert get["group"]==post["group"]!=other["group"]
    assert get["seq"]<other["seq"]<post["seq"]
    assert "course.example" not in str(result) and "other.example" not in str(result)


def test_diagnostics_withhold_unapproved_body():
    client = TestClient(create_review_app())
    path = "/api/v1/patrol/plan"
    assert client.post(path, json={"private": "sensitive"}, headers={"Origin": "https://course.example"}).status_code == 403
    assert client.post(path, json={}).status_code == 422
    records = client.get("/review/status").json()["records"]
    assert len(records) == 2
    assert all("request_body" not in r and "empty_object" not in r for r in records)
    assert "sensitive" not in str(records)
