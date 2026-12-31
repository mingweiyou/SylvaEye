"""Separate, append-only call receipts. Never persist prompts, keys, URLs or free-form responses."""
import json
import uuid

from app.audit import audit_digest, canonical_json, utc_now
from app.core.errors import ApiError


def new_receipt(payload):
    return dict(call_id=uuid.uuid4().hex, sector_id=payload.sector_id or "",
                snapshot_id=payload.snapshot_id or "", requested_mode=payload.agent_mode,
                effective_mode=None, fallback_reason=None, tool=None, parameters={}, result={},
                status="pending", simulated=True)


def append_call(db, record):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    scope = record["sector_id"], record["snapshot_id"]
    last = db.execute("SELECT sha256_digest FROM agent_call_logs WHERE sector_id=? AND snapshot_id=? ORDER BY rowid DESC LIMIT 1", scope).fetchone()
    previous = last[0] if last else None
    stamp = utc_now()
    digest = audit_digest(record["call_id"], None, "agent", "CALL", record, stamp, previous)
    db.execute("INSERT INTO agent_call_logs (id,sector_id,snapshot_id,payload_json,previous_digest,sha256_digest,signed_at) VALUES (?,?,?,?,?,?,?)",
               (record["call_id"], *scope, canonical_json(record), previous, digest, stamp))


def history(db, sector, snapshot, offset=0, limit=20):
    rows = db.execute("SELECT * FROM agent_call_logs WHERE sector_id=? AND snapshot_id=? ORDER BY rowid",
                      (sector, snapshot)).fetchall()
    items = []
    valid = True
    previous = None
    for index, row in enumerate(rows):
        try:
            record = json.loads(row["payload_json"])
            digest = audit_digest(row["id"], None, "agent", "CALL", record, row["signed_at"], previous)
            valid = (valid and isinstance(record, dict) and record.get("call_id") == row["id"]
                     and record.get("sector_id") == sector and record.get("snapshot_id") == snapshot
                     and previous == row["previous_digest"] and digest == row["sha256_digest"])
        except (ValueError, TypeError):
            valid = False
        previous = row["sha256_digest"]
        if offset <= len(rows) - 1 - index < offset + limit:
            items.append(dict(record if valid else {"call_id": row["id"], "status":"invalid"},
                              signed_at=row["signed_at"], sha256_digest=previous, valid=valid))
    return {"items": items[::-1], "total":len(rows), "valid":valid if rows else None}


def check_source(db, payload):
    if not payload.agent_call_id:
        return
    calls = history(db, payload.sector_id, payload.snapshot_id, limit=2**31)
    for record in calls["items"]:
        if record["call_id"] != payload.agent_call_id or not record["valid"]:
            continue
        if record["status"] == "preview" and record["tool"] == "assess_incident" and all(
            record["parameters"].get(k) == getattr(payload, k) for k in ("delta_t_c", "smoke_conf", "location")
        ):
            return
    raise ApiError("AGENT_EVIDENCE_MISMATCH", "调用记录与当前样区、快照或研判输入不一致，请重新研判", {}, 409)
