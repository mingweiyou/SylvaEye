"""Export named test outcomes and measured fault/replay evidence from local runners."""
import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path


def junit(path):
    root = ET.parse(path).getroot()
    cases = list(root.iter("testcase"))
    if not cases or any(root.find(".//" + tag) is not None for tag in ("skipped", "error", "failure")):
        raise ValueError(f"Check unsuccessful or incomplete report {path}")
    report = root if "tests" in root.attrib else root[0]
    if int(report.attrib["tests"]) != len(cases) or any(int(report.get(k, "0")) for k in ("skipped","errors","failures")):
        raise ValueError(f"JUnit count mismatch {path}")
    return root, dict(timestamp=root[0].attrib["timestamp"], passed=len(cases), errors=0, failures=0,
                      skipped=0, tests=[dict(group=t.attrib["classname"],test=t.attrib["name"],
                                            seconds=float(t.get("time","0"))) for t in cases])


def main():
    backend, pytest = junit(".pytest_cache/agent_final.xml")
    _, playwright = junit("frontend/test-results/e2e-results.xml")
    vitest = json.loads(Path("frontend/vitest-results.json").read_text(encoding="utf8"))
    items = [dict(group=Path(r["name"]).name,test=t["fullName"],status=t["status"])
             for r in vitest["testResults"] for t in r["assertionResults"]]
    if not items or len(items) != vitest["numPassedTests"] or not all(t["status"]=="passed" for t in items):
        raise ValueError("Check Vitest report")
    reports = dict(pytest=pytest, playwright=playwright,
                   vitest=dict(startTime=vitest["startTime"],passed=len(items),tests=items))
    evidence = {"run":pytest["timestamp"],"description":"故障注入使用隔离测试数据和模拟传输。online 表示测试适配器返回成功。", "fallback":[], "guard":[], "missing":[]}
    for prop in backend.iter("property"):
        name = prop.get("name")
        if name in {"fallback","missing","guard"}:
            evidence[name].append(json.loads(prop.attrib["value"]))
        elif name in {"outage","stream","repository","risk_adjustment"}:
            evidence[name] = json.loads(prop.attrib["value"])
    matrix = {(row["source"], row["fault"]) for row in evidence["fallback"]}
    if len(matrix) != 12 or len(evidence["guard"])!=6 or len(evidence["missing"])!=4 or not all(k in evidence for k in ("outage","stream","repository")):
        raise ValueError("Missing fallback or SSE evidence")
    for name, payload in (("test-results",reports), ("runtime-cases",evidence)):
        Path("spec", name+".json").write_text(json.dumps(payload, ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    out = Path("复评截图")
    out.mkdir(exist_ok=True)
    for src,dst in (("terrain","01-三维地形"),("alert","02-双机巡检"),("03-fire","03-火情研判"),("04-audit","04-指挥审计")):
        shutil.copyfile(Path("frontend/test-results",src+".png"),out/(dst+".png"))
    cases = Path("验证记录", "界面故障注入")
    cases.mkdir(parents=True, exist_ok=True)
    for key in ("weather", "dem", "firms", "osm", "timeout"):
        shutil.copyfile(Path("frontend/test-results", f"injected-{key}.png"), cases / f"{key}.png")
    for key in ("risk-editor", "risk-flight", "risk-overlay", "fixed-height", "agent-settings", "agent-desk", "agent-review"):
        shutil.copyfile(Path("frontend/test-results", key+".png"), Path("验证记录", key+".png"))
    print({k:v["passed"] for k,v in reports.items()},len(matrix),evidence["outage"]["telemetry"])


if __name__ == "__main__":
    main()
