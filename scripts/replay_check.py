"""Reproduce the real HTTP SSE disconnect and cursor boundary in an isolated server."""
import gc
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
from datetime import UTC, datetime

import httpx
import uvicorn


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def events(client, path, cursor=0, cut=0):
    frames = []
    with client.stream("GET", path, params={"pace_ms":40 if cut else 0},
                       headers={"Last-Event-ID":str(cursor)}) as response:
        require(response.status_code==200, "SSE request did not start")
        block = {}
        for line in response.iter_lines():
            if line:
                key, _, value = line.partition(": ")
                block[key] = value
            elif block:
                data = json.loads(block["data"])
                require(data["simulated"] is True, "Missing simulation flag")
                if block["event"] != "ping":
                    require(int(block["id"])==data["event_id"], "Cursor mismatch")
                    frames.append((block["event"], data))
                    if len(frames)==cut:
                        break
                block = {}
    return frames


def measure(client):
    scope = dict(sector_id="liangshan_4km",snapshot_id="liangshan_4km_20261216")
    task = client.post("/api/v1/patrol/plan",json=dict(scope, mission_mode="wildfire", agl_m=100,
                       uav_count=2, enable_relay=True, thermal_case="smoke")).raise_for_status().json()
    mid = task["mission_id"]
    path = "/api/v1/sim/stream/" + mid
    def mission():
        overview = client.get("/api/v1/console/overview",params=scope).raise_for_status().json()
        return next(row for row in overview["missions"] if row["mission_id"]==mid)
    first = events(client,path,cut=5)
    require(len(first)==5 and mission()["status"]=="SIMULATING","Did not pause in progress")
    cursor = first[-1][1]["event_id"]
    rest = events(client,path,cursor)
    combined = first+rest
    ids = [f["event_id"] for _, f in combined]
    require(ids == list(range(1,len(combined)+1)), "Gap or duplicate")
    require(all(f["mission_id"]==mid for _, f in combined), "Wrong mission")
    actual = [(f["uav_id"], f["sequence"], f["position"]) for t,f in combined if t=="telemetry"]
    expected = [(f["uav_id"], f["sequence"], f["xyz"]) for f in sorted(task["telemetry"],key=lambda r:(r["sequence"],r["uav_id"]))]
    require(actual==expected, "Restored positions differ")
    kinds = [t for t,_ in combined]
    require(kinds.count("incident")==1 and kinds.count("complete")==1 and kinds[-1]=="complete","Wrong terminal sequence")
    require(events(client,path,ids[-2])==combined[-1:], "Lost final frame cannot be replayed")
    ack = client.get(path, headers={"Last-Event-ID":str(ids[-1])})
    require(ack.status_code==204 and not ack.content,"Final frame repeated after acknowledgement")
    phases = [e["state"] for e in mission()["metrics"]["workflow"]]
    require(phases.count("COMPLETED")==1 and phases[-1]=="COMPLETED","Completion was not idempotent")
    return dict(checked_at=datetime.now(UTC).isoformat(), transport="HTTP over loopback, disposable SQLite",
                snapshot=scope["snapshot_id"], mission=mid, simulated=True, connections=[
                    {"read_through":cursor,"interrupted":True},{"last_event_id":cursor,
                    "first_resumed_id":rest[0][1]["event_id"],"last_id":ids[-1]}],
                exact_waypoints=len(actual), aircraft=len({r[0] for r in actual}),
                incident=kinds.count("incident"), complete=kinds.count("complete"), redelivered_id=ids[-1],
                after_ack=ack.status_code, states=phases)


def main():
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        # Set before importing the application in this dedicated CLI process.
        os.environ["DATABASE_URL"]="sqlite:///"+str(Path(tmp)/"replay.db")
        sock.bind(("127.0.0.1",0))
        base="http://127.0.0.1:"+str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config("app.review:create_review_app",factory=True,
                                               log_level="error",access_log=False))
        worker=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        worker.start()
        try:
            for _ in range(200):
                if server.started or not worker.is_alive():
                    break
                time.sleep(.05)
            require(server.started,"Local service startup failed")
            with httpx.Client(base_url=base,timeout=15,trust_env=False) as client:
                result=measure(client)
        finally:
            server.should_exit=True
            worker.join(timeout=8)
            gc.collect()
    text=json.dumps(result,indent=2,ensure_ascii=False)
    Path("spec/replay-check.json").write_text(text+"\n",encoding="utf8")
    print(text)


if __name__=="__main__":
    main()
