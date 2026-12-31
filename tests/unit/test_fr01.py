import math
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.errors import ApiError
from app.data_sources.online import (
    FirmsAdapter,
    OpenMeteoAdapter,
    OverpassAdapter,
    fetch_with_retry,
)
from app.data_sources.snapshots import load_sector_snapshot, load_snapshot, validate_dem
from app.sector_ingest import (
    risk_grid,
    simplified_fwi,
    terrain_metrics,
    weather_freshness,
)

SNAPSHOT_ROOT = Path("data/seeds")


def test_teaching_snapshot_loads_offline() -> None:
    snapshot = load_snapshot(SNAPSHOT_ROOT, "liangshan_teaching_v1")
    assert snapshot.teaching_example is True
    assert snapshot.manifest["verified_source"] is False
    values, relief = validate_dem(snapshot.dem)
    assert len(values) == 10
    assert relief >= 20


def test_sector_snapshot_selection_and_cross_sector_guard() -> None:
    snapshot = load_sector_snapshot(SNAPSHOT_ROOT, "liangshan-teaching")
    assert snapshot.manifest["snapshot_id"] == "liangshan_teaching_v1"
    with pytest.raises(ApiError) as mismatch:
        load_sector_snapshot(SNAPSHOT_ROOT, "tianmushan", "liangshan_teaching_v1")
    assert mismatch.value.code == "SNAPSHOT_SECTOR_MISMATCH"
    with pytest.raises(ApiError) as missing:
        load_sector_snapshot(SNAPSHOT_ROOT, "tianmushan")
    assert missing.value.code == "SECTOR_NOT_AVAILABLE"


    flat = {"rows": 10, "cols": 10, "values": [[100.0] * 10 for _ in range(10)]}
    with pytest.raises(ApiError, match="地形起伏") as flat_error:
        validate_dem(flat)
    assert flat_error.value.code == "INVALID_DEM"
    nan_grid = {"rows": 10, "cols": 10, "values": [[100.0] * 10 for _ in range(10)]}
    nan_grid["values"][0][0] = math.nan
    with pytest.raises(ApiError) as nan_error:
        validate_dem(nan_grid)
    assert nan_error.value.code == "INVALID_DEM"


def test_terrain_aspect_and_slope_boundaries() -> None:
    dem = {"rows": 10, "cols": 10, "values": [[100 + r * 3 + c * 2 for c in range(10)] for r in range(10)]}
    result = terrain_metrics(dem, 30)
    assert 0 <= result["slope_deg"][5][5] <= 90
    assert 0 <= result["aspect_deg"][5][5] < 360


def test_fwi_and_risk_boundaries() -> None:
    low = {"temperature_c": -20, "relative_humidity_pct": 100, "wind_speed_mps": 0, "precipitation_mm": 100}
    high = {"temperature_c": 50, "relative_humidity_pct": 0, "wind_speed_mps": 50, "precipitation_mm": 0}
    assert simplified_fwi(low) == 1
    assert simplified_fwi(high) == 5
    terrain = terrain_metrics({"rows": 10, "cols": 10, "values": [[100 + r * 3 + c * 2 for c in range(10)] for r in range(10)]}, 30)
    grid = risk_grid(terrain, 5, [{"confidence": 1.0}])
    assert all(0 <= value <= 1 for row in grid for value in row)


def test_stale_weather_is_not_fresh() -> None:
    weather = {"observed_at": "2026-01-01T00:00:00Z"}
    assert weather_freshness(weather, datetime(2026, 1, 1, 1, tzinfo=UTC), 30) == "stale"


def test_retry_has_finite_attempts() -> None:
    calls = []

    def request(timeout: float):
        calls.append(timeout)
        raise TimeoutError("timeout")

    result = fetch_with_retry("weather", request, retries=2, timeout=0.01)
    assert result.status == "timeout"
    assert result.attempts == 3
    assert len(calls) == 3


