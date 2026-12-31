from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.sector_ingest as sector_ingest
from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.data_sources.snapshots import load_sector_snapshot, load_snapshot
from app.main import app

client = TestClient(app)


class MockResponse:
    status_code = 200

    def __init__(self, payload: Any = None, text: str = "") -> None:
        self.payload = payload
        self.text = text

    def json(self) -> Any:
        return self.payload


class MockTransport:
    def request(self, method: str, url: str, **kwargs: Any) -> MockResponse:
        if "elevation" in url:
            latitudes = [float(value) for value in kwargs["params"]["latitude"].split(",")]
            return MockResponse({"elevation": [1000 + index * 2 + index % 7 for index, _ in enumerate(latitudes)]})
        if "open-meteo" in url:
            return MockResponse({"current": {
                "time": "2026-12-11T10:00",
                "temperature_2m": 24,
                "relative_humidity_2m": 40,
                "wind_speed_10m": 18,
                "wind_gusts_10m": 36,
                "wind_direction_10m": 225,
                "precipitation": 0.2,
            }, "daily": {"precipitation_sum": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]}, "utc_offset_seconds": 28800})
        if "firms" in url:
            return MockResponse(text="latitude,longitude,acq_datetime,confidence,frp,bright_ti4\n27.11,102.11,2026-12-11T10:00:00Z,high,4.5,320.1\n")
        return MockResponse({"elements": [
            {"type": "way", "id": 1, "tags": {"highway": "track"}, "geometry": [{"lon": 102.01, "lat": 27.01}, {"lon": 102.02, "lat": 27.02}]},
            {"type": "node", "id": 2, "lon": 102.03, "lat": 27.04, "tags": {"natural": "water"}},
        ]})


class FailingTransport:
    def request(self, method: str, url: str, **kwargs: Any) -> MockResponse:
        response = MockResponse()
        response.status_code = 503
        return response


class ElevationFailingTransport(MockTransport):
    def request(self, method: str, url: str, **kwargs: Any) -> MockResponse:
        if "elevation" in url:
            response = MockResponse()
            response.status_code = 503
            return response
        return super().request(method, url, **kwargs)


