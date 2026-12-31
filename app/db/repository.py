from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from app.audit import CANONICAL_VERSION, audit_digest, canonical_json, utc_now, verify_chain
from app.core.errors import ApiError


def console_overview_records(connection: sqlite3.Connection, sector_id: str, snapshot_id: str | None) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    params = (sector_id, snapshot_id, snapshot_id)
    missions = connection.execute(
        "SELECT id, status, mission_mode, planner, uav_count, created_at, metrics_json, routes_3d_json "
        "FROM patrol_missions WHERE sector_id = ? AND (? IS NULL OR snapshot_id = ?) "
        "ORDER BY created_at DESC, id DESC LIMIT 10",
        params,
    ).fetchall()
    incidents = connection.execute(
        "SELECT id, verdict, state, created_at, evidence_json, route_json "
        "FROM fire_incidents WHERE sector_id = ? AND (? IS NULL OR snapshot_id = ?) "
        "ORDER BY created_at DESC, id DESC LIMIT 20",
        params,
    ).fetchall()
    return missions, incidents


def latest_mission_telemetry(connection: sqlite3.Connection, mission_id: str) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT e.uav_id, e.sequence, e.xyz_json, e.agl_m, e.gsd_m_px, e.los_margin_m, "
        "e.battery_wh, e.event_type, e.ts FROM telemetry_events e "
        "WHERE e.mission_id = ? AND NOT EXISTS ("
        "SELECT 1 FROM telemetry_events newer WHERE newer.mission_id = e.mission_id "
        "AND newer.uav_id = e.uav_id AND (newer.sequence > e.sequence OR "
        "(newer.sequence = e.sequence AND newer.id > e.id))) "
        "ORDER BY e.uav_id",
        (mission_id,),
    ).fetchall()


def mission_event(state: str) -> dict[str, str]:
    return {"state": state, "at": utc_now()}


def advance_replay(connection: sqlite3.Connection, mission_id: str, target: str) -> None:
    """Persist the first playback only. Reconnecting or rereading is idempotent."""
    with connection:
        if not connection.in_transaction:
            connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT status, metrics_json FROM patrol_missions WHERE id=?", (mission_id,)
        ).fetchone()
        if row is None:
            raise ApiError("NOT_FOUND", "找不到巡检任务", {}, 404)
        current, metrics = row[0], json.loads(row[1] or "{}")
        if metrics.get("usable") is not True:
            raise ApiError("MISSION_UNAVAILABLE", "航线未通过校验，只能复核或重新规划", {}, 409)
        if target not in ("SIMULATING", "COMPLETED"):
            raise ApiError("INVALID_STATE_TRANSITION", "无效的回放状态", {}, 409)
        if current in (target, "COMPLETED"):
            return
        if (current, target) not in {("PLANNED", "SIMULATING"), ("SIMULATING", "COMPLETED")}:
            raise ApiError("INVALID_STATE_TRANSITION", "不能越级变更回放状态", {"state": current}, 409)
        metrics.setdefault("workflow", []).append(mission_event(target))
        connection.execute("UPDATE patrol_missions SET status=?, metrics_json=? WHERE id=? AND status=?",
                           (target, json.dumps(metrics, ensure_ascii=False), mission_id, current))