def test_snapshot_settings_do_not_require_firms_token() -> None:
    settings = Settings()
    assert settings.firms_api_token_env == "FIRMS_API_TOKEN"


class AdapterResponse:
    status_code = 200

    def __init__(self, payload=None, text="") -> None:
        self.payload = payload
        self.text = text

    def json(self):
        return self.payload


class AdapterTransport:
    def __init__(self) -> None:
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return AdapterResponse({"elements": []}, "latitude,longitude\\n27,102\\n")


def test_online_adapters_use_expected_requests_and_finite_timeout(monkeypatch) -> None:
    transport = AdapterTransport()
    bbox = {"west": 102.0, "south": 27.0, "east": 102.2, "north": 27.2}
    monkeypatch.setenv("TEST_FIRMS_TOKEN", "test-token")

    weather = OpenMeteoAdapter(transport, "https://weather.test").fetch(bbox, retries=0, timeout=2)
    firms = FirmsAdapter(transport, "https://firms.test", "TEST_FIRMS_TOKEN").fetch(bbox, retries=0, timeout=2)
    osm = OverpassAdapter(transport, "https://overpass.test").fetch(bbox, retries=0, timeout=2)

    assert [weather.status, firms.status, osm.status] == ["fresh", "fresh", "fresh"]
    assert all(call[2]["timeout"] == 2 for call in transport.calls)
    assert transport.calls[0][2]["params"]["latitude"] == 27.1
    assert transport.calls[1][2]["headers"]["Authorization"] == "Bearer test-token"
    osm_call = next(call for call in transport.calls if call[0] == "POST")
    assert "27.0,102.0,27.2,102.2" in osm_call[2]["data"]


def test_firms_adapter_without_token_does_not_make_request(monkeypatch) -> None:
    monkeypatch.delenv("TEST_FIRMS_TOKEN", raising=False)
    transport = AdapterTransport()

    result = FirmsAdapter(transport, "https://firms.test", "TEST_FIRMS_TOKEN").fetch(
        {"west": 102.0, "south": 27.0, "east": 102.2, "north": 27.2}, retries=0, timeout=2
    )

    assert result.status == "unavailable"
    assert result.error == "missing_token"
    assert not transport.calls


def test_liangshan_square_encloses_all_projected_corners() -> None:
    from app.sector_ingest import _projected_square

    epsg, forward, reverse, cx, cy, bounds = _projected_square(102.1, 27.1)
    assert epsg == 32648
    assert reverse.transform(cx, cy) == pytest.approx((102.1, 27.1))
    for dx in (-2000, 2000):
        for dy in (-2000, 2000):
            lon, lat = reverse.transform(cx + dx, cy + dy)
            assert bounds["west"] <= lon <= bounds["east"]
            assert bounds["south"] <= lat <= bounds["north"]
            assert forward.transform(lon, lat) == pytest.approx((cx + dx, cy + dy))


def test_online_replacement_clears_inherited_verified_source(tmp_path) -> None:
    import shutil
    from copy import deepcopy
    from app.data_sources.snapshots import persist_online_snapshot

    shutil.copytree(SNAPSHOT_ROOT / "liangshan_teaching_v1", tmp_path / "liangshan_teaching_v1")
    base = deepcopy(load_snapshot(tmp_path, "liangshan_teaching_v1"))
    base.manifest["verified_source"] = True
    before = (tmp_path / "liangshan_teaching_v1" / "manifest.json").read_bytes()
    provenance = {"weather": base.manifest["files"]["weather"]}
    updated = persist_online_snapshot(tmp_path, base, {}, {"weather": base.weather}, provenance)
    assert updated.manifest["verified_source"] is False
    assert updated.manifest["snapshot_id"] != base.manifest["snapshot_id"]
    assert (tmp_path / "liangshan_teaching_v1" / "manifest.json").read_bytes() == before