def test_snapshot_ingest_works_without_network() -> None:
    response = client.post(
        "/api/v1/sectors/ingest",
        json={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1", "mode": "snapshot_only"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["teaching_example"] is True
    assert body["source_freshness"]["weather"]["source_mode"] == "snapshot"
    assert body["fwi_level"] in range(1, 6)
    assert len(body["dem_values"]) == body["elevation"]["rows"]
    assert all(len(row) == body["elevation"]["cols"] for row in body["dem_values"])
    assert body["terrain_mode"] == "simulated"
    assert body["teaching_example"] is True
    assert body["simulation"]["uav"] is None
    assert body["simulation"]["notice"]
    assert body["roads"]["type"] == "FeatureCollection"
    assert body["water_points"]["features"]


def test_snapshot_firms_coordinates_raise_mapped_risk_cell() -> None:
    response = client.post(
        "/api/v1/sectors/ingest",
        json={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1", "mode": "snapshot_only"},
    )
    assert response.status_code == 200
    body = response.json()
    terrain = sector_ingest.terrain_metrics(body["elevation"], body["elevation"]["grid_spacing_m"])
    without_firms = sector_ingest.risk_grid(terrain, body["fwi_level"], [])
    assert abs(body["risk_grid"][5][5] - without_firms[5][5] - 0.2) < 1e-9
    assert all(
        abs(body["risk_grid"][row][col] - without_firms[row][col]) < 1e-9
        for row in range(10)
        for col in range(10)
        if (row, col) != (5, 5)
    )


def test_online_preferred_uses_successful_online_payloads(monkeypatch, tmp_path) -> None:
    snapshot_root = tmp_path / "snapshots"
    shutil.copytree(Path("data/seeds/liangshan_teaching_v1"), snapshot_root / "liangshan_teaching_v1")
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root=str(snapshot_root)))
    monkeypatch.setenv("FIRMS_API_TOKEN", "test-token")
    monkeypatch.setattr(sector_ingest, "HttpxTransport", MockTransport)
    response = client.post(
        "/api/v1/sectors/ingest",
        json={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1", "mode": "online_preferred"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["weather"]["temperature_c"] == 24
    assert body["weather"]["wind_speed_mps"] == 5
    assert body["weather"]["gust_mps"] == 10
    assert body["weather"]["observed_at"] == "2026-12-11T02:00:00Z"
    assert body["source_freshness"]["weather"]["source_mode"] == "online"
    assert body["source_freshness"]["firms"]["source_mode"] == "online"
    assert body["source_freshness"]["osm"]["source_mode"] == "online"
    assert body["roads"]["features"][0]["geometry"]["type"] == "LineString"
    assert body["water_points"]["features"][0]["geometry"]["type"] == "Point"
    assert body["fire_points"]["features"][0]["geometry"]["coordinates"] == [102.11, 27.11]
    assert body["fire_points"]["features"][0]["properties"]["bright_ti4"] == 320.1
    assert body["fire_points"]["features"][0]["properties"]["frp"] == 4.5
    assert body["elevation"]["product"] == "Copernicus GLO-90"
    assert body["elevation"]["rows"] == 46
    assert 80 <= body["elevation"]["grid_spacing_m"] <= 100
    online_terrain = sector_ingest.terrain_metrics(body["elevation"], body["elevation"]["grid_spacing_m"])
    without_firms = sector_ingest.risk_grid(online_terrain, body["fwi_level"], [])
    bounds = body["dem_bounds"]
    row = int((bounds["north"] - 27.11) / (bounds["north"] - bounds["south"]) * 45 + 0.500000001)
    col = int((102.11 - bounds["west"]) / (bounds["east"] - bounds["west"]) * 45 + 0.500000001)
    assert body["risk_grid"][row][col] > without_firms[row][col]
    assert body["source_freshness"]["dem"]["source_mode"] == "online"
    assert body["weather"]["wind_direction_deg"] == 225
    assert body["weather"]["consecutive_dry_days"] == 10
    assert body["forest_areas"]["type"] == "FeatureCollection"
    assert body["lookout_towers"]["type"] == "FeatureCollection"
    assert body["snapshot_id"].startswith("online_")
    assert body["sector"]["id"] == "liangshan-teaching"
    assert body["source_metadata"]["snapshot_id"] == body["snapshot_id"]
    version = load_snapshot(snapshot_root, body["snapshot_id"])
    assert load_snapshot(snapshot_root, body["snapshot_id"]).manifest["sector_id"] == body["sector"]["id"]
    assert version.weather["temperature_c"] == 24
    assert version.osm["features"]
    original = load_snapshot(snapshot_root, "liangshan_teaching_v1")
    assert original.weather["temperature_c"] == 18
    assert version.manifest["files"]["dem"]["sha256"] == hashlib.sha256((snapshot_root / body["snapshot_id"] / "dem.json").read_bytes()).hexdigest()
    second = client.post(
        "/api/v1/sectors/ingest",
        json={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1", "mode": "online_preferred"},
    )
    assert second.status_code == 200
    second_id = second.json()["snapshot_id"]
    assert second_id.startswith("online_")
    first_again = load_snapshot(snapshot_root, body["snapshot_id"])
    assert first_again.weather["temperature_c"] == 24
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings())


def test_online_single_source_failure_keeps_snapshot_source(monkeypatch, tmp_path) -> None:
    snapshot_root = tmp_path / "snapshots"
    shutil.copytree(Path("data/seeds/liangshan_teaching_v1"), snapshot_root / "liangshan_teaching_v1")
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root=str(snapshot_root)))
    monkeypatch.setenv("FIRMS_API_TOKEN", "test-token")
    monkeypatch.setattr(sector_ingest, "HttpxTransport", ElevationFailingTransport)
    response = client.post(
        "/api/v1/sectors/ingest",
        json={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1", "mode": "online_preferred"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["snapshot_id"].startswith("online_")
    assert body["source_freshness"]["dem"]["status"] == "degraded"
    assert body["source_freshness"]["dem"]["source_mode"] == "snapshot"
    version = load_snapshot(snapshot_root, body["snapshot_id"])
    assert version.dem == load_snapshot(snapshot_root, "liangshan_teaching_v1").dem
    assert version.manifest["files"]["dem"]["sha256"].lower() == load_snapshot(snapshot_root, "liangshan_teaching_v1").manifest["files"]["dem"]["sha256"].lower()
    assert version.weather["temperature_c"] == 24
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings())


def test_online_preferred_failure_is_explicitly_degraded(monkeypatch, tmp_path) -> None:
    snapshot_root = tmp_path / "snapshots"
    shutil.copytree(Path("data/seeds/liangshan_teaching_v1"), snapshot_root / "liangshan_teaching_v1")
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root=str(snapshot_root)))
    monkeypatch.setenv("FIRMS_API_TOKEN", "test-token")
    monkeypatch.setattr(sector_ingest, "HttpxTransport", FailingTransport)
    response = client.post(
        "/api/v1/sectors/ingest",
        json={"sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1", "mode": "online_preferred"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["degraded"] is True
    assert body["degradation_reasons"]
    assert body["source_freshness"]["weather"]["source_mode"] == "snapshot"
    assert body["source_freshness"]["weather"]["fallback_reason"]
    assert body["snapshot_id"] == "liangshan_teaching_v1"
    assert not list(snapshot_root.glob("online_*/manifest.json"))
    assert load_snapshot(snapshot_root, "liangshan_teaching_v1").weather["temperature_c"] == 18
    with pytest.raises(ApiError):
        load_sector_snapshot(snapshot_root, "liangshan-teaching", "online_missing")
    assert body["terrain_mode"] == "simulated"
    assert body["simulation"]["uav"] is None
    assert body["simulation"]["mode"] == "teaching_simulation"
    assert body["terrain"]["grid_spacing_m"] > 0


@pytest.mark.parametrize("source", ["dem", "weather", "firms", "osm"])
@pytest.mark.parametrize("fault", ["timeout", "http503", "malformed"])
def test_one_source_fault_keeps_other_three_online(monkeypatch, tmp_path, source, fault, record_property):
    class Inject(MockTransport):
        def request(self, method, url, **kwargs):
            current = next((tag for match, tag in [("elevation","dem"), ("open-meteo","weather"),
                                                     ("firms","firms")] if match in url), "osm")
            if current != source:
                return super().request(method, url, **kwargs)
            if fault == "timeout":
                raise TimeoutError("mock-timeout secret-do-not-publish")
            invalid = MockResponse({"invalid": True}, text="invalid")
            if fault == "http503":
                invalid.status_code = 503
            return invalid

    record = _inject(monkeypatch, tmp_path, Inject)
    assert "secret-do-not-publish" not in str(record)
    for k, v in record["source_freshness"].items():
        assert v["source_name"] and v["license_attribution"] and v["source_time"]
        if k == source:
            assert v["source_mode"] == "snapshot" and v["status"] == "degraded"
            assert v["fallback_reason"] and v["snapshot_time"]
            if fault in {"http503", "timeout"}:
                assert v["fallback_reason"] == ("HTTP_503" if fault == "http503" else "timeout")
        else:
            assert v["source_mode"] == "online" and not v["fallback_reason"]


    reloaded = client.post("/api/v1/sectors/ingest", json={
        "sector_id":"liangshan-teaching","snapshot_id":record["snapshot_id"],"mode":"snapshot_only"})
    assert reloaded.status_code == 200
    saved = reloaded.json()["source_freshness"][source]
    assert saved == record["source_freshness"][source]
    assert saved["origin_snapshot_id"] == "liangshan_teaching_v1"
    assert reloaded.json()["degraded"]
    record_property("fallback", json.dumps(dict(source=source, fault=fault, replayed=saved,
                    modes={k:v["source_mode"] for k,v in record["source_freshness"].items()})))


def test_total_outage_keeps_public_snapshot_plan_and_replay(monkeypatch, tmp_path, record_property):
    snap = "liangshan_4km_20261216"
    shutil.copytree(Path("data/seeds") / snap, tmp_path / snap)
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root=str(tmp_path)))
    monkeypatch.setattr(sector_ingest, "HttpxTransport", FailingTransport)
    monkeypatch.setenv("FIRMS_API_TOKEN", "test-token")
    scope = {"sector_id":"liangshan_4km","snapshot_id":snap}
    result = client.post("/api/v1/sectors/ingest", json=dict(scope,mode="online_preferred"))
    assert result.status_code == 200
    data = result.json()
    assert data["degraded"] and data["snapshot_id"] == snap and data["sector"]["id"] == scope["sector_id"]
    assert set(data["source_freshness"]) == {"dem","weather","osm","firms"}
    for state in data["source_freshness"].values():
        assert state["status"] == "degraded" and state["source_mode"] == "snapshot"
        assert state["origin_snapshot_id"] == snap and state["snapshot_time"] and state["fallback_reason"] == "HTTP_503"
    task = client.post("/api/v1/patrol/plan",json=dict(scope,mission_mode="wildfire",agl_m=100,
                       uav_count=2,enable_relay=True))
    assert task.status_code == 200 and task.json()["metrics"]["usable"]
    stream = client.get("/api/v1/sim/stream/"+task.json()["mission_id"])
    assert stream.status_code == 200 and stream.text.count("event: complete") == 1
    record_property("outage",json.dumps(dict(snapshot=snap, sources=data["source_freshness"],
                    plan=task.status_code, telemetry=stream.text.count("event: telemetry"), complete=1)))


