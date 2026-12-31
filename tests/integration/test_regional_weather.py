from datetime import UTC, datetime, timedelta
from pathlib import Path
from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.data_sources.online import HttpxTransport
from app.data_sources.snapshots import load_sector_snapshot
from app.main import app
from app.station import station_info

SECTOR = "liangshan_4km"
SNAPSHOT = "liangshan_4km_20261216"
PATH = f"/api/v1/sectors/{SECTOR}/weather"


@pytest.fixture
def region(tmp_path, monkeypatch):
    copytree(Path("data/seeds")/SNAPSHOT, tmp_path/SNAPSHOT)
    settings = Settings(snapshot_root=str(tmp_path), database_url=f"sqlite:///{tmp_path}/unused.db")
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    payload = {
        "current_units": {"temperature_2m":"°C", "relative_humidity_2m":"%", "wind_speed_10m":"km/h",
                          "wind_gusts_10m":"km/h", "precipitation":"mm", "wind_direction_10m":"°"},
        "current": {"time": datetime.now(UTC).isoformat(), "interval":900, "temperature_2m":-1,
                    "relative_humidity_2m":40, "wind_speed_10m":18, "wind_gusts_10m":None,
                    "wind_direction_10m":0, "precipitation":0},
    }
    calls = []

    def request(self, method, url, **kwargs):
        calls.append((method, url, kwargs["params"]))
        if not payload:
            raise TimeoutError
        return type("Reply", (), {"status_code":200, "json":lambda self:payload})()

    monkeypatch.setattr(HttpxTransport, "request", request)
    with TestClient(app) as client:
        yield client, payload, calls


def test_regional_weather_never_replaces_snapshot_or_station(region, tmp_path):
    client, _, calls = region
    def files():
        return {p:p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    before = files()
    station = station_info(load_sector_snapshot(tmp_path, SECTOR, SNAPSHOT))
    response = client.get(PATH, params={"snapshot_id":SNAPSHOT})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    weather = response.json()
    assert weather["wind_speed_mps"] == 5 and weather["gust_mps"] is None
    assert weather["precipitation_mm"] == 0 and weather["temperature_c"] == -1
    assert len(calls) == 1 and calls[0][0] == "GET"
    assert calls[0][2]["latitude"] == pytest.approx(27.833, abs=0.0001)
    assert calls[0][2]["longitude"] == pytest.approx(102.253, abs=0.0001)
    assert files() == before
    assert station_info(load_sector_snapshot(tmp_path, SECTOR, SNAPSHOT)) == station
    assert station["xyz"] == [2700, 2800, 2251]
    assert client.get(PATH.replace(SECTOR,"wrong"), params={"snapshot_id":SNAPSHOT}).status_code == 422
    assert len(calls) == 1


@pytest.mark.parametrize("case,status", [("offline",503), ("stale",503), ("future",503),
                                          ("units",502), ("missing",502), ("invalid",502)])
def test_weather_errors_never_return_snapshot_as_current(region, case, status):
    client, payload, _ = region
    if case == "offline":
        payload.clear()
    elif case in ("stale","future"):
        delta = timedelta(minutes=-30 if case == "stale" else 1)
        payload["current"]["time"] = (datetime.now(UTC)+delta).isoformat()
    elif case == "units":
        payload["current_units"]["wind_speed_10m"] = "mph"
    elif case == "missing":
        del payload["current"]["temperature_2m"]
    else:
        payload["current"]["relative_humidity_2m"] = 101
    res = client.get(PATH, params={"snapshot_id":SNAPSHOT})
    assert res.status_code == status
    assert "error" in res.json() and "temperature_c" not in res.json()
