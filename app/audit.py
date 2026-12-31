from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

CANONICAL_VERSION = "json-sort-compact-utf8-v1"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def audit_digest(event_id: str, incident_id: str | None, actor: str, action: str, payload: Any, occurred_at: str, previous_digest: str | None) -> str:
    body = {"event_id": event_id, "incident_id": incident_id, "actor": actor, "action": action, "payload": payload, "occurred_at": occurred_at, "previous_digest": previous_digest}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def verify_digest(row: dict[str, Any]) -> bool:
    try:
        if row.get("canonical_version", CANONICAL_VERSION) != CANONICAL_VERSION:
            return False
        expected = audit_digest(row["id"], row["incident_id"], row["actor"], row["action"], json.loads(row["payload_json"]), row["signed_at"], row["previous_digest"])
        return expected == row["sha256_digest"]
    except (ValueError, TypeError, KeyError):
        return False


def verify_chain(entries: list[dict[str, Any]]) -> list[bool]:
    previous = None
    for_chain = True
    results = []
    for entry in entries:
        for_chain = for_chain and entry.get("previous_digest") == previous and verify_digest(entry)
        results.append(for_chain)
        previous = entry.get("sha256_digest")
    return results