def _inject(monkeypatch, tmp_path, transport, token=True):
    snap = "liangshan_teaching_v1"
    shutil.copytree(Path("data/seeds") / snap, tmp_path / snap)
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root=str(tmp_path)))
    if token:
        monkeypatch.setenv("FIRMS_API_TOKEN", "test-token")
    else:
        monkeypatch.delenv("FIRMS_API_TOKEN", raising=False)
    monkeypatch.setattr(sector_ingest, "HttpxTransport", transport)
    response = client.post("/api/v1/sectors/ingest", json={
        "sector_id": "liangshan-teaching", "snapshot_id": snap, "mode": "online_preferred"})
    assert response.status_code == 200, response.text[:300]
    return response.json()


def test_no_firms_key_only_firms_returns_snapshot(monkeypatch, tmp_path):
    states = _inject(monkeypatch, tmp_path, MockTransport, False)["source_freshness"]
    assert [k for k, v in states.items() if v["source_mode"] != "online"] == ["firms"]
    assert states["firms"]["fallback_reason"]


def test_no_dem_foundation_refuses_ingest(monkeypatch, tmp_path):
    snap = "liangshan_teaching_v1"
    shutil.copytree(Path("data/seeds") / snap, tmp_path / snap, ignore=shutil.ignore_patterns("dem.json"))
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root=str(tmp_path)))
    r = client.post("/api/v1/sectors/ingest", json={"sector_id":"liangshan-teaching", "snapshot_id":snap})
    assert r.status_code == 422 and r.json()["error"]["code"] == "DEM_UNAVAILABLE"


