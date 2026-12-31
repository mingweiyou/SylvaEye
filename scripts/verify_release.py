"""Verify the exact release files and cross-check the two external observations offline."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def verify_probe(report):
    rows = report["records"]
    path = "/api/v1/patrol/plan"
    pair = [r for r in rows if r["path"] == path and r["method"] in {"GET", "POST"}]
    if len(pair) != 2:
        raise ValueError("Expected exactly one planning pair")
    get, post = pair
    elapsed = (datetime.fromisoformat(post["time"]) - datetime.fromisoformat(get["time"])).total_seconds()
    if not (get["source"] == post["source"] == "外部页面" and get["group"] and get["group"] == post["group"]
            and get["seq"] < post["seq"] and 0 <= elapsed < 30 and get["method"] == "GET"
            and get["status"] == 200 and get["rows"] > 0 and get["request_body"] is None
            and post["method"] == "POST" and post["request_body"] == {} and post["status"] == 422
            and post["code"] == "VALIDATION_ERROR" and post["empty_object"] is True):
        raise ValueError("Inconsistent external probe")
    if f"GET {path} → HTTP 200 ({get['rows']} 条记录)" not in report["result"] or "破坏性 POST {} → HTTP 422" not in report["result"]:
        raise ValueError("Results disagree")
    return elapsed


def main():
    inventory = json.loads((ROOT / "验证记录/files.json").read_text(encoding="utf-8"))
    for name, digest in inventory["sha256"].items():
        file = (ROOT / name).resolve()
        if not file.is_relative_to(ROOT) or not file.is_file() or sha256(file.read_bytes()).hexdigest() != digest:
            raise ValueError("Release mismatch " + name)
    elapsed = verify_probe(json.loads((ROOT / "spec/course-check.json").read_text(encoding="utf-8-sig")))
    print(inventory["version"], len(inventory["sha256"]), "files match, external request interval", elapsed, "s")


if __name__ == "__main__":
    main()
