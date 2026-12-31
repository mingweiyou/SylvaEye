from copy import deepcopy
from pathlib import Path

import pytest

from app.core.errors import ApiError
from app.data_sources.snapshots import load_snapshot
from app.mountain_planner import (
    compare_planners,
    gsd_m_per_px,
    los_profile,
    plan_patrol,
)

SNAPSHOT = load_snapshot(Path("data/seeds"), "liangshan_teaching_v1")


def fresh_weather_snapshot():
    snapshot = deepcopy(SNAPSHOT)
    snapshot.weather.update({"freshness": "fresh", "source_mode": "online", "wind_speed_mps": 3, "wind_direction_deg": 270})
    return snapshot


def error_code(callable_obj, *args, **kwargs):
    with pytest.raises(ApiError) as caught:
        callable_obj(*args, **kwargs)
    return caught.value.code


def test_agl_boundaries_and_gsd():
    assert gsd_m_per_px(180) == pytest.approx(0.1661538)
    snapshot = fresh_weather_snapshot()
    assert plan_patrol(snapshot, 40, 1, "uniform_single", False, "terrain_following")["agl_m"] == 40
    assert plan_patrol(snapshot, 180, 1, "uniform_single", False, "terrain_following")["gsd_m_px"] <= 0.17
    assert error_code(plan_patrol, SNAPSHOT, 39.99, 1, "uniform_single", False, "terrain_following") == "TERRAIN_COLLISION_RISK"
    assert error_code(plan_patrol, SNAPSHOT, 180.01, 1, "uniform_single", False, "terrain_following") == "THERMAL_GSD_BLUR"


def test_weather_guard_and_fixed_altitude_rejection():
    weather_snapshot = fresh_weather_snapshot()
    weather_snapshot.weather["gust_mps"] = 12.0
    result = plan_patrol(weather_snapshot, 100, 1, "uniform_single", False, "terrain_following")
    assert "GUST_BOUNDARY_12_MPS" in result["warnings"]
    weather_snapshot.weather["gust_mps"] = 12.01
    assert error_code(plan_patrol, weather_snapshot, 100, 1, "uniform_single", False, "terrain_following") == "STOP_WEATHER"
    weather_snapshot.weather["gust_mps"] = 5
    weather_snapshot.weather["precipitation_mm"] = 10
    assert error_code(plan_patrol, weather_snapshot, 100, 1, "uniform_single", False, "terrain_following") == "STOP_WEATHER"
    weather_snapshot.weather["precipitation_mm"] = 0
    assert error_code(plan_patrol, weather_snapshot, 100, 1, "uniform_single", False, "fixed_altitude") == "TERRAIN_COLLISION_RISK"
    stale_snapshot = fresh_weather_snapshot()
    stale_snapshot.manifest["teaching_example"] = False
    stale_snapshot.weather["freshness"] = "stale"
    assert error_code(plan_patrol, stale_snapshot, 100, 1, "uniform_single", False, "terrain_following") == "WEATHER_UNAVAILABLE"
    assert error_code(plan_patrol, weather_snapshot, 100, 1, "uniform_single", False, "fixed_altitude") == "TERRAIN_COLLISION_RISK"


def test_missing_gust_cannot_be_replaced_by_average_wind():
    snapshot = fresh_weather_snapshot()
    snapshot.weather.pop("gust_mps")

    assert error_code(plan_patrol, snapshot, 100, 1, "uniform_single", False, "terrain_following") == "WEATHER_UNAVAILABLE"


def test_teaching_snapshot_plans_with_historical_weather_warning():
    result = plan_patrol(SNAPSHOT, 100, 1, "uniform_single", False, "terrain_following")

    assert result["metrics"]["weather_status"] == "historical"
    assert "TEACHING_HISTORICAL_WEATHER" in result["warnings"]
    assert result["weather"]["teaching_example"] is True


def test_non_teaching_snapshot_without_fresh_weather_is_still_rejected():
    snapshot = deepcopy(SNAPSHOT)
    snapshot.manifest["teaching_example"] = False
    snapshot.weather.pop("freshness", None)
    snapshot.weather.pop("source_mode", None)

    assert error_code(plan_patrol, snapshot, 100, 1, "uniform_single", False, "terrain_following") == "WEATHER_UNAVAILABLE"