def save_patrol(connection: sqlite3.Connection, result: dict, sector_id: str, snapshot_id: str, uav_count: int, mission_mode: str) -> None:
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    metrics = result["metrics"]
    workflow = metrics.setdefault("workflow", [])
    workflow.append(mission_event("PLANNED"))
    if metrics.get("usable") is not True:
        workflow.extend([mission_event("LOS_DEGRADED"), mission_event("RELAY_RECOMMENDED")])
    result.update(status=workflow[-1]["state"], mission_mode=mission_mode)
    with connection:
        connection.execute("INSERT INTO patrol_missions (id, sector_id, snapshot_id, mode, mission_mode, planner, uav_count, relay_json, routes_3d_json, metrics_json, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (result["mission_id"], sector_id, snapshot_id, None, mission_mode, result["planner"], uav_count, json.dumps(result["relay"], ensure_ascii=False), json.dumps(result["routes"], ensure_ascii=False), json.dumps(result["metrics"], ensure_ascii=False), result["status"], now))
        for event in result["telemetry"]:
            connection.execute("INSERT INTO telemetry_events (id, mission_id, uav_id, sequence, xyz_json, agl_m, gsd_m_px, los_margin_m, battery_wh, event_type, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (event["id"], result["mission_id"], event["uav_id"], event["sequence"], json.dumps(event["xyz"]), event["agl_m"], event["gsd_m_px"], event["los_margin_m"], event["battery_wh"], event["event_type"], now))


def _stored_route(result: dict) -> dict:
    stored_route=dict(result["routing"])
    if stored_route.get("confirmation_token"):
        stored_route["confirmation_token"]="sha256:"+hashlib.sha256(stored_route["confirmation_token"].encode()).hexdigest()
    return stored_route


def save_incident(connection: sqlite3.Connection, result: dict, sector_id: str, snapshot_id: str) -> None:
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    stored_route = _stored_route(result)
    with connection:
        connection.execute("INSERT INTO fire_incidents (id, sector_id, snapshot_id, delta_t_c, smoke_conf, verdict, evidence_json, spread_geojson, route_json, state, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (result["incident_id"], sector_id, snapshot_id, result["triage"]["inputs"]["delta_t_c"], result["triage"]["inputs"]["smoke_conf"], result["triage"]["verdict"], json.dumps(result["triage"], ensure_ascii=False), json.dumps(result["spread"], ensure_ascii=False), json.dumps(stored_route, ensure_ascii=False), result["state"], now))


def _next_digest(connection: sqlite3.Connection, incident_id: str) -> str | None:
    row = connection.execute("SELECT sha256_digest FROM dispatch_audit_logs WHERE incident_id = ? ORDER BY signed_at DESC, rowid DESC LIMIT 1", (incident_id,)).fetchone()
    return row[0] if row else None


def _next_global_digest(connection: sqlite3.Connection) -> str | None:
    row = connection.execute("SELECT sha256_digest FROM dispatch_audit_logs ORDER BY signed_at DESC, rowid DESC LIMIT 1").fetchone()
    return row[0] if row else None


def append_manual_anomaly_audit(connection: sqlite3.Connection, anomaly: dict[str, Any], actor: str, action: str) -> dict[str, str]:
    event_id = uuid.uuid4().hex
    occurred_at = utc_now()
    previous = _next_global_digest(connection)
    audit_payload = {"anomaly": anomaly, "actor_identity": "educational_simulated_actor"}
    digest = audit_digest(event_id, None, actor, action, audit_payload, occurred_at, previous)
    connection.execute("INSERT INTO dispatch_audit_logs (id, incident_id, actor, action, guard_events_json, payload_json, canonical_version, previous_digest, sha256_digest, signed_at) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)", (event_id, actor, action, "[]", json.dumps(audit_payload, ensure_ascii=False), CANONICAL_VERSION, previous, digest, occurred_at))
    return {"event_id": event_id, "sha256_digest": digest, "updated_at": occurred_at}


def list_manual_anomalies(connection: sqlite3.Connection, sector_id: str, snapshot_id: str) -> list[dict[str, Any]]:
    rows = connection.execute("SELECT id, actor, action, payload_json, signed_at FROM dispatch_audit_logs WHERE incident_id IS NULL AND action IN ('CREATE', 'REVIEW', 'UPDATE') ORDER BY signed_at, rowid").fetchall()
    records: dict[str, dict[str, Any]] = {}
    for row in rows:
        payload = json.loads(row["payload_json"])
        anomaly = payload.get("anomaly", {})
        if anomaly.get("sector_id") != sector_id or anomaly.get("snapshot_id") != snapshot_id:
            continue
        anomaly["actor"] = row["actor"]
        anomaly["updated_at"] = row["signed_at"]
        records[anomaly["anomaly_id"]] = anomaly
    ordered_records = sorted(records.values(), key=lambda item: ({"P1": 0, "P2": 1, "P3": 2, "P4": 3}[item["priority"]], item["uncertainty"], -len(item["evidence"]), item["location"][0], item["location"][1], item["notes"], tuple(item["evidence"])))
    return ordered_records


def incident_evidence_digest(incident_id: str, sector_id: str, snapshot_id: str, triage: dict, spread: dict, route: dict) -> str:
    evidence = {
        "incident_id": incident_id, "sector_id": sector_id, "snapshot_id": snapshot_id,
        "triage": triage, "spread": spread,
        "route": {key: value for key, value in route.items() if key not in {"confirmation_token", "evidence_digest"}},
    }
    return hashlib.sha256(canonical_json(evidence).encode("utf-8")).hexdigest()


def _transition_with_audit(connection: sqlite3.Connection, incident_id: str, action: str, actor: str, payload: dict[str, Any], target_state: str) -> dict[str, Any]:
    allowed = {"ASSESSED": {"PENDING_APPROVAL"}, "PENDING_APPROVAL": {"APPROVED", "REJECTED"}, "DETECTED": {"ASSESSED"}}
    incident = connection.execute("SELECT * FROM fire_incidents WHERE id = ?", (incident_id,)).fetchone()
    if incident is None:
        raise ApiError("NOT_FOUND", "找不到火情事件", {"incident_id": incident_id}, 404)
    current = incident["state"]
    visual_review = action == "VISUAL_REVIEW" and current == target_state == "ASSESSED"
    if not visual_review and target_state not in allowed.get(current, set()):
        raise ApiError("INVALID_STATE_TRANSITION", f"不允许从 {current} 迁移到 {target_state}", {"state": current, "target_state": target_state}, 409)
    if action.lower() in {"approve", "reject"} and (not actor.strip() or not (payload.get("reason") or "").strip()):
        raise ApiError("GUARD_BLOCKED", "审批必须提供操作者和理由", {}, 403)
    if target_state == "PENDING_APPROVAL" and incident["verdict"] != "CONFIRMED_WILDFIRE":
        raise ApiError("GUARD_BLOCKED", "只有确认真火才可进入审批", {}, 403)
    consumed_route_json = None
    if target_state == "APPROVED":
        if incident["verdict"] != "CONFIRMED_WILDFIRE":
            raise ApiError("GUARD_BLOCKED", "只有确认真火才可批准派遣", {}, 403)
        if payload.get("manual_confirmed") is not True:
            raise ApiError("GUARD_BLOCKED", "批准必须由操作者明确确认", {}, 403)
        route = json.loads(incident["route_json"] or "{}")
        if not route.get("route_id") or payload.get("route_id") != route.get("route_id"):
            raise ApiError("GUARD_BLOCKED", "航线确认不匹配", {}, 403)
        if route.get("status") != "SAFE_ROUTE_FOUND":
            raise ApiError("GUARD_BLOCKED", "不存在安全路线，不能批准派遣", {}, 403)
        safety = route.get("safety_context", {})
        if not safety.get("weather_check_passed") or not safety.get("flight_check_passed") or not safety.get("mission_id") or safety.get("remaining_battery_wh") is None:
            raise ApiError("GUARD_BLOCKED", "天气或同快照飞行任务安全检查未通过", {}, 403)
        token = payload.get("confirmation_token")
        if token and str(route.get("confirmation_token")).startswith("sha256:"):
            token="sha256:"+hashlib.sha256(token.encode()).hexdigest()
        if not token or not route.get("confirmation_token") or not secrets.compare_digest(token.encode(), route["confirmation_token"].encode()):
            raise ApiError("GUARD_BLOCKED", "确认令牌无效或已使用", {}, 403)
        binding = incident_evidence_digest(incident_id, incident["sector_id"], incident["snapshot_id"], json.loads(incident["evidence_json"]), json.loads(incident["spread_geojson"]), route) if route.get("evidence_digest") else None
        if binding is None or binding != route.get("evidence_digest"):
            raise ApiError("GUARD_BLOCKED", "确认令牌绑定的研判证据已变化或缺失", {}, 403)
        payload = {**payload, "evidence_digest": binding, "mission_id": safety.get("mission_id")}
        consumed_route = {**route, "confirmation_token": None, "evidence_digest": binding}
        consumed_route_json = json.dumps(consumed_route)
        consumed = connection.execute("UPDATE fire_incidents SET route_json = ? WHERE id = ? AND state = ? AND route_json = ?", (consumed_route_json, incident_id, current, incident["route_json"]))
        if consumed.rowcount != 1:
            raise ApiError("GUARD_BLOCKED", "确认令牌无效或已使用", {}, 403)
    event_id = uuid.uuid4().hex
    stored_route = json.loads(incident["route_json"] or "{}")
    audit_payload = {**payload, "sector_id": incident["sector_id"], "snapshot_id": incident["snapshot_id"],
                     "verdict": incident["verdict"], "route_id": stored_route.get("route_id"),
                     "evidence_digest": stored_route.get("evidence_digest"), "previous_state": current,
                     "target_state": target_state}
    if target_state == "APPROVED":
        plan = stored_route.get("response_plan") or {}
        audit_payload["approval_scope"] = (
            "SIMULATED_ROUTE_AND_PLAN" if plan.get("status") == "REVIEW_READY"
            and plan.get("route_review_only") is False else "SIMULATED_ROUTE_ONLY"
        )
        audit_payload["response_plan_status"] = plan.get("status")
    audit_payload.pop("confirmation_token", None)
    occurred_at = utc_now()
    previous = _next_digest(connection, incident_id)
    digest = audit_digest(event_id, incident_id, actor, action, audit_payload, occurred_at, previous)
    updated = connection.execute("UPDATE fire_incidents SET state = ? WHERE id = ? AND state = ?", (target_state, incident_id, current))
    if updated.rowcount != 1:
        raise ApiError("INVALID_STATE_TRANSITION", "状态已被其他操作改变", {}, 409)
    connection.execute("INSERT INTO dispatch_audit_logs (id, incident_id, actor, action, guard_events_json, payload_json, canonical_version, previous_digest, sha256_digest, signed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (event_id, incident_id, actor, action, json.dumps(audit_payload.get("guard_events", []), ensure_ascii=False), json.dumps(audit_payload, ensure_ascii=False), CANONICAL_VERSION, previous, digest, occurred_at))
    return {"incident_id": incident_id, "state": target_state, "event_id": event_id, "sha256_digest": digest}


def transition_with_audit(connection: sqlite3.Connection, incident_id: str, action: str, actor: str, payload: dict[str, Any], target_state: str) -> dict[str, Any]:
    with connection:
        return _transition_with_audit(connection, incident_id, action, actor, payload, target_state)


def dispatch_with_audit(connection: sqlite3.Connection, incident_id: str, action: str, actor: str, payload: dict[str, Any], target_state: str) -> dict[str, Any]:
    with connection:
        if not connection.in_transaction:
            connection.execute("BEGIN IMMEDIATE")
        incident = connection.execute("SELECT state FROM fire_incidents WHERE id = ?", (incident_id,)).fetchone()
        if incident is None:
            raise ApiError("NOT_FOUND", "找不到火情事件", {"incident_id": incident_id}, 404)
        if {"approve": "APPROVED", "reject": "REJECTED"}.get(action.lower()) != target_state:
            raise ApiError("INVALID_STATE_TRANSITION", "审批动作和目标状态不匹配", {}, 409)
        if incident["state"] == "ASSESSED":
            _transition_with_audit(connection, incident_id, "SUBMIT_FOR_APPROVAL", actor, payload, "PENDING_APPROVAL")
        return _transition_with_audit(connection, incident_id, action, actor, payload, target_state)


class AuditRepository:
    def __init__(self, connection: sqlite3.Connection | None = None):
        self.connection = connection

    def append(self, connection_or_contract: sqlite3.Connection | Any, contract: Any | None = None) -> None:
        connection = connection_or_contract if contract is not None else self.connection
        audit: Any = contract if contract is not None else connection_or_contract
        if connection is None:
            raise ValueError("数据库连接不能为空")
        connection.execute("INSERT INTO dispatch_audit_logs (id, incident_id, actor, action, guard_events_json, payload_json, canonical_version, previous_digest, sha256_digest, signed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (audit.id, audit.incident_id, audit.actor, audit.action, json.dumps(audit.guard_events, ensure_ascii=False), json.dumps(audit.payload, ensure_ascii=False), audit.canonical_version, audit.previous_digest, audit.sha256_digest, audit.signed_at.isoformat().replace("+00:00", "Z")))


def list_audit(connection: sqlite3.Connection, incident_id: str) -> list[dict[str, Any]]:
    rows = connection.execute("SELECT * FROM dispatch_audit_logs WHERE incident_id = ? ORDER BY signed_at, rowid", (incident_id,)).fetchall()
    entries = [dict(row) for row in rows]
    for entry, verified in zip(entries, verify_chain(entries)):
        entry["valid"] = verified
    return entries


def record_visual_review(connection, report, review):
    """Replace the current projection and append its decision atomically."""
    incident_id = report["incident_id"]
    triage = report["triage"]
    connection.execute(
        "UPDATE fire_incidents SET verdict=?, evidence_json=?, spread_geojson=?, route_json=? WHERE id=?",
        (triage["verdict"], json.dumps(triage), json.dumps(report["spread"]),
         json.dumps(_stored_route(report)), incident_id),
    )
    _transition_with_audit(connection, incident_id, "VISUAL_REVIEW", review["reviewer"], review, "ASSESSED")
