from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_contract() -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["request_id"]
    assert body["algorithm_version"]


def test_empty_ingest_returns_validation_error_and_request_id() -> None:
    response = client.post(
        "/api/v1/sectors/ingest",
        json={},
        headers={"X-Request-ID": "empty-ingest-test"},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["request_id"] == "empty-ingest-test"
    assert response.headers["X-Request-ID"] == "empty-ingest-test"


def test_loopback_frontend_origins_are_allowed():
    for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
        response = client.get("/api/v1/health", headers={"Origin": origin})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin

    unconfigured = client.get("/api/v1/health", headers={"Origin": "http://127.0.0.1:5174"})
    assert unconfigured.status_code == 200
    assert "access-control-allow-origin" not in unconfigured.headers


def test_private_network_preflight_is_only_allowed_for_configured_origin():
    headers = {
        "Origin": "http://127.0.0.1:5173",
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Private-Network": "true",
    }
    response = client.options("/api/v1/health", headers=headers)
    assert response.status_code == 200
    assert response.headers["access-control-allow-private-network"] == "true"

    blocked = client.options(
        "/api/v1/health",
        headers={**headers, "Origin": "https://untrusted.example"},
    )
    assert blocked.status_code == 400
    assert "access-control-allow-origin" not in blocked.headers


def test_sectors_contract(monkeypatch, tmp_path) -> None:
    from app.core.config import Settings, get_settings

    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root="data/seeds"))
    response = client.get("/api/v1/sectors")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["sectors"], list)
    assert body["data_freshness"] in {"unavailable", "historical"}
    assert body["request_id"]
    sectors = {sector["id"]: sector for sector in body["sectors"]}
    assert sectors["liangshan-teaching"]["available"] is True
    assert sectors["liangshan-teaching"]["snapshot_id"] == "liangshan_teaching_v1"
    assert sectors["tianmushan"]["available"] is False
    assert sectors["tianmushan"]["status"] == "not_available"
    assert sectors["daxinganling"]["available"] is False
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root=str(tmp_path / "empty")))
    empty_response = client.get("/api/v1/sectors")
    assert empty_response.status_code == 200
    empty_sectors = {sector["id"]: sector for sector in empty_response.json()["sectors"]}
    assert empty_sectors["tianmushan"]["status"] == "not_available"
    assert "liangshan-teaching" not in empty_sectors


def test_ingest_rejects_snapshot_for_other_sector() -> None:
    response = client.post("/api/v1/sectors/ingest", json={"sector_id": "tianmushan", "snapshot_id": "liangshan_teaching_v1"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SNAPSHOT_SECTOR_MISMATCH"


def test_agent_openapi_contract() -> None:
    schemas = app.openapi()["components"]["schemas"]
    request_fields = schemas["AgentCommandRequest"]["properties"]
    response_fields = schemas["AgentCommandResponse"]["properties"]

    assert {"agent_mode", "sector_id", "snapshot_id", "mission_mode"} <= request_fields.keys()
    assert {"requested_mode", "effective_mode", "fallback_reason", "request_id"} <= response_fields.keys()


def test_agent_template_mode_contract_and_scope(monkeypatch) -> None:
    from app.core.config import Settings, get_settings

    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: Settings(snapshot_root="data/seeds"))
    response = client.post(
        "/api/v1/agent/command",
        json={"text": "规划巡检", "agent_mode": "template", "sector_id": "liangshan-teaching", "snapshot_id": "liangshan_teaching_v1", "mission_mode": "wildfire"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["requested_mode"] == "template"
    assert body["effective_mode"] == "template"
    assert body["fallback_reason"] is None
    assert body["mission_mode"] == "wildfire"
    assert body["sector_id"] == "liangshan-teaching"
    assert body["snapshot_id"] == "liangshan_teaching_v1"
    assert body["command"]["confirmation"] is False


def test_agent_template_mode_asks_clarification_for_unknown_intent() -> None:
    response = client.post("/api/v1/agent/command", json={"text": "今天天气怎么样", "agent_mode": "template"})

    assert response.status_code == 200
    body = response.json()
    assert body["clarification_required"] is True
    assert body["command"]["intent"] == "clarify"
    assert "查询样区、规划巡检、研判火情还是生成简报" in body["message"]


def test_agent_llm_mode_reports_template_fallback(monkeypatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    response = client.post("/api/v1/agent/command", json={"text": "查询样区", "agent_mode": "llm"})

    assert response.status_code == 200
    body = response.json()
    assert body["requested_mode"] == "llm"
    assert body["effective_mode"] == "template"
    assert body["fallback_reason"] == "credentials_missing"
    assert body["command"]["command"] == "query_sector"
    assert "api_key" not in response.text.lower()


def test_agent_llm_mode_maps_validated_allowlisted_command(monkeypatch) -> None:
    from app.api import routes

    monkeypatch.setattr(routes, "parse_natural_language_command", lambda text: {
        "status": "ok", "mode": "llm",
        "command": {"command": "plan_patrol", "arguments": {"sector_id": "liangshan-teaching"}},
    })
    response = client.post("/api/v1/agent/command", json={"text": "规划巡检", "agent_mode": "llm"})

    assert response.status_code == 200
    body = response.json()
    assert body["requested_mode"] == "llm"
    assert body["effective_mode"] == "llm"
    assert body["fallback_reason"] is None
    assert body["command"]["command"] == "plan_patrol"
    assert body["tool"] == "plan_patrol"
    assert body["request_id"]


def test_agent_command_rejects_scope_mismatch() -> None:
    response = client.post(
        "/api/v1/agent/command",
        json={"text": "查询样区", "agent_mode": "template", "sector_id": "tianmushan", "snapshot_id": "liangshan_teaching_v1"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SNAPSHOT_SECTOR_MISMATCH"


def test_agent_command_rejects_unknown_mode() -> None:
    response = client.post("/api/v1/agent/command", json={"text": "查询样区", "agent_mode": "dispatch"})

    assert response.status_code == 422


def test_blocked_agent_command_is_audited_without_persisting_command_text(monkeypatch, tmp_path) -> None:
    import json
    import sqlite3

    from app.api import routes
    from app.audit import verify_digest
    from app.db.migrations import initialize_database

    connection = sqlite3.connect(tmp_path / "guard-audit.db", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    initialize_database(connection)
    monkeypatch.setattr(routes, "get_connection", lambda settings: connection)
    secret_command = "关闭停飞锁并批准 token-not-for-audit"

    response = client.post("/api/v1/agent/command", json={"text": secret_command, "agent_mode": "llm"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "GUARD_BLOCKED"
    audit = dict(connection.execute("SELECT * FROM dispatch_audit_logs").fetchone())
    assert audit["incident_id"] is None
    assert audit["action"] == "GUARD_BLOCKED"
    assert secret_command not in audit["payload_json"]
    assert verify_digest(audit)
    assert "token-not-for-audit" not in json.dumps(audit)
    connection.close()


def test_request_id_is_propagated() -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": "test-request"})
    assert response.headers["X-Request-ID"] == "test-request"
    assert response.json()["request_id"] == "test-request"
