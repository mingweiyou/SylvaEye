import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app


@pytest.mark.parametrize("sector", ["tianmushan", "daxinganling", "liangshan_4km", "other"])
@pytest.mark.parametrize("path", ["sectors/ingest", "patrol/plan", "patrol/ab-compare"])
def test_uninitialized_sector_does_not_compute_or_persist(sector, path, tmp_path, monkeypatch):
    database = tmp_path / "empty.db"
    settings = Settings(snapshot_root=str(tmp_path), database_url="sqlite:///" + str(database))
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    payload = {"sector_id": sector}
    if path.startswith("patrol"):
        payload.update(snapshot_id="not_ready", agl_m=100, uav_count=2)
    if path.endswith("plan"):
        payload.update(mission_mode="wildfire")
    response = TestClient(app).post("/api/v1/" + path, json=payload)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "SECTOR_NOT_READY"
    assert response.json()["error"]["details"]["sector_id"] == sector


def test_missing_version_does_not_substitute_or_mask_bad_input():
    c = TestClient(app)
    for path in ("sectors/ingest", "patrol/plan"):
        url = "/api/v1/" + path
        assert c.post(url, json={}).status_code == 422
        payload = {"sector_id": "liangshan_4km", "snapshot_id": "absent"}
        if path.endswith("plan"):
            payload.update(agl_m=100, uav_count=2, mission_mode="wildfire")
        assert c.post(url, json=payload).status_code == 400
        payload["snapshot_id"] = "liangshan_teaching_v1"
        mismatch = c.post(url, json=payload)
        assert mismatch.status_code == 422
        assert mismatch.json()["error"]["code"] == "SNAPSHOT_SECTOR_MISMATCH"