@pytest.mark.parametrize("source", ["weather","dem","firms","osm"])
def test_missing_marker_overrides_placeholder_file(monkeypatch,tmp_path,source,record_property):
    snap = "liangshan_4km_20261216"
    folder = tmp_path / snap
    shutil.copytree(Path("data/seeds") / snap,folder)
    manifest_path = folder/"manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    manifest["files"][source]["status"] = "missing"
    manifest_path.write_text(json.dumps(manifest),encoding="utf8")
    settings = Settings(snapshot_root=str(tmp_path), database_url="sqlite:///"+str(tmp_path/"offline.db"))
    from app.db.connection import get_connection
    from app.db.migrations import initialize_database
    with get_connection(settings) as db:
        initialize_database(db)
    monkeypatch.setitem(app.dependency_overrides, get_settings,lambda:settings)
    scope = dict(sector_id="liangshan_4km", snapshot_id=snap)
    ingest = client.post("/api/v1/sectors/ingest",json=scope)
    plan = client.post("/api/v1/patrol/plan",json=dict(scope,mission_mode="wildfire",
                       agl_m=100,uav_count=2,enable_relay=True,planner="risk_weighted_multi"))
    if source in ("weather","dem"):
        assert ingest.status_code == plan.status_code == 422
        assert plan.json()["error"]["code"] == source.upper()+"_UNAVAILABLE"
        assert client.get("/api/v1/patrol/plan").json() == []
    else:
        assert ingest.status_code == 200 and ingest.json()["degraded"]
        state = ingest.json()["source_freshness"][source]
        assert state["source_mode"] == "none" and state["status"] == "unavailable" and state["source_time"] is None
        if source == "firms":
            blocked = client.put("/api/v1/settings/risk-layer", json=dict(scope, revision=0, operator="值班员",
                reason="覆盖测试", cells=[dict(row=1,col=1,level="high")]))
            assert blocked.status_code == 422 and blocked.json()["error"]["code"] == "RISK_UNAVAILABLE"
            assert not ingest.json()["fire_points"]["features"]
            assert plan.status_code == 422 and plan.json()["error"]["code"]=="RISK_UNAVAILABLE"
        else:
            assert plan.status_code == 200 and not ingest.json()["roads"]["features"]
            assert not ingest.json()["water_points"]["features"]
            fire = client.post("/api/v1/incidents/assess",json=dict(scope,mission_id=plan.json()["mission_id"],
                               location=[102.24,27.82],delta_t_c=185,smoke_conf=0.91))
            assert fire.status_code == 200
            assert fire.json()["routing"]["status"] != "SAFE_ROUTE_FOUND"
    record_property("missing",json.dumps(dict(source=source,ingest=ingest.status_code,plan=plan.status_code,
                    reason=plan.json().get("error",{}).get("code"),routing=fire.json()["routing"]["status"] if source=="osm" else None)))