def test_los_clearance_and_relay_shape():
    values = [[100.0] * 4 for _ in range(4)]
    assert los_profile(values, (0, 0, 120), (90, 90, 120), 30)["los"]
    assert not los_profile([[100, 100, 100, 100], [100, 180, 100, 100], [100, 100, 100, 100], [100, 100, 100, 100]], (0, 0, 120), (90, 90, 120), 30)["los"]
    snapshot = fresh_weather_snapshot()
    result = plan_patrol(snapshot, 100, 2, "risk_weighted_multi", True, "terrain_following")
    assert "relay_available" in result["relay"]
    assert result["z_reference"] == "DEM_PLUS_AGL"
    assert result["metrics"]["usable_energy_wh"] == 480
    assert result["metrics"]["min_remaining_wh"] >= 120
    assert result["metrics"]["climb_energy_wh"] >= 0
    assert result["communication"]["clearance_assumption_m"] == 15
    assert result["metrics"]["los_pass_rate"] >= 0
    if result["relay"]["relay_available"]:
        assert result["relay"]["base_to_relay"]["los"]
        assert result["relay"]["relay_to_uav"]["los"]


def test_los_profile_enforces_exact_15m_clearance_boundary():
    values = [[100.0] * 4 for _ in range(4)]
    at_boundary = los_profile(values, (0, 0, 115), (90, 90, 115), 30)
    below_boundary = los_profile(values, (0, 0, 114.9), (90, 90, 114.9), 30)

    assert at_boundary["los"] is True
    assert at_boundary["min_margin_m"] == pytest.approx(0)
    assert below_boundary["los"] is False
    assert below_boundary["min_margin_m"] == pytest.approx(-0.1)


def test_los_profile_samples_short_segments_from_dem():
    values = [[100.0, 100.0], [100.0, 200.0]]

    profile = los_profile(values, (0, 0, 120), (30, 30, 120), 30)

    assert profile["samples"] == 3
    assert profile["los"] is False
    assert profile["status"] == "COMM_OCCLUDED"
    assert profile["min_margin_m"] == pytest.approx(-20)


def test_energy_guard_accepts_exact_20_percent_reserve_and_rejects_over_limit(monkeypatch):
    from app import mountain_planner

    snapshot = fresh_weather_snapshot()
    calls = 0

    def exact_limit_energy(*args):
        nonlocal calls
        calls += 1
        return (480.0 if calls == 1 else 0.0, 480.0 if calls == 1 else 0.0, 0.0)

    monkeypatch.setattr(mountain_planner, "_segment_energy", exact_limit_energy)
    result = plan_patrol(snapshot, 100, 1, "uniform_single", False, "terrain_following")
    assert result["routes"][0]["energy_wh"] == 480.0
    assert result["routes"][0]["return_reserve_wh"] == 120.0

    calls = 0

    def over_limit_energy(*args):
        nonlocal calls
        calls += 1
        return (480.01 if calls == 1 else 0.0, 480.01 if calls == 1 else 0.0, 0.0)

    monkeypatch.setattr(mountain_planner, "_segment_energy", over_limit_energy)
    assert error_code(plan_patrol, snapshot, 100, 1, "uniform_single", False, "terrain_following") == "INSUFFICIENT_ENERGY"


def test_energy_guard_rejects_route_that_exceeds_80_percent_capacity(monkeypatch):
    from app import mountain_planner

    snapshot = fresh_weather_snapshot()
    monkeypatch.setattr(mountain_planner, "_segment_energy", lambda *args: (481.0, 481.0, 0.0))

    assert error_code(plan_patrol, snapshot, 100, 1, "uniform_single", False, "terrain_following") == "INSUFFICIENT_ENERGY"


def test_ab_uses_computed_coverage_and_energy():
    result = compare_planners(fresh_weather_snapshot(), 100, 2)
    assert 0 <= result["baseline"]["coverage_rate"] <= 1
    assert 0 <= result["proposed"]["coverage_rate"] <= 1
    assert result["baseline"]["total_energy_wh"] > 0
    assert result["proposed"]["total_energy_wh"] > 0
    assert result["explanation"]["proposed"]
    assert "los_pass_rate" in result["delta"]
