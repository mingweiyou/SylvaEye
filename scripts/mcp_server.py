"""Read-only SylvaEye teaching tools over MCP stdio (JSON-RPC)."""

import json
import sys
import os
from pathlib import Path

from app.core.errors import ApiError
from app.data_sources.snapshots import load_sector_snapshot
from app.experiments import comparison
from app.mountain_planner import plan_patrol
from app.models.contracts import RiskLayer
from app.sector_ingest import compute_snapshot

ROOT = Path(os.environ.get("SYLVAEYE_MCP_ROOT", Path(__file__).resolve().parents[1] / "data/seeds"))
SCOPE = {"sector_id": {"type": "string"}, "snapshot_id": {"type": "string"}}
PLAN = {**SCOPE, "agl_m": {"type": "number"}, "uav_count": {"type": "integer", "minimum": 1, "maximum": 3}}
TOOLS = {
    name: dict(
        name=name,
        description=description,
        inputSchema=dict(type="object", properties=fields, required=list(fields), additionalProperties=False),
    )
    for name, description, fields in [
        ("query_sector", "读取指定样区快照的教学火险与高程范围", SCOPE),
        ("plan_patrol", "只读试算仿地与中继，不签发任务或批准工单", PLAN),
        ("compare_triage", "对照教学样例中的单红外和双指标误报", {}),
    ]
}


def call(name, args):
    if name not in TOOLS or not isinstance(args, dict) or set(args) != set(TOOLS[name]["inputSchema"]["properties"]):
        raise ValueError
    if name == "compare_triage":
        return comparison()
    if any(not isinstance(args[k], str) or not args[k].strip() for k in SCOPE):
        raise ValueError
    s = load_sector_snapshot(ROOT, args["sector_id"], args["snapshot_id"])
    if name == "query_sector":
        d = compute_snapshot(s)
        return {**args, "teaching": True, "fwi_level": d["fwi_level"], "relief_m": d["terrain"]["relief_m"]}
    n, h = args["uav_count"], args["agl_m"]
    if type(n) != int or not 1 <= n <= 3 or type(h) not in (float, int):
        raise ValueError
    layer = RiskLayer()
    if "SYLVAEYE_PRIORITY" in os.environ:
        sector, snapshot, revision, values = json.loads(os.environ["SYLVAEYE_PRIORITY"])
        if (sector, snapshot) != (args["sector_id"], args["snapshot_id"]):
            raise ValueError
        cells = []
        for code in values:
            row, col = divmod(code if code >= 0 else -code - 1, 10000)
            cells.append(dict(row=row, col=col, level="high" if code>=0 else "low"))
        layer = RiskLayer(revision=revision, cells=cells)
    result = plan_patrol(s, h, n, "risk_weighted_multi", True, "terrain_following", risk_layer=layer)
    return {"teaching": True, "metrics": result["metrics"], "warnings": result["warnings"], "relay": result["relay"]}


def respond(request):
    response = {"jsonrpc": "2.0", "id": request.get("id")}
    method = request.get("method")
    if "id" not in request:
        return None
    if method == "initialize":
        result = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "sylvaeye", "version": "1.0.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": list(TOOLS.values())}
    elif method == "tools/call":
        try:
            p = request["params"]
            output = call(p["name"], p.get("arguments", {}))
            result = {"content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}]}
        except ApiError as exc:
            result = {"isError": True, "content": [{"type": "text", "text": exc.code}]}
        except (KeyError, ValueError, TypeError, AttributeError):
            return {**response, "error": {"code": -32602, "message": "Invalid tool or arguments"}}
    else:
        return {**response, "error": {"code": -32601, "message": "Method not found"}}
    return {**response, "result": result}


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf8")
    sys.stdout.reconfigure(encoding="utf8")
    for line in sys.stdin:
        try:
            reply = respond(json.loads(line))
        except (ValueError, AttributeError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=False), flush=True)
