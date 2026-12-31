"""Keep the real local service running and verify its HTTP contract before opening the UI."""
import argparse
import json
import socket
import sys
import threading
import time
import webbrowser
from datetime import UTC, datetime
from pathlib import Path

import httpx
import uvicorn

BASE = "http://127.0.0.1:8000"
STOP_FILE = Path("data/review.stop")


def probe(base=BASE):
    headers = {"Origin": "https://classroom.example"}
    results = {}
    with httpx.Client(base_url=base, trust_env=False, timeout=8, headers=headers) as client:
        for method, path, expected in [
            ("GET", "/openapi.json", 200), ("GET", "/api/v1/health", 200),
            ("GET", "/api/v1/patrol/plan", 200), ("POST", "/api/v1/patrol/plan", 422), ("POST", "/api/v1/sectors/ingest", 422),
        ]:
            pre = client.options(path, headers={"Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": "content-type", "Access-Control-Request-Private-Network": "true"})
            if pre.status_code != 200 or pre.headers.get("access-control-allow-private-network") != "true":
                raise RuntimeError(f"{path} PNA preflight failed: {pre.status_code}")
            response = client.post(path, json={}) if method == "POST" else client.get(path)
            if response.status_code != expected or response.headers.get("access-control-allow-origin") not in ("*", headers["Origin"]):
                raise RuntimeError(f"{path} HTTP {response.status_code} or CORS failure")
            data = response.json()
            if method == "POST" and data.get("error", {}).get("code") != "VALIDATION_ERROR":
                raise RuntimeError("Missing validation result")
            if path.endswith("health") and (data.get("status"), data.get("database")) != ("ok", "ok"):
                raise RuntimeError("Database unavailable")
            if method == "GET" and path.endswith("/plan"):
                if not isinstance(data, list) or not data or not all(
                    row["snapshot_id"] and row["available"] and row["verified_source"] for row in data
                ):
                    raise RuntimeError("Missing public planning snapshots")
            if path.endswith(".json") and not {"get", "post"} <= data["paths"].get("/api/v1/patrol/plan", {}).keys():
                raise RuntimeError("OpenAPI mismatch")
            results[method + " " + path] = {"http": response.status_code, "pna": pre.status_code,
                "request_id": response.headers.get("x-request-id")}
            entry = results[method + " " + path]
            if isinstance(data, list):
                entry["response"] = data
                entry["snapshots"] = [row["snapshot_id"] for row in data]
            elif method == "POST":
                entry["request"] = {}
                entry["response"] = data
                entry["code"] = data["error"]["code"]
                entry["missing_fields"] = sorted({e["loc"][-1] for e in data["error"]["details"]["errors"]
                                                  if e["type"] == "missing"})
        home = client.get("/")
        if home.status_code != 200 or 'id="app"' not in home.text:
            raise RuntimeError("Missing UI. Run npm.cmd --prefix frontend run build")
    with httpx.Client(base_url=base, trust_env=False, timeout=5) as local:
        status = local.get("/review/status")
        status.raise_for_status()
        server = status.json()
    pair = [r for r in server["records"] if r["source"] == "脚本自检"
            and r["path"] == "/api/v1/patrol/plan" and r["method"] in ("GET","POST")][-2:]
    if len(pair) != 2 or not pair[0].get("rows") or not pair[1].get("empty_object"):
        raise RuntimeError("Current service lacks same-path evidence. Restart this project's review service.")
    report = {"recorded_pair": pair, "checked_at": datetime.now(UTC).isoformat(), "base_url": base, "checks": results,
              "verification": "local process self-check, not platform acceptance",
              "pid": server["pid"], "started": server["started"],
              "command": "python -m scripts.review --check"}
    Path("spec/live-check.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    with socket.socket() as sock:
        sock.settimeout(1)
        active = sock.connect_ex(("127.0.0.1", 8000)) == 0
    if active or args.check:
        if active:
            print("Port 8000 is in use. Checking compatibility. If this fails close the old server first.")
        probe()
        if args.open:
            webbrowser.open(BASE)
        return
    if not Path("frontend/dist/index.html").is_file():
        sys.exit("Missing UI. Run npm.cmd --prefix frontend run build")
    server = uvicorn.Server(uvicorn.Config("app.review:create_review_app", factory=True,
        host="127.0.0.1", port=8000, access_log=True))

    STOP_FILE.parent.mkdir(exist_ok=True)
    STOP_FILE.unlink(missing_ok=True)

    def watch_stop():
        while not server.should_exit:
            if STOP_FILE.is_file():
                STOP_FILE.unlink(missing_ok=True)
                server.should_exit = True
                return
            time.sleep(0.5)

    def check_startup():
        while not server.started and not server.should_exit:
            time.sleep(0.1)
        if server.started:
            try:
                probe()
            except Exception as exc:
                print(f"Self-check failed: {exc}", flush=True)
                return
            print("READY - keep this window open during evaluation. Ctrl+C to stop.", flush=True)
            if args.open:
                webbrowser.open(BASE)
    threading.Thread(target=check_startup, daemon=True).start()
    threading.Thread(target=watch_stop, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
