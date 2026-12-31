import json
from pathlib import Path

import pytest

from app.core.errors import ApiError
from app.data_sources.snapshots import load_snapshot
from app.fire_assessment import simplified_rothermel_v1, triage_dual_band
from app.geo_routing import assess_roads

SNAPSHOT = load_snapshot(Path("data/seeds"), "liangshan_teaching_v1")
LOCATION = (102.10, 27.10)


def test_triage_four_ordered_branches():
    args = dict(location=LOCATION, wind_ms=6, wind_dir_deg=225, slope_deg=20)
    assert triage_dual_band(185, 0.91, registered_burn_id="burn-1", **args)["verdict"] == "REGISTERED_BURN_MATCH"
    assert triage_dual_band(39.9, 0.19, **args)["verdict"] == "FALSE_ALARM_SOLAR_ROCK"
    assert triage_dual_band(80, 0.55, **args)["verdict"] == "CONFIRMED_WILDFIRE"
    assert triage_dual_band(60, 0.55, **args)["verdict"] == "RECHECK_NEEDED"


def test_triage_rejects_invalid_inputs():
    with pytest.raises(ApiError) as error:
        triage_dual_band(10, 0.2, LOCATION, 61, 0, 0)
    assert error.value.status_code == 422


def test_spread_is_teaching_geojson_with_three_windows():
    result = simplified_rothermel_v1(LOCATION, 6.2, 225, 20, SNAPSHOT.manifest["bbox"])
    assert result["model_version"] == "simplified_rothermel_v1"
    assert result["teaching_approximation"] is True
    assert set(result["spread"]) == {"15", "30", "60"}
    for feature in result["spread"].values():
        assert feature["geometry"]["type"] == "Polygon"
        assert len(feature["geometry"]["coordinates"][0]) > 3
        json.dumps(feature)


def test_road_status_has_explicit_no_water_or_route():
    spread = simplified_rothermel_v1(LOCATION, 6.2, 225, 20, SNAPSHOT.manifest["bbox"])
    result = assess_roads(SNAPSHOT.osm, spread["spread"]["30"], LOCATION, 6.2)
    assert result["status"] in {"SAFE_ROUTE_FOUND", "NO_SAFE_ROUTE"}
    if result["water_point"] is None:
        assert "NO_WATER_POINT" in result["warnings"] or result["status"] == "NO_SAFE_ROUTE"


def test_routes_on_osm_track_path_and_finds_nearby_waterway():
    osm = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"kind": "track"}, "geometry": {"type": "MultiLineString", "coordinates": [
            [[102.0, 27.0], [102.01, 27.0]],
            [[102.01, 27.0], [102.01, 27.01], [102.02, 27.01]],
        ]}},
        {"type": "Feature", "properties": {"waterway": "stream"}, "geometry": {"type": "LineString", "coordinates": [[102.018, 27.01], [102.019, 27.01]]}},
    ]}
    fire = {"type": "Polygon", "coordinates": [[[101.99, 27.0], [101.991, 27.0], [101.991, 27.001], [101.99, 27.001], [101.99, 27.0]]]}

    result = assess_roads(osm, fire, (102.0, 27.0))

    assert result["status"] == "SAFE_ROUTE_FOUND"
    assert result["distance_m"] > 0
    assert any(coordinate == pytest.approx([102.01, 27.01]) for coordinate in result["route"]["geometry"]["coordinates"])
    assert result["water_point"]["properties"]["waterway"] == "stream"
    assert result["warnings"] == []


def test_missing_road_or_water_data_is_reported_without_invention():
    fire = {"type": "Polygon", "coordinates": [[[102.03, 27.0], [102.031, 27.0], [102.031, 27.001], [102.03, 27.001], [102.03, 27.0]]]}
    result = assess_roads({"type": "FeatureCollection", "features": []}, fire, LOCATION)

    assert result["status"] == "NO_SAFE_ROUTE"
    assert result["route"] is None
    assert result["distance_m"] is None
    assert result["water_point"] is None
    assert {"NO_SAFE_ROAD", "NO_WATER_POINT"}.issubset(result["warnings"])


def test_missing_water_data_keeps_route_and_reports_unavailability():
    osm = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"highway": "track"}, "geometry": {"type": "LineString", "coordinates": [[102.0, 27.0], [102.01, 27.0]]}},
    ]}
    fire = {"type": "Polygon", "coordinates": [[[101.99, 27.0], [101.991, 27.0], [101.991, 27.001], [101.99, 27.001], [101.99, 27.0]]]}

    result = assess_roads(osm, fire, (102.0, 27.0))

    assert result["status"] == "SAFE_ROUTE_FOUND"
    assert result["water_point"] is None
    assert "NO_WATER_POINT" in result["warnings"]
