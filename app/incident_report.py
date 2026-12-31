"""Deterministic classroom incident evidence and resource exercise. No dispatch."""
import json
import math

from app.core.errors import ApiError
from app.mission_workflow import CASES
from app.station import waypoint_location
from app.models.contracts import ResponsePlan

# Arbitrary classroom capacity units, not operational firefighting standards.
UNIT = {"vehicles": 1, "personnel": 4, "equipment": 2}
HECTARES_PER_UNIT = 20
RULE = ("教学假设：30 分钟包络每 20 ha 计 1 个模拟组，不足 20 ha 向上取整。"
        "每组按 1 辆车、4 人、2 件装备试算。未核验装备类型、车况或人员资质，不用于现场调度。")


def verify_alert(db, payload, snapshot):
    ref = payload.telemetry_ref
    if ref is None:
        return
    if not payload.mission_id or payload.agent_call_id or payload.registered_burn_id:
        raise ApiError("INVALID_ALERT", "随航遥测须单独关联同快照巡检任务", {}, 422)
    row = db.execute(
        "SELECT m.metrics_json, t.xyz_json, t.agl_m, t.ts FROM patrol_missions m "
        "JOIN telemetry_events t ON m.id=t.mission_id WHERE m.id=? AND m.sector_id=? "
        "AND m.snapshot_id=? AND m.mission_mode='wildfire' AND m.status IN ('SIMULATING','COMPLETED') "
        "AND t.uav_id=? AND t.sequence=? AND t.event_type='simulated_waypoint'",
        (payload.mission_id, payload.sector_id, payload.snapshot_id, ref.uav_id, ref.sequence),
    ).fetchone()
    event = (json.loads(row["metrics_json"]).get("exercise") or {}) if row else {}
    if (not row or event.get("simulated") is not True or event.get("uav_id") != ref.uav_id
            or event.get("sequence") != ref.sequence
            or CASES.get(event.get("thermal_case")) != (payload.delta_t_c, payload.smoke_conf)
            or event.get("delta_t_c") != payload.delta_t_c or event.get("smoke_conf") != payload.smoke_conf
            or event.get("location") != payload.location
            or waypoint_location(snapshot, json.loads(row["xyz_json"])) != payload.location):
        raise ApiError("ALERT_MISMATCH", "随航告警与原任务航点或双指标不一致，请重新载入", {}, 409)
    return {**ref.model_dump(), "mission_id":payload.mission_id, "agl_m":row["agl_m"],
            "recorded_at":row["ts"], "simulated":True}


def response_plan(triage, spread, route, resources):
    verdict = triage["verdict"]
    reviewed = (triage.get("visual_review") or {}).get("decision")
    if verdict != "CONFIRMED_WILDFIRE":
        if reviewed == "false_alarm":
            return ResponsePlan(status="NO_RESPONSE", conclusion="人工复核已排除明火",
                                steps=["保留影像复核记录，不生成扑救路线。"], assumption="仅用于教学。")
        rock = verdict == "FALSE_ALARM_SOLAR_ROCK"
        return ResponsePlan(
            status="NO_RESPONSE" if rock else "REVIEW_ONLY",
            conclusion="倾向裸岩受热误报" if rock else "证据不足，待复核",
            steps=["点击人工影像确认，核对地物、烟羽与火光。" if rock else "复核原航点，补充温升、烟羽与气象证据。",
                   "不生成扑救路线，不分配模拟资源。"], assumption="仅用于教学分类。")
    area = spread["spread"]["30"]["properties"]["area_ha"]
    demand = max(1, math.ceil(area / HECTARES_PER_UNIT))
    capacity = min(resources[k] // n for k, n in UNIT.items()) if resources is not None else None
    required = {k: n*demand for k,n in UNIT.items()}
    missing = {k: max(0, required[k]-resources[k]) for k in UNIT} if resources is not None else None
    steps = ["核对双指标、原始位置及 15 / 30 / 60 分钟包络，等待指挥员复核。"]
    if not route.get("route"):
        status = "NO_ROUTE"
        steps.append("当前路网没有通过筛选的路径。暂停模拟编组，复核道路数据与受阻路段。")
    elif route["status"] != "SAFE_ROUTE_FOUND":
        status = "BLOCKED"
        steps.append("任务或气象校验未通过，路线仅供分析。补齐同快照可用巡检任务后重新研判。")
    elif capacity is None:
        status = "UNREGISTERED"
        steps.append("尚未登记消防资源。填写模拟资源后重新评估，暂不分配。")
    elif capacity < demand:
        status = "SHORTAGE"
        steps.append("现有资源不足，按可组成的完整组数试算，缺口需补录或复核。")
    else:
        status = "REVIEW_READY"
        steps.append("按模拟编组表核对登记资源，复核基站、受阻路段和林道交接点。")
    if route.get("route"):
        if route.get("fire_path"):
            steps.append("从林道交接点至火源点仅作地形推演，进入火势包络，禁止作为通行或审批路线。")
        steps.append("水源仅为地图候选点，需核实取水条件。" if route.get("water_point")
                     else "无可核验的邻近水源，供水条件待确认。")
    steps.append("仅人工登记教学决定，不实际派遣。")
    groups = min(capacity or 0, demand) if status in {"SHORTAGE","REVIEW_READY"} else 0
    return ResponsePlan(status=status, conclusion="人工影像确认明火，待指挥复核" if reviewed == "fire" else "疑似明火，达到模拟告警阈值", teams_required=demand,
                        teams_available=capacity, teams_proposed=groups, required=required,
                        proposed={k:n*groups for k,n in UNIT.items()} if capacity is not None else None,
                        shortfall=missing, steps=steps, assumption=RULE, route_review_only=status!="REVIEW_READY")
