import io

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image
import tifffile

from app.core.config import Settings, get_settings
from app.db.connection import get_connection
from app.db.migrations import initialize_database
from app.main import app


def setup_settings_db(monkeypatch, tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'settings.db'}")
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    with get_connection(settings) as connection:
        initialize_database(connection)
    return settings


def test_settings_patch_persists_without_claiming_device_connectivity(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    client = TestClient(app)
    response = client.patch("/api/v1/settings", json={
        "mode": "real",
        "drone": {"address": "127.0.0.1", "port": 14550, "protocol": "mavlink"},
        "cameras": [{"id": "cam-1", "name": "北门", "url": "rtsp://camera.local/live"}],
        "resources": {"vehicles": 3, "personnel": 12, "equipment": 8},
    })
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "real"
    assert body["drone"]["connection_status"] == "not_connected"
    assert body["drone"]["verified"] is False
    assert body["cameras"][0]["connection_status"] == "offline"
    assert body["cameras"][0]["verified"] is False
    assert client.get("/api/v1/settings").json()["resources"] == {"vehicles": 3, "personnel": 12, "equipment": 8}


def test_weather_location_can_be_changed_and_persisted(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    client = TestClient(app)

    response = client.patch("/api/v1/settings", json={"weather_location": "kunming"})

    assert response.status_code == 200
    assert response.json()["weather_location"] == "kunming"
    assert client.get("/api/v1/settings").json()["weather_location"] == "kunming"
    assert client.get("/api/v1/settings/weather?location=kunming").status_code == 200


def test_settings_patch_merges_nested_fields_without_resetting_unset_values(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    client = TestClient(app)
    initial = client.patch("/api/v1/settings", json={
        "drone": {"address": "127.0.0.1", "port": 5760, "baud_rate": 115200, "protocol": "mavlink"},
        "resources": {"vehicles": 1, "personnel": 12, "equipment": 8},
    })
    assert initial.status_code == 200

    response = client.patch("/api/v1/settings", json={
        "drone": {"port": 14550},
        "resources": {"vehicles": 3},
    })

    assert response.status_code == 200
    body = response.json()
    assert body["drone"] == {
        "address": "127.0.0.1",
        "port": 14550,
        "baud_rate": 115200,
        "protocol": "mavlink",
        "connection_status": "not_connected",
        "verified": False,
    }
    assert body["resources"] == {"vehicles": 3, "personnel": 12, "equipment": 8}


def test_settings_patch_rejects_nested_null_values(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    client = TestClient(app)

    response = client.patch("/api/v1/settings", json={"drone": {"port": None}})

    assert response.status_code == 422


def test_route_presets_crud_and_waypoint_validation(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    client = TestClient(app)
    created = client.post("/api/v1/settings/routes", json={
        "name": "山脊巡查",
        "waypoints": [{"longitude": 102.1, "latitude": 25.2}, {"longitude": 102.2, "latitude": 25.3}],
    })
    assert created.status_code == 201
    route_id = created.json()["id"]
    assert len(client.get("/api/v1/settings/routes").json()["routes"][0]["waypoints"]) == 2
    assert client.delete(f"/api/v1/settings/routes/{route_id}").status_code == 204
    assert client.get("/api/v1/settings/routes").json()["routes"] == []
    assert client.post("/api/v1/settings/routes", json={"name": "bad", "waypoints": [{"longitude": 181, "latitude": 0}]}).status_code == 422


def test_weather_locations_and_unavailable_state(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    from app.api import routes

    class UnavailableAdapter:
        def __init__(self, *args):
            pass

        def fetch(self, *args):
            class Result:
                payload = None
            return Result()

    monkeypatch.setattr(routes, "OpenMeteoAdapter", UnavailableAdapter)

    class UnavailableTransport:
        def request(self, *args, **kwargs):
            raise RuntimeError("offline")

    monkeypatch.setattr(routes, "HttpxTransport", UnavailableTransport)
    client = TestClient(app)
    locations = client.get("/api/v1/settings/weather/locations").json()["locations"]
    assert any(city["code"] == "beijing" and city["name"] == "北京" for city in locations)
    weather = client.get("/api/v1/settings/weather?location=beijing").json()
    assert weather["status"] == "unavailable"
    assert weather["weather"] is None


def test_weather_uses_met_norway_when_open_meteo_is_unavailable(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    from app.api import routes

    class UnavailableAdapter:
        def __init__(self, *args):
            pass

        def fetch(self, *args):
            class Result:
                payload = None
            return Result()

    class BackupResponse:
        status_code = 200

        def json(self):
            return {"properties": {"timeseries": [{
                "time": "2026-12-12T12:00:00Z",
                "data": {"instant": {"details": {
                    "air_temperature": 12.1,
                    "relative_humidity": 66,
                    "wind_speed": 4.4,
                    "wind_from_direction": 229,
                }}}
            }]}}

    class BackupTransport:
        def request(self, method, url, **kwargs):
            assert "api.met.no" in url
            return BackupResponse()

    monkeypatch.setattr(routes, "OpenMeteoAdapter", UnavailableAdapter)
    monkeypatch.setattr(routes, "HttpxTransport", BackupTransport)
    response = TestClient(app).get("/api/v1/settings/weather?location=kunming")

    assert response.status_code == 200
    assert response.json()["status"] == "available"
    assert response.json()["source"] == "MET Norway（备用）"
    assert response.json()["weather"]["current"]["temperature_2m"] == 12.1


def make_geotiff(with_georeference=True):
    buffer = io.BytesIO()
    extratags = []
    if with_georeference:
        extratags = [
            (33550, "d", 3, (0.01, 0.01, 0.0), False),
            (33922, "d", 6, (0.0, 0.0, 0.0, 120.0, 30.0, 0.0), False),
            (34735, "H", 8, (1, 1, 0, 1, 2048, 0, 1, 4326), False),
        ]
    tifffile.imwrite(buffer, np.arange(12, dtype=np.uint8).reshape(3, 4), photometric="minisblack", extratags=extratags)
    return buffer.getvalue()


def test_imagery_upload_decodes_geotiff_and_serves_preview(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    client = TestClient(app)
    valid_geotiff = make_geotiff()

    invalid_signature = client.post("/api/v1/settings/imagery", files={"file": ("elevation.tif", b"not a tiff", "image/tiff")})
    assert invalid_signature.status_code == 422
    missing_georeference = client.post("/api/v1/settings/imagery", files={"file": ("ungreferenced.tif", make_geotiff(False), "image/tiff")})
    assert missing_georeference.status_code == 422

    uploaded = client.post("/api/v1/settings/imagery", files={"file": ("elevation.tif", valid_geotiff, "image/tiff")})
    assert uploaded.status_code == 201
    metadata = uploaded.json()
    assert metadata["filename"] == "elevation.tif"
    assert metadata["size_bytes"] == len(valid_geotiff)
    assert metadata["bounds"] == {"west": 120.0, "south": 29.97, "east": 120.04, "north": 30.0}
    assert metadata["preview_url"] == f"/api/v1/settings/imagery/{metadata['id']}/preview"

    preview = client.get(metadata["preview_url"])
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/png"
    image = Image.open(io.BytesIO(preview.content))
    assert image.format == "PNG"
    assert image.size == (4, 3)

    listed = client.get("/api/v1/settings/imagery").json()["imagery"]
    assert listed == [metadata]
    assert (tmp_path / "imports" / "imagery" / f"{metadata['id']}.tif").read_bytes() == valid_geotiff


def test_imagery_preview_returns_not_found_for_unknown_id(monkeypatch, tmp_path):
    setup_settings_db(monkeypatch, tmp_path)
    response = TestClient(app).get("/api/v1/settings/imagery/missing/preview")
    assert response.status_code == 404


def teardown_function():
    app.dependency_overrides.pop(get_settings, None)
