"""Incident report and resource calculations against the bundled OSM snapshot."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.connection import get_connection
from app.db.migrations import initialize_database
from app.main import app

API = "/api/v1/"
SCOPE = dict(sector_id="liangshan_4km", snapshot_id="liangshan_4km_20261216")
EVENT = dict(**SCOPE, location=[102.253, 27.833], delta_t_c=80, smoke_conf=0.55)
ASSESS = API + "incidents/assess"


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = Settings(database_url="sqlite:///" + str(tmp_path / "fire.db"), snapshot_root="data/seeds")
    db = get_connection(cfg)
    initialize_database(db)
    db.close()
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: cfg)
    with TestClient(app) as http:
        yield http


def flight(client, case="none"):
    r = client.post(API + "patrol/plan", json=dict(**SCOPE, agl_m=100, uav_count=2,
                    mission_mode="wildfire", enable_relay=True, thermal_case=case))
    assert r.status_code == 200, r.text[:500]
    return r.json()["mission_id"]


def test_random_exercise_moves_only_between_new_missions(client):
    positions = []
    for case in ("smoke", "smoke", "rock", "recheck"):
        mid = flight(client, case)
        url = API + "sim/stream/" + mid
        replay = client.get(url).text
        assert client.get(url).text == replay
        frames = replay.strip().split("\n\n")
        i, = [i for i, frame in enumerate(frames) if "event: incident" in frame]
        alert = json.loads(frames[i].split("data: ")[1])
        previous = json.loads(frames[i-1].split("data: ")[1])
        assert previous["event_type"] == "simulated_waypoint"
        assert alert["thermal_case"] == case and alert["simulated"]
        assert all(alert[key] == previous[key] for key in ("uav_id", "sequence", "mission_id"))
        assert alert["location"] not in positions
        positions.append(alert["location"])
    assert "event: incident" not in client.get(API + "sim/stream/" + flight(client)).text


def test_preset_alert_is_reproducible_and_position_mode_is_validated(client):
    args = dict(**SCOPE, agl_m=100, uav_count=2, mission_mode="wildfire",
                enable_relay=True, thermal_case="smoke", exercise_position="preset")
    url = API + "patrol/plan"
    first, second = [client.post(url, json=args).json() for _ in range(2)]
    assert first["mission_id"] != second["mission_id"]
    alert = first["metrics"]["exercise"]
    assert alert == second["metrics"]["exercise"]
    assert alert["sequence"] == first["telemetry"][2]["sequence"]
    assert alert["uav_id"] == first["telemetry"][2]["uav_id"]
    assert client.post(url, json=dict(args, exercise_position="unknown")).status_code == 422


def test_exercise_without_patrol_waypoints_rejects_instead_of_using_base_or_return(client, monkeypatch):
    from app.api import routes
    from app.station import station_info

    original = routes.plan_with_evidence

    def only_station_and_return(snapshot, payload, connection):
        result = original(snapshot, payload, connection)
        base = station_info(snapshot)
        result["telemetry"] = [
            dict(result["telemetry"][0], xyz=base["xyz"]),
            dict(result["telemetry"][1], event_type="simulated_return"),
        ]
        return result

    monkeypatch.setattr(routes, "plan_with_evidence", only_station_and_return)
    res = client.post(API + "patrol/plan", json=dict(**SCOPE, agl_m=100, uav_count=2,
                      mission_mode="wildfire", enable_relay=True, thermal_case="smoke"))
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "NO_EXERCISE_WAYPOINT"


def test_simulated_signal_cannot_be_relabelled_or_edited(client):
    mid = flight(client, "smoke")
    frames = client.get(API + "sim/stream/" + mid).text.split("\n\n")
    alert = next(json.loads(f.split("data: ")[1]) for f in frames if "event: incident" in f)
    ref = {key: alert[key] for key in ("uav_id", "sequence")}
    body = dict(**SCOPE, mission_id=mid, telemetry_ref=ref,
                **{key: alert[key] for key in ("delta_t_c", "smoke_conf", "location")})
    event = client.post(ASSESS, json=body).json()
    t = event["triage"]
    assert t["telemetry"]["mission_id"] == mid and t["telemetry"]["simulated"]
    assert t["input_origin"] == "simulated_telemetry" and not t["sensor_fusion"]
    assert t["inputs"]["location"] == alert["location"]
    for change in (dict(smoke_conf=0.85), dict(delta_t_c=93), dict(location=EVENT["location"]),
                   dict(telemetry_ref=dict(ref, sequence=ref["sequence"] + 1))):
        assert client.post(ASSESS, json={**body, **change}).status_code == 409
    assert client.post(ASSESS, json=dict(body, mission_id=None)).status_code == 422


def test_equipment_bottleneck_and_reassessment(client):
    body = dict(EVENT, mission_id=flight(client))
    event = client.post(ASSESS, json=body).json()
    assert event["triage"]["verdict"] == "CONFIRMED_WILDFIRE"
    assert event["triage"]["environment"]["wind_speed_mps"] is not None
    areas = [event["spread"]["spread"][str(m)]["properties"]["area_ha"] for m in (15, 30, 60)]
    assert 0 < areas[0] < areas[1] < areas[2]
    r = event["routing"]
    assert r["response_plan"]["status"] == "UNREGISTERED"
    assert event["spread"]["parameters"]["downwind_deg"] == (event["triage"]["inputs"]["wind_dir_deg"]+180)%360
    old = dict(incident_id=event["incident_id"], action="approve", commander_name="教学复核",
               reason="检查资源快照", manual_confirmed=True, route_id=r["route_id"],
               confirmation_token=r["confirmation_token"])
    assert r["screen_minutes"] == 30 and r["eta_min"] <= 30
    assert r["reservoir_count"] > 0 and r["water_point"] is None
    assert "NO_WATER_POINT" in r["warnings"]
    assert 0 < r["station_gap_m"] <= 150
    assert r["route"]["geometry"]["coordinates"][0] == r["station"]["location"]
    for equipment, status, groups in [(0, "SHORTAGE", 0), (3, "SHORTAGE", 1), (4, "REVIEW_READY", 2)]:
        resources = dict(vehicles=2, personnel=10, equipment=equipment)
        assert client.patch(API+"settings", json={"resources": resources}).status_code == 200
        assert client.post(API+"hitl/dispatch", json=old).status_code == 403
        event = client.post(ASSESS, json=body).json()
        r = event["routing"]
        p = r["response_plan"]
        assert p["status"] == status and p["teams_proposed"] == groups
        assert p["shortfall"]["equipment"] == 4-equipment
        assert p["proposed"]["personnel"] == groups*4
        assert p["route_review_only"] == (groups < 2)
        approval = dict(old, incident_id=event["incident_id"], route_id=r["route_id"],
                        confirmation_token=r["confirmation_token"])
        assert client.post(API+"hitl/dispatch", json=approval).status_code == 200
        history = client.get(API+"audit/dispatch/"+event["incident_id"]).json()
        assert history["valid"]
        scope = json.loads(history["events"][-1]["payload_json"])["approval_scope"]
        assert scope == ("SIMULATED_ROUTE_ONLY" if groups < 2 else "SIMULATED_ROUTE_AND_PLAN")


def test_route_horizon_and_blocked_road(client, monkeypatch):
    from app.api import routes
    from app.station import station_info
    snap = routes.load_snapshot(Path("data/seeds"), SCOPE["snapshot_id"])
    station = station_info(snap)["location"]
    # Fixed teaching road with a long switchback from the new station, not
    # the former west-edge staging point. Exercise the >30 minute rescreen.
    road = [station, [102.24,27.826], [102.24,27.842], [102.258,27.842],
            [102.258,27.820], [102.261,27.820]]
    snap.osm["features"] = [
        {"geometry": {"type":"LineString","coordinates":road}, "properties":{"kind":"road"}},
        {"geometry": {"type":"Point","coordinates":road[-1]}, "properties":{"water":"reservoir"}},
    ]
    monkeypatch.setattr(routes, "load_snapshot", lambda *_: snap)
    r = client.post(ASSESS, json=dict(EVENT, location=[102.26823, 27.82091])).json()["routing"]
    assert r["screen_minutes"] == 60 and 30 < r["eta_min"] <= 60
    assert r["status"] == "BLOCKED_FLIGHT_SAFETY" and not r["confirmation_token"]
    assert r["response_plan"]["teams_proposed"] == 0
    assert r["water_point"]["gap_m"] <= 150
    r = client.post(ASSESS, json=dict(EVENT, location=station)).json()["routing"]
    assert not r["route"] and not r["confirmation_token"]
    assert r["response_plan"]["status"] == "NO_ROUTE"
    assert not r["fire_path"]


@pytest.mark.parametrize("temp, smoke, verdict", [(39, 0.19, "FALSE_ALARM_SOLAR_ROCK"),
    (40, 0.19, "RECHECK_NEEDED"), (39, 0.2, "RECHECK_NEEDED"), (100, 0.54, "RECHECK_NEEDED")])
def test_non_alarm_no_dispatch(client, temp, smoke, verdict):
    event = client.post(ASSESS, json=dict(EVENT, delta_t_c=temp, smoke_conf=smoke)).json()
    assert event["triage"]["verdict"] == verdict
    assert event["spread"]["hypothetical"]
    r = event["routing"]
    assert not r["route"] and not r["confirmation_token"]
    assert not r["response_plan"]["teams_proposed"]
    assert not r["fire_path"]


def visual_payload(r):
    return dict(**SCOPE, evidence_digest=r["routing"]["evidence_digest"], reviewer="复核员",
                reason="核查教学影像中的火光", decision="fire", media_type="local_image",
                frame_sha256="c"*64, manual_confirmed=True)


def test_visual_report_review_and_approval_are_separate(client):
    task = client.post(API+"patrol/plan", json=dict(**SCOPE, agl_m=100, uav_count=2,
                    mission_mode="wildfire", enable_relay=True)).json()
    initial = client.post(ASSESS, json=dict(EVENT, mission_id=task["mission_id"], smoke_conf=0.3)).json()
    station = initial["routing"]["station"]
    for route in task["routes"]:
        assert route["waypoints"][0][:2] == route["waypoints"][-1][:2] == station["xyz"][:2]
    url = API+"incidents/"+initial["incident_id"]+"/visual-review"
    review = visual_payload(initial)
    for change, code in [({"reviewer":"   "},422), ({"frame_sha256":""},422), ({"reason":" "},422),
                         ({"manual_confirmed":False},403), ({"snapshot_id":"other"},404),
                         ({"evidence_digest":"f"*64},409), ({"confirmation_token":"x"},422)]:
        assert client.post(url, json=dict(review, **change)).status_code == code
    wait = client.post(url, json=dict(review, decision="recheck")).json()
    assert wait["routing"]["route"] is None and not wait["routing"]["confirmation_token"]
    assert client.post(url, json=review).status_code == 409
    final = client.post(url, json=visual_payload(wait)).json()
    assert final["state"] == "ASSESSED" and final["incident_id"] == initial["incident_id"]
    assert final["triage"]["inputs"] == initial["triage"]["inputs"]
    assert final["triage"]["visual_review"]["initial_verdict"] == "RECHECK_NEEDED"
    r = final["routing"]
    assert r["route"]["geometry"]["coordinates"][0] == station["location"]
    assert r["confirmation_token"] and not final["spread"].get("hypothetical")
    assert client.post(url, json=visual_payload(final)).status_code == 409
    approval = dict(incident_id=final["incident_id"], action="approve", commander_name="教学复核",
                    reason="路线已复核", route_id=r["route_id"], confirmation_token=r["confirmation_token"])
    assert client.post(API+"hitl/dispatch", json=approval).status_code == 403
    assert client.post(API+"hitl/dispatch", json=dict(approval,manual_confirmed=True)).status_code == 200
    chain = client.get(API+"audit/dispatch/"+initial["incident_id"]).json()
    assert chain["valid"] and [a["action"] for a in chain["events"]].count("VISUAL_REVIEW")==2


@pytest.mark.parametrize("decision", ["fire", "false_alarm"])
def test_rock_review_cannot_bypass_flight_guard(client, decision):
    event = client.post(ASSESS, json=dict(EVENT, delta_t_c=19, smoke_conf=.04)).json()
    url = API+"incidents/"+event["incident_id"]+"/visual-review"
    reviewed = client.post(url, json=dict(visual_payload(event), decision=decision)).json()
    assert not reviewed["routing"]["confirmation_token"]
    assert reviewed["routing"]["response_plan"]["status"] == ("BLOCKED" if decision=="fire" else "NO_RESPONSE")
    assert client.post(url, json=visual_payload(reviewed)).status_code == 409


@pytest.mark.parametrize("offset,separation,allowed", [
    (150, 2000, True), (150.01, 2000, False), (150, 2000.01, False),
])
def test_station_road_limits(monkeypatch, offset, separation, allowed):
    # Use an identity transform for exact metre boundaries, no projection rounding.
    from app import geo_routing
    from shapely.geometry import box, mapping

    class Projected:
        @staticmethod
        def transform(x, y):
            return x, y

    monkeypatch.setattr(geo_routing, "_projectors", lambda _: (Projected(), Projected()))
    osm = {"features": [{"properties":{"highway":"track"},
                          "geometry":{"type":"LineString","coordinates":[[offset,0],[400,0]]}}]}
    poly = mapping(box(400+separation, -1, 410+separation, 1))
    r = geo_routing.assess_roads(osm, poly, (0,0), station={"location":[0,0]})
    if allowed:
        assert r["route"]["geometry"]["coordinates"][0] == [0,0]
        assert r["distance_m"] == 400 and r["eta_min"] == pytest.approx(400/180)
    else:
        assert r["status"] == "NO_SAFE_ROUTE" and not r["route"]
    blocked = geo_routing.assess_roads(osm, mapping(box(35,-1,45,1)), (0,0), station={"location":[0,0]})
    assert blocked["status"] == "NO_SAFE_ROUTE" and not blocked["route"]


def test_station_to_exact_fire_coordinate(client):
    from shapely.geometry import LineString, shape
    target = [102.27248, 27.82620]
    report = client.post(ASSESS, json=dict(EVENT, location=target, delta_t_c=185, smoke_conf=.91)).json()
    r = report["routing"]
    full = r["fire_path"]
    coords, props = full["geometry"]["coordinates"], full["properties"]
    road = r["route"]["geometry"]["coordinates"]
    assert coords[0] == r["station"]["location"] and coords[-1] == target
    assert coords[:props["road_end_index"]+1] == road
    assert len(coords) > len(road)+1
    perimeter = shape(report["spread"]["spread"][str(r["screen_minutes"])]["geometry"])
    assert not LineString(road).intersects(perimeter) and LineString(coords).intersects(perimeter)
    assert props["simulated"] and not props["approvable"]
    assert props["total_m"] == pytest.approx(r["distance_m"]+props["terrain_m"])
    assert r["eta_min"] == pytest.approx(r["distance_m"]/180)
    assert not r["confirmation_token"]
