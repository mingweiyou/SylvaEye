"""Local read-only exercise using the bundled MCP stdio service."""
import json
import os
import subprocess
import sys
from pathlib import Path
from threading import BoundedSemaphore

from app.core.errors import ApiError

_LIMIT = BoundedSemaphore(2)


def inspect_plan(root, args, risk_layer=None):
    if not _LIMIT.acquire(blocking=False):
        raise ApiError("MCP_BUSY", "试算服务繁忙，请稍后重试", {}, 503)
    try:
        scope = {key: args[key] for key in ("sector_id", "snapshot_id")}
        tools = {"query_sector": scope, "plan_patrol": args, "compare_triage": {}}
        requests = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2024-11-05", capabilities={},
                                                        clientInfo=dict(name="studio", version="1"))),
            dict(method="notifications/initialized"), dict(id=2, method="tools/list"),
            *(dict(id=i, method="tools/call", params=dict(name=k, arguments=v))
              for i, (k, v) in enumerate(tools.items(), 3)),
        ]
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH") if k in os.environ}
        env["SYLVAEYE_MCP_ROOT"] = str(Path(root).resolve())
        if risk_layer is not None:
            # Keep the tools read-only. Forward a compact copy for this process, without DB access.
            env["SYLVAEYE_PRIORITY"] = json.dumps([args["sector_id"], args["snapshot_id"],
                risk_layer.revision, [c.row*10000+c.col if c.level=="high" else -(c.row*10000+c.col+1)
                                      for c in risk_layer.cells]], separators=(",", ":"))
        proc = subprocess.run([sys.executable, "-X", "utf8", "-m", "scripts.mcp_server"],
                              input="".join(json.dumps(dict(jsonrpc="2.0", **r)) + "\n" for r in requests),
                              cwd=Path(__file__).resolve().parents[1], env=env, timeout=20, check=True,
                              capture_output=True, encoding="utf8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        replies = {r["id"]: r["result"] for r in map(json.loads, proc.stdout.splitlines())}
        if replies[1]["protocolVersion"] != "2024-11-05" or set(tools) != {t["name"] for t in replies[2]["tools"]}:
            raise ValueError
        answers = {}
        for i, key in enumerate(tools, 3):
            value = replies[i]["content"][0]["text"]
            if replies[i].get("isError"):
                raise ApiError("MCP_TOOL_REJECTED", "试算未通过", {"tool": key, "reason": value}, 422)
            answers[key] = json.loads(value)
        return {"simulated": True, "read_only": True, "protocol": replies[1]["protocolVersion"], **answers}
    except (OSError, subprocess.SubprocessError, KeyError, IndexError, TypeError, ValueError):
        raise ApiError("MCP_UNAVAILABLE", "本机只读服务未返回有效结果，未创建任务", {}, 503)
    finally:
        _LIMIT.release()
