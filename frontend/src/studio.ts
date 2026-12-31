import {reportHtml,downloadReport} from "./incidentReport";
import {bindAgentDesk, deskMarkup, reasonText, paramText} from "./agentDesk";
import { fixedCard, isFixedLimit, type FixedLimit } from "./fixedComparison";
import {openRiskEditor} from "./riskEditor";
import type {RiskView} from "./api";
import {describeSource, ingestBlock, sources, type Source} from "./sourceStatus";
import {mountRegionalWeather} from "./regionalWeather";
import { drawProfile, measureRoute, weakest, type FlightRoute, type RouteView, type Sample } from "./routeProfile";
import "./studio.css";
import { openLinkDemo, linkSummary } from "./linkDemo";
import { blind as directBlocked, routeLinks, type LinkOverlay } from "./routeLinks";
import {planningPath, reviewProgress, type VisitLog} from "./probe";
import {openVisualReview} from "./visualReview";
import {bindAdministration} from "./admin";
import type {WorkflowEvent, ResourceReview} from "./api";
import {coverageMarkup, coverageSummary, fleetLabel, type CoverageMap, type CoverageStudy} from "./coverage";
import { drawMap } from "./atlas";
import { startTeachingStream, type StreamEvent } from "./stream";
import type {AblationResponse, SeasonComparison} from "./api";
import { fetchPlanningCatalog, fetchAgentExplanation } from "./api";
import type { TerrainFlightController } from "./demTerrain";
import { init, use } from "echarts/core";
import { LineChart, BarChart } from "echarts/charts";
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
use([
  LineChart,
  BarChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  CanvasRenderer,
]);
const $ = (id: string) => document.getElementById(id)!;
const val = (id: string) => ($(id) as HTMLInputElement).value;
const text = (id: string, value: unknown) =>
  ($(id).textContent = String(value));
const esc = (v: unknown) =>
  String(v ?? "—")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const num = (n: number, d = 1) => (Number.isFinite(n) ? n.toFixed(d) : "—");
const pct = (v: number) => (v == null ? "—" : num(v * 100) + "%");
const btn = (id: string, label: string) =>
  `<button id="${id}">${label}</button>`;
const input = (
  id: string,
  label: string,
  v: string,
  type = "text",
  args = "",
) =>
  `<label>${label}<input type="${type}" id="${id}" value="${v}" ${args}></label>`;
const select = (id: string, opts: string[][]) =>
  `<select id="${id}">${opts.map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>`;
let data: any,
  mission: any,
  incident: any,
  marks: any[] = [],
  stop: (() => void) | undefined,
  controller: TerrainFlightController | null = null;
let cursor: [number, number] = [0.5, 0.5],
  risk = false,
  view3 = false,
  probe: number[] | undefined;
let view: RouteView | undefined;
let study: CoverageStudy | undefined;
let overview: CoverageMap | undefined;
let showLinks = false;
let coverageRequest = 0;
let version = 0;
let fixedLimit: FixedLimit | undefined;
class ApiFailure extends Error {
  constructor(readonly status: number, readonly error?: {code: string; message: string; details?: unknown}) {
    super(`${status} · ${error?.code} ${error?.message} ${JSON.stringify(error?.details ?? {})}`);
  }
}
async function api(path: string, body?: unknown, method = "POST") {
  const r = await fetch(
    "/api/v1/" + path,
    body
      ? {
          method,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const result = await r.json();
  if (!r.ok) throw new ApiFailure(r.status, result.error);
  return result;
}
const scope = () => ({
  sector_id: val("sector"),
  snapshot_id: data.snapshot_id,
});
const query = () => new URLSearchParams(scope()).toString();
function action(id: string, fn: () => unknown) {
  $(id).onclick = async () => {
    text("error", "");
    const el = $(id) as HTMLButtonElement;
    el.disabled = true;
    try {
      await fn();
    } catch (e) {
      text("error", e);
    } finally {
      el.disabled = false;
      controls();
    }
  };
}
const labels = ["样区感知", "飞行规划", "火情研判", "指挥审计"];
$("app").innerHTML = `
<header><div class="logo"><svg viewBox="0 0 40 40"><path d="M20 3 4 29h32ZM20 17v20M9 20h22" fill="none" stroke="currentColor" stroke-width="3"/></svg>林翼智巡 <small>SylvaEye</small></div>
<nav aria-label="功能工作区">${labels.map((s, i) => btn("tab" + i, s)).join("")}</nav>
<div class="status"><i></i><span id="health">连接中</span>　教学仿真　<button id="diagnose">验收诊断</button></div></header>
<div class="bar"><select id="sector" aria-label="样区"></select>${select(
  "mode",
  [
    ["snapshot_only", "离线快照"],
    ["online_preferred", "优先在线"],
  ],
)}${btn("refresh", "载入样区")}<span id="stamp"></span><b id="badge"></b></div>
<dialog id="diagnostics"><form method="dialog"><button>关闭</button></form><h2>本机验收诊断</h2>
<p>课程 Step 4 · 端口 <b>8000</b>　指定测试接口路径</p>
<div class="probePath"><code>/api/v1/patrol/plan</code><button id="copyPath">复制路径</button></div>
<p id="publicPlans"></p>
<div class="probeSteps"><div>外部目录请求<b id="catalogCheck">等待 GET</b></div><div>空对象校验<b id="validationCheck">等待 POST</b></div></div>
<p id="externalResult" role="status"></p>
<p>点击「开始本轮记录」，再到课程网页发起探测。此处只统计到达本机的外部请求，无法确认平台评分。窗口打开时每 2 秒刷新。</p>
<button id="watchProbe" class="primary">开始本轮记录</button> <button id="readChecks">刷新记录</button> <button id="exportChecks" disabled>导出外部记录</button>
<div id="checks"></div></dialog>
<div role="alert" id="error"></div>
<main class="dashboard workspace-sensing">
<section class="map-panel">
<div class="mapSurface">
<div class="mapTitle"><div><small>01　/　TERRAIN</small><h2 id="region">样区地形</h2></div><div>${btn("heat", "火险叠加")}<button id="riskAdmin" disabled>高风险区管理</button>${btn("three", "3D 漫游")}</div></div>
<div class="mapStatus">
<div id="riskState" role="status"></div>
<div id="linkKey" role="status" hidden></div>
<button id="mapLinks" hidden aria-controls="terrain linkKey" aria-pressed="false">显示通信盲区</button>
</div>
<div id="terrain"></div>
<section id="replay" hidden>
<div class="replayBar"><strong id="stream"></strong><button id="again">重新回放</button></div>
<progress id="timeline" value="0" max="1" aria-label="仿真遥测进度"></progress>
<div id="instruments"></div></section>
<div class="mapCaption"><div class="legend">↑ 北　 <i></i> 低 → 高　<span>━</span> 林道　<b>●</b> 水系　🟠 热异常　 · 点击地形选点</div>
<div class="source-line"></div></div><div id="mapKey">航线按机编号分色 · 紫点中继 · 红点盲段 · 蓝点剖面位置<br>棕线原路 · 红线受阻 · 绿线绕行 · 蓝色水系仅表示地图要素</div>
</div>
<div class="mapDetails">
<div class="mapReadings">
<div id="stationInfo"></div><div id="point"></div>
</div>
<div class="sectorStats"><div id="stats" class="tiles"></div>
<div id="summary"></div></div>
<section id="routeBar" hidden>
${coverageMarkup}
<div class="routeActions" id="singleTools">
<select id="craft" aria-label="剖面机号"></select>
<div class="spanActions"><button id="prevSpan" aria-label="上一航段">‹</button><select id="segment" aria-label="航段或全程"></select><button id="nextSpan" aria-label="下一航段">›</button></div>

<button id="showGaps" aria-pressed="false">漏巡格</button>
<button id="blind" class="danger" hidden>定位盲点</button>
</div><div id="routeKey"></div>
<button id="linkDemo" aria-haspopup="dialog">通信盲区演示 <span></span> ›</button></section>
<section id="fireMap" hidden>
<div class="fireBar"><strong>蔓延包络</strong>
<button data-horizon="15">15 min</button><button data-horizon="30">30 min</button><button data-horizon="60">60 min</button>
<button id="routeHorizon">查看绕行路径</button></div><div id="fireLegend"></div></section>
<section id="track" hidden>
<div class="plotHeading"><strong id="profileName"></strong><button id="weakest"></button></div>
<div id="profilePlot"></div>
<div class="scrub"><span>航程</span><input type="range" id="distance" min="0" value="0" aria-label="沿航程查看采样点"><output id="km" for="distance"></output></div>
<div id="probe"></div></section>
<section id="analysis"><div id="context">教学仿真 · 不连接真实设备或消防资源</div>
<div id="chart"></div></section>
</div>
</section>
<aside>
<section id="pane0"><small>02　/　OVERVIEW</small><h2>样区概览</h2><p id="sourceHealth" role="status"></p><h3>数据来源与时间</h3><div id="sources"></div>
<p>简化 FWI 为教学火险等级（1–5），未采用标准 FWI。燃料因子 0.5 为统一实验假设，无实测植被分类。历史数据仅供回放。</p>
${btn("next", "开始规划　→")} ${btn("manage","资源与设备档案")}</section>
<section id="pane1" hidden><small>02　/　FLIGHT</small><h2>巡检任务</h2>
<div class="pair">${select("mission-mode", [
  ["wildfire", "防火巡检"],
  ["forest_health", "枯死木巡查"],
])}${select("planner", [
  ["uniform_single", "均匀扫描"],
  ["risk_weighted_multi", "风险加权"],
])}
${select("planner-uav-count", [
  ["1", "单机"],
  ["2", "双机"],
  ["3", "三机"],
])}${select("flight", [
  ["terrain_following", "DEM 仿地"],
  ["fixed_altitude", "定高对照"],
])}</div>
<label id="exerciseLabel">随航演练 ${select("exercise", [
  ["none", "只回放航线"], ["smoke", "模拟高温与烟羽"], ["rock", "模拟裸岩升温"], ["recheck", "模拟待复拍"],
])}</label>
<div id="exerciseOptions" hidden>
<label>告警位置 ${select("exercisePosition", [["random","随机航点"], ["preset","固定示范点"]])}</label>
<p>随机模式下，重新规划会换点，同一任务回放保留原位置。</p>
</div>
<div id="alertCard" hidden role="status"><strong>模拟热异常 · 航点回放</strong><p id="alertText"></p>${btn("assessAlert","定位并研判　→")}</div>
<p id="fixedHint" hidden>定高保持飞行海拔不变，地面起伏会改变离地高度。仅作对照，不创建任务。</p>
<label><span id="heightLabel">目标高度</span> <strong id="height">100 m</strong> <input id="agl" type="range" min="30" max="220" value="100" step="10"></label>
<label><input type="checkbox" id="relay" checked> 山脊中继校验</label>
<p id="flightLimit" class="scopeNote" hidden></p><div class="pair">${btn("plan", "规划巡护路线")}${btn("compare", "同快照 A/B 对比")}</div>
<div id="fixedResult" aria-live="polite"></div>
<details id="experiment"><summary>五组消融实验 · 单独比较机数、加权与中继</summary>
<p>沿用当前高度，统一采用 DEM 仿地防火巡检。只读试算不改变当前任务，能耗含中继悬停。</p>
${btn("ablate","运行五组并比较")}<div id="trials"></div></details>
<div id="studyPanel">${btn("study", "对照四档高度与中继效果")}<div id="studyResults"></div></div>
<p>AGL 40–180 m，每机保留 120 Wh。LOS 余量已扣除 15 m 净空。高度试算不会替换已有任务。</p><div id="firstOnly"></div><div id="flowState" aria-live="polite"></div><div id="result">暂无路线规划结果</div><div id="relayInfo"></div><div id="gaps"></div><div id="ab"></div>
<details id="forest"><summary>枯死木 · 跨季人工标注</summary><p>选择地图位置，填写季次和可见证据。仅供疑似异常复核。</p>
${input("season", "季次", "", "month")}${input("evidence", "证据描述", "")}${select(
  "severity",
  [
    ["low", "轻微"],
    ["medium", "中等"],
    ["high", "明显"],
    ["critical", "待优先复核"],
  ],
)}
${input("uncertainty", "不确定度 0–1", "0.5", "number", 'step="0.1" min="0" max="1"')}
${btn("mark", "保存标注")}${btn("list", "读取记录")}${btn("geo", "GeoJSON")}${btn("csv", "CSV")}${input("reviewer","核验人（模拟身份）","")}<p>紫色标记为待查或保留的疑点，按优先级安排复访。同一网格合并，排除的标注保留历史。仅用于人工筛查。</p><div id="changes"></div><div id="seasons"></div><div id="marks"></div></details></section>
<section id="pane2" hidden><small>02　/　INCIDENT</small><h2>火情研判</h2>
<div id="flightEvidence" class="scopeNote" hidden><div id="flightSignal"></div>
${btn("useSignal","按随航遥测生成报告")}</div>
<div class="signalPair"><div>红外 · 温升<strong id="temp">ΔT 185 °C</strong></div>
<div>可见光 · 烟羽置信度<strong id="smokeRead">0.91</strong></div></div>
<p id="ruleScope" class="scopeNote">双光模拟遥测 · 未接入传感器。可从防火巡检载入随航告警，也可点选地图或随机换点。随机选点沿用下方双光参数，生成独立的手动演练报告。</p>
<div class="scenarioRow"><label for="case">手动演练 / 预设情景</label>
${select("case", [
  ["185,.91", "演练 · 初起明火"],
  ["19,.04", "演练 · 夏季裸岩"],
  ["52,.42", "演练 · 待复拍"],
  ["92,.06", "演练 · 高温反光面"],
  ["92,0.81", "随航 · 高温与烟羽"], ["31,0.12", "随航 · 裸岩"], ["54,0.36", "随航 · 待复拍"],
])}</div>
<div class="pair">${input("delta", "温升 °C", "185", "number")}${input("smoke", "烟羽置信度", "0.91", "number", 'step=".01"')}</div>
<div class="assessmentActions">${btn("assess", "按快照评估 · 生成报告")} ${btn("randomFire","随机选点并研判")} ${btn("manageFire","消防资源")}</div><div id="fireInputNote"></div>
<div id="visualGate" hidden><b>尚未确认明火 · 需人工核对影像</b>
<p>双指标结果仅供初筛。请查看对应画面，确认明火、排除明火或登记待补拍。</p>
${btn("openVisual","进入人工影像确认")}</div>
<div id="reportActions" hidden>${btn("downloadFire","导出图文报告")} ${btn("locateRoute","地图查看方案")}</div>
<div id="verdict" aria-live="polite"></div>
<div class="fireBar">${select("minute", [
  ["15", "15 分钟火线"],["30", "30 分钟火线"],["60", "60 分钟火线"],
])}<span id="area"></span></div>
${btn("review", "查看人工复核　→")}
<hr> ${btn("triage", "单红外与双指标对照")}
<div id="samples"></div><p>报备烧除仅在对照案例里演示，不接受用户填写的编号作为已核验证据。</p>
<details><summary>独立风坡实验 · 不可审批</summary>
${input("wind", "风速 m/s", "6", "number", 'step=".5"')}${input("slope", "坡度 °", "20", "number")}
${select("direction", [
  ["225", "西南风"],
  ["315", "西北风"],
  ["90", "东风"],
])} ${btn("preview", "推演实验参数")}</details>
</section>
<section id="pane3" hidden><small>02　/　REVIEW</small><h2>指挥复核</h2>
${deskMarkup}
<p id="answer"></p><details id="toolbox"><summary>本机 MCP · 只读交叉核验</summary>
<p>沿用巡检页的高度、机数和当前样区。独立进程试算防火加权、仿地与中继，再对照教学样例。不会创建任务或批准工单。</p>
${btn("mcp","运行三项核验")}<div id="mcpResult"></div></details><div class="agentHeading"><h3>人工审批与事件审计</h3><button id="explain">解释本次事件</button></div><div id="ticket">暂无待复核工单</div><div id="evidenceReview"></div>
${input("actor", "操作者（未认证模拟身份）", "")}${input("reason", "决定理由", "")}
<label><input type="checkbox" id="confirmed"> 已核对证据、林道、资源及风险，模拟审批不含至火源点的地形推演段</label>
<div class="pair">${btn("approve", "人工批准")}${btn("reject", "拒绝")}</div>
${input("lookup", "事件编号", "")}${btn("audit", "查询并验签")}<div id="history"></div><details id="archive"><summary>本快照历史任务与工单</summary><div id="records"></div></details></section>
</aside>
</main>`;
const desk = bindAgentDesk({api, scope:()=>data?scope():null, position:coordinates,
  missionId:()=>mission?.preview_only ? undefined : mission?.mission_id});
const chart = init($("chart"));
new ResizeObserver(() => chart.resize()).observe($("chart"));
let resourcesChanged = false;
bindAdministration((counts)=>{
  if (!incident?.incident_id || incident.state!=="ASSESSED" || !incident.routing.response_plan?.required) return;
  const saved=incident.routing.resource_review?.resources;
  if (saved && saved.vehicles===counts.vehicles && saved.personnel===counts.personnel && saved.equipment===counts.equipment) return;
  resourcesChanged=true;
  const note="资源已更新，原报告仍沿用研判时的登记值。请重新生成报告后复核。";
  text("fireInputNote",note);
  text("evidenceReview",note);
  ($("confirmed") as HTMLInputElement).checked=false;
  controls();
});
const states:Record<string,string> = {
  SNAPSHOT_READY:"快照就绪", PLAN_PENDING:"计算方案", PLANNED:"已规划",
  SIMULATING:"仿真回放中", COMPLETED:"回放完成", LOS_DEGRADED:"通视受阻",
  RELAY_RECOMMENDED:"需复核中继", INCIDENT_PENDING_REVIEW:"待研判", ASSESSING:"研判中",
  ASSESSMENT_COMPLETE:"研判完成", DISPATCH_PENDING:"提交人工决定", APPROVED:"模拟批准",
  REJECTED:"人工拒绝", AUDIT_RECORDED:"审计已记录", UNAVAILABLE:"不可用"
};
function progressText(items?:WorkflowEvent[]) {
  return items?.map(e=>states[e.state]??e.state).join(" → ")??"";
}
function reviewResources(review?:ResourceReview) {
  const c = review?.resources;
  return c ? "研判时的模拟资源 · 车辆 " + c.vehicles + " / 人员 " + c.personnel +
      " / 装备 " + c.equipment + " · 未核验、未调度" : "未登记教学资源 · 不代表现场可用情况";
}
let retryMission:string|undefined;

action("copyPath", async () => {
  try { await navigator.clipboard.writeText(planningPath); text("copyPath","已复制"); }
  catch { text("copyPath","请手动复制"); }
});
const logDialog = $("diagnostics") as HTMLDialogElement;
let since=0, startStamp="", logTimer=0, logRequest=0;
let observed:VisitLog|undefined;
const exportChecks=$("exportChecks") as HTMLButtonElement;
async function refreshLog(reset=false) {
  const current=++logRequest;
  try {
    const response=await fetch("/review/status",{cache:"no-store"});
    if (!response.ok) throw Error();
    const log:VisitLog=await response.json();
    if (current!==logRequest || !logDialog.open) return;
    if (log.started!==startStamp) {since=0;startStamp=log.started;}
    if (reset) since=log.records.at(-1)?.seq??0;
    const progress=reviewProgress(log,since);
    observed={...log,records:progress.external};
    exportChecks.disabled=!progress.external.length;
    text("externalResult",progress.message);
    $("externalResult").classList.toggle("matched",progress.complete);
    text("catalogCheck",progress.count ? "200 · "+progress.count+" 条" : "等待 GET");
    text("validationCheck",progress.rejected ? "422 · 缺少必填项" : "等待 POST");
    $("checks").innerHTML = "<p>进程 "+esc(log.pid)+" · 启动 "+esc(new Date(log.started).toLocaleString())+"</p>"+
      log.records.filter(r=>r.seq>since).reverse().map(r=>
        "<div>"+esc(new Date(r.time).toLocaleTimeString())+"　"+esc(r.source)+"　<b>"+esc(r.status)+
        "</b>　"+esc(r.method)+" "+esc(r.path)+(r.rows!==undefined?" · "+esc(r.rows)+" 条":"")+"</div>").join("");
  } catch {
    if (current!==logRequest) return;
    observed=undefined; exportChecks.disabled=true;
    text("catalogCheck","无法读取"); text("validationCheck","无法读取");
    $("externalResult").classList.remove("matched");
    text("externalResult","请通过 start_review.bat 在 127.0.0.1:8000 打开诊断。");
    text("checks","");
  }
}
action("diagnose",async()=>{
  logDialog.showModal();
  text("copyPath","复制路径");
  await refreshLog();
  if(!logDialog.open)return;
  clearInterval(logTimer);
  logTimer=window.setInterval(()=>void refreshLog(),2000);
  try {
    const plans = await fetchPlanningCatalog();
    text("publicPlans",plans.length ? "公开规划快照 · "+plans.map(p=>p.name).join(" / ") : "未找到有效的公开规划快照");
  } catch { text("publicPlans","规划目录读取失败，请核对后端版本。"); }
});
logDialog.addEventListener("close",()=>{clearInterval(logTimer);logRequest++;});
action("readChecks",()=>refreshLog());
action("watchProbe",()=>refreshLog(true));
exportChecks.onclick=()=>{
  if(!observed?.records.length)return;
  const link=document.createElement("a");
  link.download="SylvaEye-external-requests.json";
  const payload={...observed, exported_at:new Date().toISOString(),note:"本机收到的外部请求，来源按请求头归类，不能认证网站身份或评分。"};
  link.href=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:"application/json"}));
  link.click(); setTimeout(()=>URL.revokeObjectURL(link.href),1000);
};
action("mcp", async () => {
  const seq = version;
  text("mcpResult","正在调用本机工具…");
  try {
    const args = {...scope(), agl_m:+val("agl"), uav_count:+val("planner-uav-count")};
    const r = await api("agent/mcp-study", args);
    if (seq !== version) { text("mcpResult","参数已变化，请重新核验"); return; }
    const m = r.plan_patrol.metrics, t = r.compare_triage;
    $("mcpResult").innerHTML = "<p>stdio · " + esc(r.protocol) + " · " + esc(r.query_sector.snapshot_id) +
      "</p><p>query_sector　起伏 " + num(r.query_sector.relief_m) + " m · 简化火险 " + esc(r.query_sector.fwi_level) +
      " 级</p><p>plan_patrol　" + args.uav_count + " 机 / " + args.agl_m + " m · " +
      (m.usable ? "仿真可用" : "不可用") + " · 高危覆盖 " + pct(m.high_risk_coverage) + " · 最低余电 " + num(m.min_remaining_wh) +
      " Wh</p><p>compare_triage　" + t.samples.length + " 例教学对照，单红外误报 " + esc(t.thermal.false_alarms) +
      " → 双指标 " + esc(t.dual.false_alarms) + "，需复核 " + esc(t.dual.review) + " 例</p>";
  } catch (e) { text("mcpResult", e); }
});
function tab(i: number) {
  labels.forEach((_, j) => {
    $("pane" + j).hidden = i !== j;
    $("tab" + j).classList.toggle("active", i === j);
  });
  document.querySelector("main")!.className =
    "dashboard workspace-" + ["sensing", "flight", "fire", "audit"][i];
  document.querySelector("aside")!.scrollTop = 0;
  document.querySelector(".mapDetails")!.scrollTop = 0;
  chart.resize();
}
labels.forEach((_, i) => action("tab" + i, () => tab(i)));
action("next", () => tab(1));
action("review", () => tab(3));
function coordinates(): [number, number] {
  const b = data.dem_bounds;
  return [
    b.west + cursor[0] * (b.east - b.west),
    b.north - cursor[1] * (b.north - b.south),
  ];
}
const webGL = !!document.createElement("canvas").getContext("webgl2");
function updateLinkControls(links?: LinkOverlay) {
  const toggle = $("mapLinks");
  toggle.hidden = !links;
  $("linkDemo").hidden = !links || !!overview;
  const active = !!links && showLinks;
  toggle.setAttribute("aria-pressed", String(active));
  text("mapLinks", active ? "隐藏通信盲区" : "显示通信盲区");
  $("linkKey").hidden = !active;
  text("linkKey", active ? "红线直连受阻 " + links.blocked + " 点 · 中继恢复 " + links.restored + " 点" +
    (links.relays.length ? " · 紫色中继点 " + links.relays.length + " 处" : " · 无可显示的中继点") : "");
}
$("mapLinks").onclick = () => {
  showLinks = !showLinks;
  map();
};
function map() {
  view3 = false;
  controller?.dispose();
  controller = null;
  const el = $("terrain");
  text("three", overview && !incident ? "首轮 3D 漫游" : "3D 漫游");
  el.innerHTML = "";
  if (!data?.dem_values?.length) {
    updateLinkControls();
    el.textContent = "无可用 DEM";
    return;
  }
  const grid = data.dem_values,
    r = Math.round(cursor[1] * (grid.length - 1)),
    c = Math.round(cursor[0] * (grid[0].length - 1));
  const coordinatesLabel = document.createElement("strong");
  coordinatesLabel.textContent = coordinates()
      .map((n) => num(n, 5))
      .join(" / ");
  $("point").replaceChildren(coordinatesLabel,
      "海拔 " +
      num(grid[r][c]) +
      " m　坡度 " +
      num(data.terrain?.slope_deg?.[r]?.[c]) +
      "°　风险 " +
      (riskUnavailable() ? "不可判定" : num(data.risk_grid?.[r]?.[c], 3) +
        (data.risk_layer?.cells.some((cell:{row:number;col:number})=>cell.row===r&&cell.col===c)
          ? "（人工优先级 · 原始风险 "+num(data.base_risk_grid[r][c],3)+"）" : "")),
  );
  const cv = document.createElement("canvas");
  if (!webGL) {
    cv.className = "terrain-canvas-fallback";
    cv.setAttribute("aria-label", "Canvas 2D 地形");
    el.innerHTML =
      '<small class="map-fallback-note">已回退到 2D 态势图</small>';
  }
  const stage = document.createElement("div");
  stage.className = "mapStage";
  stage.append(cv);
  el.append(stage);
  for (const frame of frames.values()) drawAircraft(frame);
  const links = view && mission && !incident ? routeLinks(mission,view,overview) : undefined;
  updateLinkControls(links);
  drawMap(
    cv,
    data,
    mission,
    incident,
    cursor,
    risk,
    val("minute"),
    view,
    marks.filter(m => m.annotation_status !== "rejected"),
    overview,
    showLinks ? links : undefined,
  );
  placeProbe();
  if (fixedLimit && !incident) {
    const spacing = data.source_metadata.manifest.grid_spacing_m;
    const pin = document.createElement("div");
    pin.id = "fixedPin";
    const left = 100 * fixedLimit.x / ((grid[0].length - 1) * spacing);
    const top = 100 * fixedLimit.y / ((grid.length - 1) * spacing);
    pin.style.left = left + "%";
    pin.style.top = top + "%";
    pin.style.setProperty("--shift", left < 25 ? "0%" : left > 75 ? "-100%" : "-50%");
    pin.classList.toggle("below", top < 20);
    pin.setAttribute("role", "img");
    pin.dataset.label = "离地 " + num(fixedLimit.agl_m, 2) + " m";
    pin.setAttribute("aria-label", "定高越界采样点 · " + pin.dataset.label);
    stage.append(pin);
  }
  $("routeBar").hidden = !view || !!incident;
  $("track").hidden = !view || !!incident || !!overview;
  const station=data.station;
  $("stationInfo").replaceChildren();
  if (station) {
    const stationTitle = document.createElement("strong");
    stationTitle.textContent = "巡护基站 · 起降与扑救共用";
    $("stationInfo").append(stationTitle,
      station.location.map((v:number)=>num(v,5)).join(", ")+"　海拔 "+num(station.xyz[2],0)+" m");
  }
  const route = incident?.routing;
  const hasSpread = !!incident?.spread?.spread;
  $("fireMap").hidden = !hasSpread;
  const routeVisible = !!route?.route && +val("minute") <= (route.screen_minutes ?? 30);
  $("routeHorizon").hidden = !route?.route;
  text("routeHorizon", "查看 "+(route?.screen_minutes??30)+" min 路径");
  for (const b of document.querySelectorAll<HTMLButtonElement>("[data-horizon]"))
    b.setAttribute("aria-pressed",String(b.dataset.horizon===val("minute")));
  const legend = !hasSpread ? "" : (incident.spread.hypothetical ? "假设起火对照 · 不生成处置路线" :
    "橙色为 "+val("minute")+" min 包络 · "+(routeVisible ?
     "按 "+(route.screen_minutes??30)+" min 筛路。棕线原路，红线受阻，绿线为候选林道，深蓝虚线接入基站。"+
     (route.fire_path?"紫色虚线推演至火源点，进入包络，不可通行。模拟全程 "+num(route.fire_path.properties.total_m,0)+" m。":"")+(route.water_point?"蓝点为候选水源，蓝虚线为邻近道路。":"") :
      route.route ? "超出路径筛选时段，已隐藏候选路线。":"无可用路径。"+(route.warnings?.filter((w:string)=>/[一-龥]/.test(w)).join(" ")??""))+ (route?.status==="BLOCKED_FLIGHT_SAFETY"?" 仅供分析，审批受阻。":""));
  text("fireLegend",legend);
  text("mapKey", legend);
  cv.onclick = (e) => {
    if (incident) clearEvent();
    const b = cv.getBoundingClientRect();
    cursor = [(e.clientX - b.left) / b.width, (e.clientY - b.top) / b.height];
    map();
  };
}
const frames = new Map<string, StreamEvent>();
function drawAircraft(frame: StreamEvent) {
  if (overview || incident) return;
  const position = frame.position as number[];
  const craft = String(frame.uav_id);
  const routeIndex = mission.routes.findIndex((r: any) => r.uav_id === craft);
  if (routeIndex < 0 || !Array.isArray(position)) return;
  const spacing = data.source_metadata.manifest.grid_spacing_m;
  const x = position[0] / ((data.dem_values[0].length - 1) * spacing);
  const y = position[1] / ((data.dem_values.length - 1) * spacing);
  if (controller && routeIndex === +val("craft")) {
    controller.setState({
      mode: "idle", routeIndex, agl: Number(frame.agl_m), speed: 0, keys: [],
      progress: 0, xRatio: x - 0.5, zRatio: y - 0.5,
    });
    return;
  }
  const stage = document.querySelector(".mapStage");
  if (!stage || incident) return;
  let dot = document.getElementById("aircraft" + routeIndex);
  if (!dot) {
    dot = document.createElement("span");
    dot.id = "aircraft" + routeIndex;
    dot.className = "aircraft";
    dot.textContent = String(routeIndex + 1);
    stage.append(dot);
  }
  dot.hidden = Boolean(view && !view.fleet && view.craft !== routeIndex);
  dot.style.left = x * 100 + "%";
  dot.style.top = y * 100 + "%";
  dot.dataset.sequence = String(frame.sequence);
}
let alertFrame: StreamEvent | undefined;
function locate([lon,lat]:number[]) {
  const b = data.dem_bounds;
  cursor = [(lon-b.west)/(b.east-b.west), (b.north-lat)/(b.north-b.south)];
  clearEvent();
  map();
}
function showSignal(e?:StreamEvent) {
  $("flightEvidence").hidden=!e;
  text("flightSignal",e?"随航告警 · "+e.uav_id+" · 温升 "+e.delta_t_c+" °C · 烟羽 "+e.smoke_conf:"");
}
async function assessSignal() {
  const e = alertFrame;
  if (!e?.location || e.mission_id !== mission?.mission_id) throw Error("请重新载入本次回放");
  locate(e.location);
  ($("case") as HTMLSelectElement).value = e.delta_t_c + "," + e.smoke_conf;
  ($("delta") as HTMLInputElement).value = String(e.delta_t_c);
  ($("smoke") as HTMLInputElement).value = String(e.smoke_conf);
  text("temp","ΔT " + e.delta_t_c + " °C");
  text("smokeRead",num(e.smoke_conf!,2));
  tab(2);
  await evaluate(false,undefined,e);
}
action("assessAlert",assessSignal);
action("useSignal",assessSignal);
$("manageFire").onclick=()=>$("manage").click();
function replay() {
  alertFrame = undefined;
  showSignal();
  $("alertCard").hidden = true;
  stop?.();
  frames.clear();
  document.querySelectorAll(".aircraft").forEach(el => el.remove());
  $("replay").hidden = false;
  text("instruments", "");
  const progress = $("timeline") as HTMLProgressElement;
  progress.value = 0;
  progress.max = mission.telemetry.length + (mission.metrics.exercise ? 1 : 0) || 1;
  let finished = false;
  stop = startTeachingStream(
    (e) => {
      if (e.type === "complete") {
        finished = true;
        if (($("archive") as HTMLDetailsElement).open) $("archive").dispatchEvent(new Event("toggle"));
        text("stream", "回放完成 · " + progress.value + " / " + progress.max);
        return;
      }
      if (e.type === "incident" && e.simulated && e.location && e.mission_id === mission.mission_id) {
        alertFrame = e;
        showSignal(e);
        progress.value = e.event_id!;
        $("alertCard").hidden = false;
        text("alertText", e.uav_id + " · ΔT " + e.delta_t_c + " °C · 烟羽 " + e.smoke_conf +
          " · " + e.location.map(x => num(x,5)).join(", ") + "。预设教学参数，待人工研判。");
        return;
      }
      if (e.type !== "telemetry") {
        text("stream", e.message ?? "回放异常");
        return;
      }
      frames.set(String(e.uav_id), e);
      drawAircraft(e);
      progress.value = e.event_id!;
      $("instruments").innerHTML = [...frames.values()].map(f =>
        '<div><b>' + esc(f.uav_id) + '</b>　余电 ' + num(Number(f.battery_wh)) +
        ' Wh　海拔 ' + num(Number(f.z_uav_m)) + ' / 地面 ' + num(Number(f.dem_z_m)) + ' m　AGL ' + num(Number(f.agl_m)) + ' m　LOS 余量 ' + num(Number(f.los_margin_m)) + ' m</div>'
      ).join("");
    },
    ({ status, lastSequence, retries }) => {
      $("replay").dataset.retries = String(retries ?? 0);
      if (finished || status === "disconnected") return;
      const tag = status === "connecting" ? (retries ? "断线重连中" : "连接中") : "多机仿真回放";
      text("stream", tag + " · " + lastSequence + " / " + progress.max + (retries ? "　重连 " + retries + " 次" : ""));
    },
    "/api/v1/sim/stream/" + encodeURIComponent(mission.mission_id) + "?pace_ms=55",
    {missionId:mission.mission_id, total:progress.max},
  );
}
$("again").onclick = replay;

function tiles(values: Record<string, string>) {
  return Object.entries(values)
    .map(([k, v]) => `<div>${k}<strong>${esc(v)}</strong></div>`)
    .join("");
}
function riskUnavailable() {
  return describeSource("firms", data?.source_freshness?.firms, data?.source_metadata?.manifest?.files?.firms?.status).missing;
}
function updateLimits() {
  const unavailable = riskUnavailable();
  const weighted = val("planner")==="risk_weighted_multi";
  ($("plan") as HTMLButtonElement).disabled = !data || (unavailable && weighted);
  for (const id of ["study","compare","ablate","heat"])
    ($(id) as HTMLButtonElement).disabled = !data || unavailable;
  $("flightLimit").hidden = !data || !unavailable;
  text("flightLimit","FIRMS 缺失，热异常不可判定。可选均匀扫描，暂停风险加权、火险叠加与对比实验。");
}
function controls() {
  const ticket = incident?.state==="ASSESSED" && incident?.incident_id;
  text("approve", incident?.routing?.response_plan?.route_review_only && ticket ? "仅批准模拟林道" : "人工批准");
  ($("approve") as HTMLButtonElement).disabled =
    !ticket || resourcesChanged ||
    !incident.routing.confirmation_token ||
    !($("confirmed") as HTMLInputElement).checked;
  ($("reject") as HTMLButtonElement).disabled =
    !ticket || incident?.triage?.verdict !== "CONFIRMED_WILDFIRE";
}
$("confirmed").onchange = controls;
let reportRevision=0;
function clearEvent() {
  resourcesChanged=false;
  ++reportRevision;
  $("reportActions").hidden=true;
  $("visualGate").hidden=true;
  ($("review") as HTMLButtonElement).hidden=false;
  document.querySelector<HTMLDialogElement>("#visualReview[open]")?.close();
  text("fireInputNote","");
  incident = null;
  $("callSummary").hidden = true;
  $("callSummary").replaceChildren();
  ($("confirmed") as HTMLInputElement).checked = false;
  for (const k of [
    "area",
    "answer",
    "history",
    "ticket",
    "verdict",
    "reason",
    "lookup",
  ]) {
    text(k, "");
    if ($(k) instanceof HTMLInputElement) ($(k) as HTMLInputElement).value = "";
  }
  text("ticket", "暂无待复核工单");
  text("evidenceReview","");
  controls();
}
function clearPlan() {
  showLinks = false;
  updateLinkControls();
  document.querySelector<HTMLDialogElement>("#losDialog[open]")?.close();
  fixedLimit = undefined;
  text("fixedResult", "");
  $("result").hidden = false;
  stop?.();
  stop = undefined;
  frames.clear();
  $("alertCard").hidden = true;
  alertFrame = undefined;
  showSignal();
  ($("distance") as HTMLInputElement).value = "0";
  clearEvent();
  closeOverview();
  $("replay").hidden = true;
  study = undefined;
  if(mission?.mission_id) desk.clearChat();
  mission = null;
  probe = undefined;
  view = undefined;
  routeMeasure = undefined;
  moveReading = undefined;
  $("routeBar").hidden = true;
  $("analysis").hidden = true;
  text("profilePlot", "");
  text("probe", "");
  $("result").classList.remove("danger");
  $("height").classList.remove("danger");
  for (const k of ["flowState", "ab", "stream", "context", "relayInfo", "gaps"]) text(k, "");
  text("result", "暂无路线规划结果");
  $("track").hidden = true;
  chart.clear();
}
let closeWeather: (()=>void) | undefined;
async function refresh() {
  closeWeather?.();
  desk.clear();
  retryMission = undefined;
  text("sourceHealth","");
  text("riskState","");
  ($("riskAdmin") as HTMLButtonElement).disabled=true;
  $("flightLimit").hidden = true;
  ($("next") as HTMLButtonElement).disabled = true;
  risk = false;
  $("heat").classList.remove("active");
  $("heat").setAttribute("aria-pressed","false");
  const seq = ++version;
  for (const id of [
    "compare",
    "study",
    "plan",
    "assess",
    "randomFire",
    "preview",
    "mark",
    "list",
    "three",
    "heat",
    "ask", "mcp", "ablate",
  ])
    ($(id) as HTMLButtonElement).disabled = true;
  clearPlan();
  marks = [];
  cursor = [0.5, 0.5];
  view3 = false;
  data = null;
  map();
  for (const id of [
    "studyResults", "mcpResult", "trials", "seasons",
    "changes",
    "records",
    "marks",
    "sources",
    "stats",
    "point",
    "stamp",
    "badge",
    "error",
    "summary",
  ])
    text(id, "");
  document.querySelector(".source-line")!.textContent = "";
  text("region", "载入中…");
  function showBlock(message:string) {
    text("region", "样区不可用");
    text("badge", "加载中止 · 无有效快照");
    $("sourceHealth").classList.add("fallback");
    text("sourceHealth", ingestBlock(message)+" · 来源时间不可用");
    text("sources",message);
    text("mapKey","当前样区无法规划或研判，请检查来源后重新载入。");
  }
  let result;
  try {
    result = await api("sectors/ingest", {
    sector_id: val("sector"),
      mode: val("mode"),
    });
  } catch (e) {
    if (seq !== version) return;
    showBlock(String(e));
    throw e;
  }
  if (seq !== version) return;
  if (result.workflow_state === "DATA_UNAVAILABLE" || !result.dem_values?.[0]?.length) {
    showBlock("地形缺失，无法进入规划");
    throw Error("地形缺失，无法进入规划");
  }
  const files = result.source_metadata?.manifest?.files ?? {};
  const cards = (Object.keys(sources) as Source[]).map(key=>
    describeSource(key,result.source_freshness?.[key],files[key]?.status));
  const blocked = cards.find(c=>c.missing && (c.key==="weather" || c.key==="dem"));
  if (blocked) {
    showBlock(blocked.name+" · "+blocked.note);
    throw Error(blocked.name+" · "+blocked.note);
  }
  data = result;
  ($("riskAdmin") as HTMLButtonElement).disabled=riskUnavailable() || !data.risk_layer;
  showRiskState();
  const limited = cards.filter(c=>c.attention);
  $("sourceHealth").classList.toggle("fallback", limited.length>0);
  text("sourceHealth", [states[result.workflow_state], result.algorithm_version ? "算法 " + result.algorithm_version : "",
    ...limited.map(c=>c.name+" · "+c.label), ...(limited.length ? [] : result.degradation_reasons ?? [])].filter(Boolean).join(" · "));
  ($("next") as HTMLButtonElement).disabled = false;
  for (const id of [
    "compare",
    "study",
    "plan",
    "assess",
    "randomFire",
    "preview",
    "mark",
    "list",
    "three",
    "heat",
    "ask", "mcp", "ablate",
  ])
    ($(id) as HTMLButtonElement).disabled = false;
  updateLimits();
  warnForAltitude();
  const missing = (key:Source) => cards.some(c=>c.key===key && c.missing);
  text("region", data.sector.name);
  text(
    "mapKey",
    "航线按机编号分色 · 紫点中继 · 红点盲段 · 蓝点剖面位置 · 棕线原路 · 红线受阻 · 绿线绕行",
  );
  text("stamp", "快照　" + data.snapshot_time);
  text(
    "badge",
    data.teaching_example
      ? "教学样例"
      : limited.length || data.degraded
        ? "数据受限 · 请核对来源"
        : "公开数据 · 教学回放",
  );
  document.querySelector(".source-line")!.textContent =
    (data.teaching_example ? "教学数据" : "公开数据") + "　" + data.snapshot_id;
  const w = data.weather,
    t = data.terrain;
  $("stats").innerHTML = tiles({
    高程范围:
      num(t.elevation_min_m, 0) + "–" + num(t.elevation_max_m, 0) + " m",
    "简化 FWI": (data.fwi_level ?? "—") + " / 5",
    气温: num(w?.temperature_c) + " °C",
    阵风: num(w?.gust_mps) + " m/s",
    道路要素: missing("osm") ? "不可判定" : String(data.roads?.features?.length ?? "不可判定"),
    "FIRMS 记录":
      missing("firms")
        ? "不可判定"
        : String(data.fire_points?.features?.length ?? "不可判定"),
  });
  text(
    "summary",
    [
      data.elevation?.product ?? "教学 DEM",
      data.dem_values?.length
        ? data.dem_values.length + " × " + data.dem_values[0].length + " 点"
        : "",
      files.dem && data.source_metadata?.manifest?.grid_spacing_m ? data.source_metadata.manifest.grid_spacing_m+" m 间距" : "间距缺失",
      missing("osm") ? "水系不可判定" : "水系 " + (data.water_points?.features?.length ?? "—") + " 项",
      "风向 " + num(w?.wind_direction_deg, 0) + "°",
      "湿度 " + num(w?.relative_humidity_pct, 0) + "%",
    ].join(" · "),
  );
  $("sources").innerHTML = cards.map(c=>{
    const src = data.source_freshness?.[c.key], file = files[c.key];
    return `<article data-source="${c.key}" class="${c.attention ? "limited" : ""}">
      <header><strong>${esc(c.name)}</strong><span>${esc(c.label)}</span></header>
      <div>来源时间　${esc(c.time)}</div>
      ${c.note ? `<p>${esc(c.note)}</p>` : ""}
      <details><summary>来源与采集记录</summary>${esc(src?.source_name ?? file?.source_url ?? "来源未提供")}
      <br>快照时间 ${esc(src?.snapshot_time)}<br>采集时间 ${esc(file?.collected_at)}
      <br>${esc(src?.license_attribution ?? file?.attribution)}<br>${esc(file?.window?.join(" 至 "))}
      <br>${esc(file?.sha256)}</details></article>`;
  }).join("");
  closeWeather=mountRegionalWeather($("sources").querySelector('[data-source="weather"]')!,
    result.sector.id, result.snapshot_id, result.sector.name);
  map();
  if (data.dem_values?.length) {
    $("analysis").hidden = false;
    chart.resize();
    text("context", "地形剖面 · 样区中央由西向东 / m");
    lineChart([
      ["地面高程", data.dem_values[Math.floor(data.dem_values.length / 2)]],
    ]);
  }
}
function lineChart(lines: [string, number[]][]) {
  chart.setOption(
    {
      color: ["#548878", "#d37939", "#6278af"],
      tooltip: { trigger: "axis" },
      grid: { left: 56, right: 25, top: 32, bottom: 24 },
      legend: { right: 24, top: 0 },
      xAxis: { type: "category", data: lines[0][1].map((_, i) => i) },
      yAxis: { type: "value", scale: true },
      series: lines.map(([name, data]) => ({
        name,
        data,
        type: "line",
        showSymbol: false,
        areaStyle: { opacity: 0.06 },
      })),
    },
    true,
  );
}
action("refresh", refresh);
$("mode").onchange = () => refresh().catch((e) => text("error", e));
$("sector").onchange = () => refresh().catch((e) => text("error", e));
function showRiskState(note="",warning=false) {
  const layer=data?.risk_layer;
  const summary=layer?.revision && !riskUnavailable()
    ? `风险区 v${layer.revision} · 高危 ${data.high_risk_count} 格 · ${layer.cells.length ? "人工调整 "+layer.cells.length+" 格（＋提高 / −降低）" : "原始权重"}` : "";
  $("riskState").classList.toggle("danger",warning);
  text("riskState",[summary || (risk && data?.risk_layer ? "红色阴影 · 高危 "+data.high_risk_count+" 格" : ""),note].filter(Boolean).join("　"));
}

function routeSignature(task:any) {
  return JSON.stringify(task?.telemetry?.map((p:any)=>[p.uav_id,p.xyz]));
}

$("riskAdmin").onclick=()=>{
  if (!data?.risk_layer || riskUnavailable()) return;
  const editing=data;
  openRiskEditor(editing,val("sector"), val("planner")==="risk_weighted_multi" && val("flight")==="terrain_following",
    async (payload,rerun)=>{
      const result:RiskView=await api("settings/risk-layer",payload,"PUT");
      if(data!==editing) return;
      const previous=routeSignature(mission);
      ++version;
      retryMission=undefined;
      clearPlan();
      for(const id of ["trials","studyResults","mcpResult"]) text(id,"");
      data={...editing,...result};
      risk=true;
      $("heat").classList.add("active");
      $("heat").setAttribute("aria-pressed","true");
      map();
      updateLimits();
      if(!rerun){
        showRiskState("已保存 · 请按新权重重新规划，历史任务保留");
        return;
      }
      tab(1);
      showRiskState("已保存 · 正在重新规划…");
      text("error","");
      const current=data;
      try {
        await runPlan();
        if (data!==current || !mission) return;
        const diff=!previous?"已生成新方案":routeSignature(mission)===previous?"航点未变，已重算覆盖":"航点已更新";
        showRiskState(diff+(mission.metrics.usable?"":" · 通信未通过，请复核高度与中继"),!mission.metrics.usable);
      } catch(err) {
        if(data!==current)return;
        showRiskState("调整已保存，重新规划未通过。请检查参数。",true);
        text("error",err);
      }
    });
};
action("heat", () => {
  risk = !risk;
  $("heat").classList.toggle("active", risk);
  $("heat").setAttribute("aria-pressed",String(risk));
  showRiskState();
  view3 = false;
  map();
});
action("three", async () => {
  if (overview) singleFlight();
  if (view3) {
    view3 = false;
    map();
    return;
  }
  const seq = version;
  const { mountDemTerrain } = await import("./demTerrain");
  if (seq !== version || !data) return;
  map();
  const el = $("terrain");
  el.innerHTML = "";
  const extent =
    (data.dem_values.length - 1) * data.source_metadata.manifest.grid_spacing_m;
  controller = mountDemTerrain(
    el,
    data,
    mission?.routes.map((r: any) => ({
      name: r.uav_id,
      key: r.uav_id,
      kind: "local",
      waypoints: [r.waypoints[0], ...r.profile.map((p: any) => p.xyz)].map(
        ([x, y]: number[]) => [x - extent / 2, y - extent / 2],
      ),
    })) ?? [],
  );
  if (!controller) {
    map();
    throw Error("3D 暂不可用");
  }
  if (mission?.routes.length)
    controller.setState({
      mode: "idle",
      routeIndex: +val("craft") || 0,
      agl: mission.agl_m,
      speed: 0,
      keys: [],
      progress: 0,
      xRatio: mission.routes[+val("craft") || 0].waypoints[0][0] / extent - 0.5,
      zRatio: mission.routes[+val("craft") || 0].waypoints[0][1] / extent - 0.5,
    });
  view3 = true;
  updateLinkControls();
  $("routeBar").hidden = true;
  $("track").hidden = true;
  for (const frame of frames.values()) drawAircraft(frame);
  text("three", "返回 2D");
});

let routeMeasure: ReturnType<typeof measureRoute> | undefined;
let moveReading: ((i:number) => void) | undefined;
const distanceBar = $("distance") as HTMLInputElement;
const segmentSelect = $("segment") as HTMLSelectElement;

function placeProbe() {
  const stage = document.querySelector(".mapStage");
  if (!stage || !probe || !view || incident || overview) return;
  let pin = document.getElementById("profilePin");
  if (!pin) {
    pin = document.createElement("span");
    pin.id = "profilePin";
    stage.append(pin);
  }
  const spacing = data.source_metadata.manifest.grid_spacing_m;
  pin.style.left = 100 * probe[0] / ((data.dem_values[0].length-1)*spacing) + "%";
  pin.style.top = 100 * probe[1] / ((data.dem_values.length-1)*spacing) + "%";
}
function inspect(index: number) {
  if (!view || !routeMeasure) return;
  const p: Sample = mission.routes[view.craft].profile[index];
  distanceBar.value = String(index);
  probe = p.xyz;
  moveReading?.(index);
  placeProbe();
  text("km", num(routeMeasure.metres[index]/1000,2) + " km");
  const link = !p.link.los ? "通信盲点" : p.link.status === "RELAY_TWO_HOP_CLEAR" ? "中继" : "直连";
  $("probe").innerHTML = [
    ["飞行海拔", num(p.xyz[2])+" m"], ["AGL", num(p.agl_m)+" m"],
    ["GSD", num(p.gsd_m_px,3)+" m/px"], ["LOS 余量 · "+link, num(p.link.min_margin_m)+" m"]
  ].map(([title,value]) => "<div>"+title+"<strong>"+value+"</strong></div>").join("");
  $("probe").classList.toggle("danger", !p.link.los);
}
function plotProfile() {
  if (!view || !routeMeasure || $("track").hidden) return;
  const points = mission.routes[view.craft].profile;
  moveReading = drawProfile($("profilePlot"), points, routeMeasure.metres, view, inspect);
  inspect(+distanceBar.value);
}
new ResizeObserver(plotProfile).observe($("profilePlot"));
distanceBar.oninput = () => inspect(+distanceBar.value);

function setSpan(index: number, fleet = false) {
  if (!routeMeasure) return;
  const { spans } = routeMeasure;
  const craft = +val("craft");
  const points: Sample[] = mission.routes[craft].profile;
  const span = index < 0 ? { first: 0, last: points.length - 1 } : spans[index];
  view = { ...span, craft, fleet, gaps: view?.gaps ?? false };
  segmentSelect.value = String(index);
  ($("prevSpan") as HTMLButtonElement).disabled = index <= 0;
  ($("nextSpan") as HTMLButtonElement).disabled = index === spans.length-1;
  $("fleet").setAttribute("aria-pressed", String(fleet));
  text("scopeLabel", singleLabel());
  $("scopeLabel").classList.toggle("danger",!mission.metrics.usable && !mission.preview_only);
  $("showGaps").setAttribute("aria-pressed", String(view.gaps));
  $("routeBar").dataset.craft = String(craft);
  const name = (craft+1) + " 号机";
  const section = index < 0 ? "全程" : "第 " + (index+1) + " 段";
  text("profileName", name + " · " + section + "剖面");
  text("routeKey", (fleet ? "单次飞行航线 · 按机号分色" : name + " · " + section + (index < 0 ? "" : "高亮，灰线为其余航程")) +
    "　蓝点为剖面位置");
  const min = weakest(points, span);
  text("weakest", "定位最低余量 " + num(points[min].link.min_margin_m) + " m");
  $("weakest").classList.toggle("danger", !points[min].link.los);
  $("weakest").onclick = () => inspect(min);
  distanceBar.min = String(span.first);
  distanceBar.max = String(span.last);
  distanceBar.value = String(span.first);
  const blind = points.findIndex(p => !p.link.los);
  $("blind").hidden = blind === -1;
  $("blind").onclick = () => {
    const at = spans.findIndex(s => s.first <= blind && s.last >= blind);
    setSpan(at);
    inspect(blind);
  };
  $("track").hidden = false;
  $("routeBar").hidden = false;
  plotProfile();
  map();
}
function profile(startFleet = false, focusBlind = false) {
  const route: FlightRoute | undefined = mission?.routes[+val("craft")];
  if (!route?.profile?.length) return;
  routeMeasure = measureRoute(route);
  const { spans, metres, total } = routeMeasure;
  segmentSelect.replaceChildren(...spans.map((s,i) =>
    new Option("第 " + (i+1) + " 段 · " + (i === 0 ? "0" : num(metres[s.first]/1000,1)) +
      "–" + num(metres[s.last]/1000,1) + " km", String(i))),
    new Option("全程 · " + num(total/1000,1) + " km", "-1"));
  $("allRoutes").hidden = !mission.mission_id;
  ($("allRoutes") as HTMLButtonElement).disabled = !mission.metrics.usable;
  $("showGaps").hidden = !mission.metrics.usable || !mission.metrics.uncovered_high_risk_cells?.length;
  const blind = route.profile.findIndex(p => !p.link.los || (focusBlind && directBlocked(p)));
  if (blind < 0) setSpan(startFleet ? -1 : 0, startFleet);
  else {
    setSpan(spans.findIndex(s => s.first <= blind && s.last >= blind));
    inspect(blind);
  }
}
$("craft").onchange = () => profile(false,true);
segmentSelect.onchange = () => setSpan(+segmentSelect.value);
$("prevSpan").onclick = () => setSpan(+segmentSelect.value - 1);
$("nextSpan").onclick = () => setSpan(+segmentSelect.value + 1);
function singleLabel() {
  const label = fleetLabel(mission.routes.length);
  if (mission.preview_only) return label+" · 定高对照";
  if (!mission.metrics.usable) return label+" · 首轮通视未通过，请复核高度或中继后重新规划";
  return label+" · 每机 1 块电池 · 含返航最多 32 km / 机 · 首轮扫描范围 "+pct(mission.metrics.geometric_coverage_rate);

}
function closeOverview() {
  ++coverageRequest;
  overview = undefined;
  $("allRoutes").setAttribute("aria-pressed","false");
  $("allRoutes").removeAttribute("aria-busy");
  $("coveragePanel").hidden = true;
  $("singleTools").hidden = false;
  if (mission?.mission_id && mission.metrics.usable) $("replay").hidden = false;
  text("firstOnly","");
}
function singleFlight() {
  closeOverview();
  setSpan(-1,true);
}
$("fleet").onclick = singleFlight;
$("linkDemo").onclick = () => {
  if (mission && data && !overview && !incident) openLinkDemo(data, mission, $("region").textContent ?? "");
};
function renderCoverage() {
  if (!study) return;
  const round = Number(val("round")), craft = Number(val("roundCraft"));
  const summary = coverageSummary(study,round,craft);
  $("focusRiskLabel").hidden = !summary.map.weighted || study.high_risk_count===0;
  overview = {...summary.map, transfers:($("transfers") as HTMLInputElement).checked,
    focusRisk:!$("focusRiskLabel").hidden && ($("focusRisk") as HTMLInputElement).checked};
  $("coveragePanel").hidden = false;
  $("singleTools").hidden = true;
  $("replay").hidden = true;
  $("fleet").setAttribute("aria-pressed","false");
  $("allRoutes").setAttribute("aria-pressed","true");
  const strategy = overview.weighted ? "风险加权" : "均匀扫描";
  text("scopeLabel",strategy+" · "+fleetLabel(study.uav_count)+" · "+study.rounds.length+" 轮 · 换电续巡");
  ($("prevRound") as HTMLButtonElement).disabled = round===0;
  ($("nextRound") as HTMLButtonElement).disabled = round>=study.rounds.length;
  text("coverageStatus",summary.status);
  $("coverageStatus").classList.toggle("danger",!study.complete);
  $("coverageDetail").innerHTML = summary.html;
  text("routeKey", (craft ? craft+" 号机"+(overview.routes.length?"":"本轮待命") : "按机号分色")+
    (overview.focusRisk ? " · 粗线为高危点间航线，细线为补巡" : "")+
    (overview.transfers ? " · 虚线为出返程" : " · 已隐藏出返程")+
    (overview.remaining.length?" · 红框为未到点网格":"")+"。多轮仅作规划预览。");
  text("firstOnly","以下为首轮任务 · 多轮预览不替换原任务、回放和审批记录");
  map();
}
$("transfers").onchange = renderCoverage;
$("focusRisk").onchange = renderCoverage;
$("round").onchange = renderCoverage;
$("roundCraft").onchange = renderCoverage;
function moveRound(delta:number) {
  const select = $("round") as HTMLSelectElement;
  select.selectedIndex = Math.max(0,Math.min(select.options.length-1,select.selectedIndex+delta));
  renderCoverage();
}
$("prevRound").onclick = () => moveRound(-1);
$("nextRound").onclick = () => moveRound(1);
$("allRoutes").onclick = async () => {
  if (!mission?.mission_id || !mission.metrics.usable || $("allRoutes").hasAttribute("aria-busy")) return;
  const seq = ++coverageRequest;
  const id = mission.mission_id;
  text("error","");
  text("scopeLabel","正在逐轮核算电量与通视…");
  $("allRoutes").setAttribute("aria-busy","true");
  try {
    const result:CoverageStudy = await api("patrol/coverage",{...scope(),mission_id:id});
    if (seq !== coverageRequest || id !== mission?.mission_id || incident || view3) return;
    if (!result.planner) throw Error("请重启后端服务以加载新版多轮规划，再试算全部航线。");
    if (result.mission_id !== id || result.risk_revision !== mission.metrics.risk_revision ||
        result.planner !== mission.planner ||
        result.uav_count !== mission.routes.length || !result.rounds.length || !result.preview_only ||
        !result.simulated) throw Error("多轮结果与当前任务不一致，请重新规划。");
    study = result;
    ($("transfers") as HTMLInputElement).checked=false;
    ($("focusRisk") as HTMLInputElement).checked=true;
    $("round").replaceChildren(new Option("全部轮次","0"),...study.rounds.map((r,i)=>
      new Option("第 "+(i+1)+" 轮 · "+r.routes.length+" 架次",String(i+1))));
    $("roundCraft").replaceChildren(new Option("全部机号","0"),...mission.routes.map((_:unknown,i:number)=>
      new Option((i+1)+" 号机",String(i+1))));
    renderCoverage();
  } catch(e) {
    if (seq === coverageRequest) {
      singleFlight();
      text("error",e);
    }
  } finally {
    if (seq === coverageRequest) {
      $("allRoutes").removeAttribute("aria-busy");
      if (!overview && mission) text("scopeLabel",singleLabel());
    }
  }
};
function showGaps(enabled: boolean) {
  if (overview) singleFlight();
  if (!view) return;
  view.gaps = enabled;
  $("showGaps").setAttribute("aria-pressed", String(enabled));
  map();
}
$("showGaps").onclick = () => showGaps(!view?.gaps);

function invalidatePlan() {
  $("callSummary").hidden = true;
  text("mcpResult","");
  text("trials","");
  const fixed = val("flight") === "fixed_altitude";
  text("plan", fixed ? "运行定高对照" : "规划巡护路线");
  text("heightLabel", fixed ? "起点离地高度" : "目标高度");
  $("fixedHint").hidden = !fixed;
  $("exerciseLabel").hidden = val("mission-mode") !== "wildfire" || val("flight") !== "terrain_following";
  if ($("exerciseLabel").hidden) ($("exercise") as HTMLSelectElement).value = "none";
  $("exerciseOptions").hidden = val("exercise") === "none";
  if (!data) return;
  ++version;
  text("error", "");
  const changed = Boolean(mission || fixedLimit || $("ab").textContent);
  if (changed) {
    clearPlan();
    map();
  }
  showRiskState();
  warnForAltitude(changed);
  updateLimits();
}
function warnForAltitude(changed = false) {
  const altitude = +val("agl");
  const unsafe = altitude < 40 || altitude > 180;
  $("height").classList.toggle("danger", unsafe);
  $("result").classList.toggle("danger", unsafe);
  if (unsafe) text("result", "目标高度超出 40–180 m 范围，当前参数不可用。");
  else if (changed || $("result").textContent?.includes("超出"))
    text("result", "参数已修改，请重新规划巡护路线。");
}
$("agl").oninput = () => { text("height", val("agl")+" m"); invalidatePlan(); };
for (const id of ["planner","planner-uav-count","flight","relay","mission-mode","exercise","exercisePosition"])
  $(id).addEventListener("change", invalidatePlan);
for(const id of ["mission-mode","flight"]) $(id).addEventListener("change",()=>{retryMission=undefined});
async function runPlan() {
  const seq = ++version;
  clearPlan();
  warnForAltitude();
  map();
  const payload = {
    ...scope(),
    risk_revision: data.risk_layer?.revision,
    mission_mode: val("mission-mode"),
    thermal_case: val("exercise"),
    ...(val("exercise") !== "none" ? {exercise_position:val("exercisePosition")} : {}),
    ...(retryMission ? {replan_of:retryMission} : {}),
    planner: val("planner"),
    flight_mode: val("flight"),
    agl_m: +val("agl"),
    uav_count: +val("planner-uav-count"),
    enable_relay: ($("relay") as HTMLInputElement).checked,
  };
  let r;
  try {
    r = await api("patrol/plan", payload);
  } catch (err) {
    if (seq !== version) return;
    if (payload.flight_mode !== "fixed_altitude" || !(err instanceof ApiFailure) ||
        err.status !== 422 || !err.error || !isFixedLimit(err.error.code, err.error.details)) throw err;
    fixedLimit = err.error.details;
    $("result").hidden = true;
    $("fixedResult").innerHTML = fixedCard(fixedLimit);
    $("tryTerrain").onclick = () => {
      ($("flight") as HTMLSelectElement).value = "terrain_following";
      $("flight").dispatchEvent(new Event("change"));
      $("plan").click();
    };
    map();
    return;
  }
  if (seq !== version) return;
  await showPlan(r, seq);
}
async function showPlan(r:any, seq:number) {
  if(mission?.mission_id!==r.mission_id) desk.clearChat();
  mission = r;
  $("linkDemo").querySelector("span")!.textContent = "全队" + linkSummary(r.routes);
  retryMission = r.status === "RELAY_RECOMMENDED" ? r.mission_id : undefined;
  const lineage = r.metrics?.replan_of ? "复核原任务 " + r.metrics.replan_of.slice(0,8) + " · " : "";
  text("flowState", r.preview_only ? "定高预览 · 不创建任务" : lineage + progressText(r.metrics?.workflow));
  $("analysis").hidden = true;
  const m = r.metrics;
  $("result").innerHTML =
    `<h3>${r.preview_only ? "仅供定高对照" : m.usable ? "仿真航线可用" : "通信未通过 · 不可审批"}</h3><div class="tiles">${tiles({ 高危覆盖: pct(m.high_risk_coverage), "直连 → 最终": pct(m.direct_los_rate) + " → " + pct(m.los_pass_rate), 最少余电: num(m.min_remaining_wh) + " Wh", 爬升耗电: num(m.climb_energy_wh) + " Wh" })}</div>${r.routes.map((v: any) => `<p>${esc(v.uav_id)} · 总计 ${num(v.energy_wh)} Wh，返程 ${num(v.return_wh)} Wh，余 ${num(v.return_reserve_wh)} Wh</p>`).join("")}<p>${esc(r.relay?.status)}　${esc(r.warnings?.join(" · "))}</p>`;
  text(
    "relayInfo",
    r.relay?.relay_available
      ? "中继 XYZ (m) " +
          r.relay.position_xyz.map((x: number) => num(x)).join(" / ") +
          " · 两跳余量 " +
          num(r.relay.base_to_relay.min_margin_m) +
          " / " +
          num(r.relay.relay_to_uav.min_margin_m) +
          " m · 悬停 " +
          num(m.relay_hover_wh) +
          " Wh"
      : "未使用中继",
  );
  if (retryMission) {
    text("relayInfo", "仍有 " + m.los_occluded_links + " 段通视未通过。可对照四档高度和中继效果，再规划新任务。旧方案保留，无法回放或批准。");
  }
  $("craft").replaceChildren(...r.routes.map((route: FlightRoute, i: number) => {
    const blocked = route.profile?.some(directBlocked);
    return new Option((i+1) + " 号机" + (blocked ? " · 直连盲区" : ""), String(i));
  }));
  const blockedRoute = r.routes.findIndex((route: FlightRoute) => route.profile?.some(p => !p.link.los));
  if (blockedRoute >= 0) ($("craft") as HTMLSelectElement).value = String(blockedRoute);
  const cells: {row:number; col:number; risk:number}[] = m.uncovered_high_risk_cells ?? [];
  if (cells.length && m.usable) {
    const priority = [...cells].sort((a,b) => b.risk - a.risk);
    $("gaps").innerHTML = '<details><summary>待补查的高危格 · ' + cells.length + ' / ' +
      esc(m.high_risk_count) + '</summary><p>地图空心方框为尚未覆盖的高危格。按风险列出前五格，可定位复核。高危格不代表发生火情。</p>' +
      priority.slice(0,5).map((c,i) => '<button data-cell="' + i + '">行 ' + c.row + ' 列 ' +
        c.col + ' · ' + num(c.risk, 3) + '</button>').join("") + '</details>';
    const gapsPanel = $("gaps").querySelector("details")!;
    gapsPanel.ontoggle = () => {
      if (gapsPanel.isConnected && gapsPanel.open) showGaps(true);
    };
    $("gaps").querySelectorAll<HTMLButtonElement>("button").forEach(b => {
      b.onclick = () => {
        if (overview) singleFlight();
        const cell = priority[Number(b.dataset.cell)];
        clearEvent();
        if (view) view.gaps = true;
        $("showGaps").setAttribute("aria-pressed","true");
        cursor = [cell.col / (data.dem_values[0].length - 1), cell.row / (data.dem_values.length - 1)];
        map();
        $("point").scrollIntoView({block:"nearest"});
      };
    });
  }
  // Keep unresolved links visible immediately, even before the user toggles the layer.
  showLinks = blockedRoute >= 0;
  const hasShadow = r.routes.some((route: FlightRoute) => route.profile.some(directBlocked));
  profile(hasShadow && val("mission-mode") === "wildfire" && blockedRoute < 0);
  if (m.forest_revisits) {
    const targets = m.forest_revisits;
    const reached = targets.filter((t:any) => t.planned).length;
    $("result").insertAdjacentHTML("afterbegin", "<p class='revisit'>" +
      (targets.length ? "复访计划覆盖 " + reached + " / " + targets.length + " 个疑点网格 · 未覆盖 " + (targets.length-reached) :
       "暂无有效疑点，按常规航线开展初筛") + "</p>");
    await list();
    if (seq !== version) return;
  }
  if (r.mission_id && m.usable) { replay(); if (overview) $("replay").hidden=true; }
}
action("plan",async()=>{showRiskState();await runPlan();});
type AltitudeTrial = {
  agl_m: number; usable: boolean; status: string;
  high_risk_coverage: number | null; los_occluded_links: number | null;
  fleet_energy_wh: number | null; min_remaining_wh: number | null; gsd_m_px: number | null;
};
action("study", async () => {
  const seq = version;
  text("studyResults", "正在逐档复核地形、能耗及两跳通信…");
  try {
    const result: {risk_revision:number; trials: AltitudeTrial[]; uav_count: number; snapshot_id: string} =
      await api("patrol/altitude-study", {...scope(), uav_count: +val("planner-uav-count")});
    if (seq !== version) return;
    $("studyResults").innerHTML =
      "<p>" + esc(result.snapshot_id) + " · 风险区 v" + esc(result.risk_revision) + " · " + result.uav_count +
      " 架风险加权仿地，中继按需启用。总耗电含中继悬停。选择可用档位仅填入参数，须重新规划。</p>" +
      '<table><thead><tr><th>高度</th><th>高危覆盖</th><th>盲点数</th><th>总耗电</th><th>最少余电</th></tr></thead><tbody>' +
      result.trials.map(row =>
        '<tr><td><button data-height="' + row.agl_m + '" ' + (row.usable ? "" : "disabled") + '>' +
        row.agl_m + ' m</button></td><td>' + (row.high_risk_coverage === null ? "—" : pct(row.high_risk_coverage)) +
        '</td><td>' + esc(row.los_occluded_links) + '</td><td>' + num(row.fleet_energy_wh!, 0) +
        ' Wh</td><td>' + num(row.min_remaining_wh!, 0) + ' Wh</td></tr><tr><td colspan="5" class="' +
        (row.usable ? "clear" : "blocked") + '">' + (row.usable ? "可试用" : "不可用") + ' · ' +
        esc(row.status) + ' · GSD ' + num(row.gsd_m_px!, 3) + ' m/px</td></tr>'
      ).join("") + "</tbody></table>";
    $("studyResults").querySelectorAll<HTMLButtonElement>("button").forEach(b => {
      b.onclick = () => {
        ++version;
        clearPlan();
        map();
        ($("agl") as HTMLInputElement).value = b.dataset.height!;
        text("height", val("agl") + " m");
        ($("planner-uav-count") as HTMLSelectElement).value = String(result.uav_count);
        ($("planner") as HTMLSelectElement).value = "risk_weighted_multi";
        // Retain replan_of when only changing height to review an occluded route.
        if (val("flight") !== "terrain_following") {
          ($("flight") as HTMLSelectElement).value = "terrain_following";
          $("flight").dispatchEvent(new Event("change"));
        }
        ($("relay") as HTMLInputElement).checked = true;
        text("result", "试算参数已填入，点击规划巡护路线进行复核。");
      };
    });
  } finally {
    if ($("studyResults").textContent?.startsWith("正在")) text("studyResults", "");
  }
});
action("ablate", async () => {
  const context = data, height = +val("agl");
  text("trials","计算中…");
  try {
    const result:AblationResponse = await api("patrol/ablation",{...scope(),agl_m:height});
    if (context !== data || height !== +val("agl")) return;
    const labels = ["均扫单机","均扫双机","加权单机","加权双机","加权双机＋中继"];
    const rows = result.trials;
    const rate = (v:number|null) => v == null ? "—" : pct(v);
    const delta = (a:number,b:number) => {
      const x = rows[a], y = rows[b];
      if (!x.usable || !y.usable || x.high_risk_coverage == null || y.high_risk_coverage == null)
        return "含不可用方案，暂停比较";
      const d = (y.high_risk_coverage - x.high_risk_coverage)*100;
      return (d>0?"+":"") + num(d,2) + " 个百分点";
    };
    $("trials").innerHTML = "<p>" + esc(result.snapshot_id) + " · 风险区 v" + esc(result.risk_revision) + " · " + height + " m</p>" +
      '<div class="matrix"><table><thead><tr><th>方案</th><th>高危</th><th>通视</th><th>总 Wh</th></tr></thead><tbody>' +
      rows.map((t,i) => '<tr class="' + (t.usable ? "" : "danger") + '"><td>' + labels[i] +
        (t.usable ? "" : "<br>不可用") + "</td><td>" + rate(t.high_risk_coverage) + "</td><td>" + rate(t.los_pass_rate) +
        "</td><td>" + (t.fleet_energy_wh == null ? "—" : num(t.fleet_energy_wh)) + "</td></tr>").join("") +
      "</tbody></table></div>" + rows.filter(t=>!t.usable).map(t=>"<p>不可用 · "+esc(t.status)+"</p>").join("") +
      "<p>高危覆盖变化<br>双机改用加权　" + delta(1,3) + "<br>加权单机增至双机　" + delta(2,3) +
      "<br>加权双机启用中继　" + delta(3,4) + "</p>" + btn("downloadTrials","导出完整实验 JSON");
    action("downloadTrials", () => {
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:"application/json"}));
      link.download = "ablation-" + result.snapshot_id + "-" + height + "m.json";
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    });
  } finally { if ($("trials").textContent === "计算中…") text("trials",""); }
});
action("compare", async () => {
  const seq = version,
    n = +val("planner-uav-count");
  const r = await api("patrol/ab-compare", {
    ...scope(),
    agl_m: +val("agl"),
    uav_count: n,
  });
  if (seq !== version) return;
  const plans = [r.baseline, r.proposed];
  $("ab").innerHTML =
    `<div id="patrol-comparison"><h3>教学仿真 · 航线 A/B</h3>${esc(r.snapshot_id)} · 风险区 v${esc(r.proposed.risk_revision)}${plans.map((m, i) => `<p><b>${i ? "B · 风险加权（" + n + " 架）" : "A · 均匀覆盖（1 架）"}</b><br>${num(m.total_energy_wh, 2)} Wh　高危覆盖 ${pct(m.high_risk_coverage)}　通视 ${pct(m.los_pass_rate)}　${m.usable ? "可用" : "不可用"}</p>`).join("")}以上为巡检机耗电，每架有效 480 Wh。B 组中继悬停另计 ${num(r.proposed.relay_hover_wh)} Wh。机数不同会影响结果。</div>`;
  $("analysis").hidden = false;
  chart.resize();
  text("context", "左轴 · 覆盖与通视率 %　右轴 · 含中继总耗电 Wh");
  chart.setOption(
    {
      legend: { top: 0 },
      grid: { top: 30, bottom: 24 },
      xAxis: { type: "category", data: ["A · 均扫", "B · 加权"] },
      tooltip: { trigger: "axis" },
      yAxis: [{ max: 100 }, { type: "value" }],
      series: ["high_risk_coverage", "los_pass_rate", "fleet_energy_wh"].map((k, i) => ({
        type: "bar",
        yAxisIndex: i === 2 ? 1 : 0,
        name: ["高危覆盖", "最终通视", "总耗电"][i],
        data: plans.map((m) => (m[k] == null ? null : m[k] * (i === 2 ? 1 : 100))),
        color: ["#197865", "#dd9c52", "#6278af"][i],
      })),
    },
    true,
  );
});
function area() {
  const p = incident?.spread?.spread?.[val("minute")];
  text(
    "area",
    p
      ? (incident.spread.hypothetical?"假设起火对照 ":"蔓延包络 ") + num(p.properties.area_ha, 2) + " ha · 教学近似"
      : "暂无推演结果",
  );
  map();
}
$("minute").onchange = area;
function chooseHorizon(m:string) {
  ($("minute") as HTMLSelectElement).value=m;
  area();
}
for (const b of document.querySelectorAll<HTMLButtonElement>("[data-horizon]"))
  b.onclick=()=>chooseHorizon(b.dataset.horizon!);
function locateResponse() {
  chooseHorizon(String(incident?.routing?.screen_minutes??30));
  $("terrain").scrollIntoView({block:"center"});
}
$("routeHorizon").onclick=locateResponse;
$("locateRoute").onclick=locateResponse;
action("downloadFire",()=>{
  if (!incident?.incident_id) return;
  const previous=val("minute");
  if (incident.routing.route) chooseHorizon(String(incident.routing.screen_minutes??30));
  else if (view3) map();
  const cv = document.querySelector<HTMLCanvasElement>("#terrain canvas");
  if (!cv) throw Error("请返回平面地图再导出");
  try { downloadReport(incident,cv,val("minute"),$("fireLegend").textContent??""); }
  finally { if (previous!==val("minute")) chooseHorizon(previous); }
});
$("case").onchange = () => {
  clearEvent();
  map();
  const [a, b] = val("case").split(",");
  ($("delta") as HTMLInputElement).value = a;
  ($("smoke") as HTMLInputElement).value = b;
  text("temp", "ΔT " + a + " °C");
  text("smokeRead",num(+b,2));
};
for (const id of ["delta", "smoke"]) {
  $(id).oninput = () => {
    ($("case") as HTMLSelectElement).selectedIndex=-1;
    const displayed=!!incident;
    clearEvent();
    if (displayed) map();
    text("smokeRead",val("smoke")?num(+val("smoke"),2):"—");
    text("temp", "ΔT " + val("delta") + " °C");
  };
}
async function evaluate(preview: boolean, fromCall?:{callId:string; location:number[]}, signal?:StreamEvent) {
  const seq = ++version;
  clearEvent();
  map();
  const revision = reportRevision;
  const [lon, lat] = coordinates();
  if (!preview && (!val("delta") || !val("smoke")))
    throw Error("请提供温升和烟羽置信度");
  const result = preview
    ? await api(
        "experiments/spread?" +
          query() +
          `&lon=${lon}&lat=${lat}&wind=${val("wind")}&direction=${val("direction")}&slope=${val("slope")}`,
      )
    : await api("incidents/assess", {
        ...scope(),
        delta_t_c: +val("delta"),
        smoke_conf: +val("smoke"),
        location: signal?.location ?? fromCall?.location ?? [lon, lat],
        ...(signal ? {telemetry_ref:{uav_id:signal.uav_id,sequence:signal.sequence}} : {}),
        ...(fromCall ? {agent_call_id:fromCall.callId} : {}),
        mission_id: mission?.mission_id ?? null,
      });
  if (seq !== version || revision !== reportRevision) return;
  showReport(result,preview,!!signal,fromCall);
}
function showReport(result:any,preview=false,signal=false,fromCall?:{callId:string}){
  incident = result;
  const r = result.routing;
  if (preview) {
    $("verdict").innerHTML='<h3>独立风坡实验 · 不可批准</h3><p>仅作教学近似，不生成工单或应急方案。</p>';
  } else {
    const review=result.triage.visual_review;
    const pending=result.triage.verdict!=="CONFIRMED_WILDFIRE" && review?.decision!=="false_alarm";
    $("visualGate").hidden=!pending;
    $("review").hidden=pending;
    $("verdict").innerHTML = reportHtml(result);
    $("reportActions").hidden=false;
    $("locateRoute").hidden=!r.route;
    ($("minute") as HTMLSelectElement).value=String(r.screen_minutes??30);
    text("fireInputNote",review?"影像意见已记录。下次按快照评估将新建事件。":signal?"已核对随航航点。修改资源后请点上方「按随航遥测生成报告」。按快照评估会改用手动输入。":
      "依照研判时登记的资源试算。修改资源后请重新生成报告。");
    text("evidenceReview", (fromCall ? "关联研判调用 " + fromCall.callId + " · " : "") + progressText(result.workflow) + " · " + reviewResources(r.resource_review));
    $("ticket").innerHTML =
      $("verdict").innerHTML +
      "<p>事件 " +
      esc(result.incident_id) +
      " · 温升 " +
      num(result.triage.inputs.delta_t_c) +
      " °C / 烟羽 " +
      num(result.triage.inputs.smoke_conf, 2) +
      "</p>";
    ($("lookup") as HTMLInputElement).value = result.incident_id;
  }
  controls();
  area();
}
$("openVisual").onclick=()=>{
  const event=incident;
  if(!event?.incident_id || $("visualGate").hidden) return;
  openVisualReview(event,async body=>{
    if(event!==incident) throw Error("事件已切换，请重新研判");
    const result=await api("incidents/"+encodeURIComponent(event.incident_id)+"/visual-review",body);
    if(event!==incident) return;
    resourcesChanged=false;
    ($("confirmed") as HTMLInputElement).checked=false;
    ($("reason") as HTMLInputElement).value="";
    text("history",""); text("answer","");
    showReport(result,false,!!result.triage.telemetry);
    $("verdict").scrollIntoView({block:"nearest"});
  });
};
action("assess", () => evaluate(false));
action("randomFire", async () => {
  const grid = data.dem_values;
  const rows = grid.length - 1, cols = grid[0].length - 1;
  const station = data.station?.xyz;
  const spacing = data.source_metadata.manifest.grid_spacing_m;
  const candidates: [number, number][] = [];
  for (let r = 1; r < rows; r++) {
    for (let c = 1; c < cols; c++) {
      const slope = data.terrain?.slope_deg?.[r]?.[c];
      if (!Number.isFinite(grid[r][c]) || !Number.isFinite(slope) || slope < 0 || slope > 60) continue;
      if (station && station[0] === c * spacing && station[1] === r * spacing) continue;
      if (r === Math.round(cursor[1] * rows) && c === Math.round(cursor[0] * cols)) continue;
      candidates.push([c / cols, r / rows]);
    }
  }
  if (!candidates.length) throw Error("样区没有其他可选的演练点，请在地图上手动选点。");
  cursor = candidates[Math.floor(Math.random() * candidates.length)];
  // This creates a separate scenario. Keep the original in-flight signal intact.
  await evaluate(false);
});
action("preview", () => evaluate(true));
action("triage", async () => {
  const r = await api("experiments/triage");
  $("samples").innerHTML =
    `<h3>教学个例 · 非现场准确率</h3>单红外 ≥80°C 误报 ${r.thermal.false_alarms}/${r.thermal.negatives}，双指标误报 ${r.dual.false_alarms}/${r.dual.negatives}${r.samples.map((s: any) => `<p>${esc(s.name)}　${s.thermal ? "报警" : "未报"} → ${esc(s.dual)}</p>`).join("")}`;
});
function adoptPlanInputs(plan:any) {
  const count=$("planner-uav-count") as HTMLSelectElement;
  const size=String(plan.uav_count);
  if(!Array.from(count.options).some(o=>o.value===size)) count.add(new Option(size+" 架 · 指令",size));
  count.value=size;
  const agl=$("agl") as HTMLInputElement;
  agl.step=plan.agl_m%10===0?"10":"any";
  agl.value=String(plan.agl_m);
  text("height",agl.value+" m");
  ($("mission-mode") as HTMLSelectElement).value=plan.mission_mode;
  ($("planner") as HTMLSelectElement).value=plan.planner;
  ($("relay") as HTMLInputElement).checked=plan.enable_relay;
  ($("exercise") as HTMLSelectElement).value="none";
  ($("flight") as HTMLSelectElement).value="terrain_following";
  invalidatePlan();
  clearPlan();
  text("studyResults","");
  map();
}

action("ask", async () => {
  if(!data) return;
  const seq=version;
  const provider=desk.config();
  desk.summary(["正在解析指令…","按当前快照核对参数与工具权限"]);
  try {
    const r=await api("agent/command", {
      ...scope(), text:val("instruction"), agent_mode:val("agentMode"),
      mission_mode:val("mission-mode"), planner:val("planner"),
      enable_relay:($("relay") as HTMLInputElement).checked,
      risk_revision:data.risk_layer?.revision, ...(provider ? {provider}:{}),
    });
    if(seq!==version) {
      if(data && !$("callSummary").hidden) desk.summary(["参数已改变，本次结果未载入，请查阅调用审计。"],true);
      return;
    }
    const result=r.tool_result, p=r.tool_payload;
    const route = r.effective_mode==="llm" ? "在线模型解析" :
      r.fallback_reason ? reasonText(r.fallback_reason)+"，已回退到离线模板" : "离线模板解析";
    const id="调用编号　"+r.call_id;
    if(r.tool_name==="plan_patrol" && result?.mission_id) {
      adoptPlanInputs(p);
      const current=version;
      await showPlan(result,current);
      if(current!==version) return;
      const m=result.metrics;
      const card=desk.summary(["巡检规划 · "+(m.usable?"已更新航线":"通信未通过"),"① 指令解析　"+route,
        "② 规划参数　"+paramText(p),"③ 仿地规划　高危覆盖 "+pct(m.high_risk_coverage)+" · 最少余电 "+num(m.min_remaining_wh)+" Wh",
        "通视率 "+pct(m.los_pass_rate)+" · 风险区 v"+m.risk_revision,
        m.usable?"④ 安全检查　通过仿真规划校验，未发送真实飞行指令。":"④ 安全检查　不可回放或批准，请复核高度和中继。",
        "任务编号　"+result.mission_id,id],!m.usable);
      card.insertAdjacentHTML("beforeend",btn("openPlan","查看航线与剖面"));
      $("openPlan").onclick=()=>tab(1);
    } else if (r.tool_name==="assess_incident" && result?.triage) {
      // A preview must never share approval controls with an earlier incident.
      clearEvent();
      map();
      const card=desk.summary(["火情研判 · 仅预览","① 指令解析　"+route,"② 研判输入　"+paramText(p),"③ 双指标研判　"+r.message,
        "④ 人工复核　点击下方按钮将按当前任务重新校验，生成工单后仍由人工决定。",id]);
      card.insertAdjacentHTML("beforeend",btn("toReview","按此输入生成复核工单"));
      action("toReview",async()=>{
        if(seq!==version) throw Error("任务或快照已改变，请重新研判");
        locate(p.location);
        ($("case") as HTMLSelectElement).selectedIndex=-1;
        ($("delta") as HTMLInputElement).value=String(p.delta_t_c);
        ($("smoke") as HTMLInputElement).value=String(p.smoke_conf);
        text("temp","ΔT "+p.delta_t_c+" °C");
        text("smokeRead",num(p.smoke_conf,2));
        await evaluate(false,{callId:r.call_id,location:p.location});
        if(incident?.incident_id) $("ticket").scrollIntoView({block:"nearest"});
      });
    } else {
      desk.summary([r.clarification_required?"请补充指令":"样区快照 · 只读",route,r.message,id],r.clarification_required);
    }
  } catch(e) {
    if(seq!==version) return;
    if(e instanceof ApiFailure && e.error) {
      const call=(e.error.details as {call_id?:string}|undefined)?.call_id;
      desk.summary([e.status===403?"安全护栏已拦截":"本次调用未完成",e.error.message,
        mission ? "地图保留上一次的航线，本次未更新。" : "",
        e.error.code,call?"调用编号　"+call:""],true);
    } else {
      desk.summary(["连接失败","请检查本机服务，刷新审计确认是否已生成任务。"],true);
    }
  } finally {desk.reload();}
});
action("explain", async () => {
  if (!incident?.incident_id) throw Error("请先评估工单");
  const seq = version,
    r = await fetchAgentExplanation(
      incident.incident_id,
      val("sector"),
      data.snapshot_id,
    );
  if (seq === version) text("answer", r.explanation.text);
});
async function audit() {
  const id = encodeURIComponent(val("lookup").trim()),
    seq = version;
  const r = await api("audit/dispatch/" + id);
  if (seq === version)
    $("history").innerHTML =
      `<h3>${r.valid ? "SHA-256 验签通过" : "无法通过验签"}</h3><p class="steps">${esc(progressText(r.workflow))}</p>${r.agent_call_id?"<p>研判调用　"+esc(r.agent_call_id)+"</p>":""}${r.mission_id?"<p>巡检任务　"+esc(r.mission_id)+"</p>":""}${r.events.map((e: any) => `<p>${esc(e.signed_at)} · ${e.action==="VISUAL_REVIEW"?"人工影像确认 · VISUAL_REVIEW":esc(e.action)} · ${esc(e.actor)}<br>${esc(e.sha256_digest)}</p>`).join("")}${["html", "json"].map((f) => `<a href="/api/v1/audit/dispatch/${id}/export?format=${f}">导出 ${f}</a>`).join("　")}`;
}
action("audit", audit);
$("archive").ontoggle = async () => {
  if (!($("archive") as HTMLDetailsElement).open || !data) return;
  const seq = version;
  try {
    const r = await api("console/overview?" + query());
    if (seq !== version) return;
    $("records").innerHTML =
      r.missions
        .map(
          (m: any) =>
            `<article class="missionLog"><strong>${esc(states[m.status]??m.status)} · ${m.mission_mode==="wildfire"?"防火巡检":m.mission_mode==="forest_health"?"枯死木巡查":"历史任务"}</strong>
              <p>${esc(m.created_at)} · 高危覆盖 ${pct(m.metrics?.high_risk_coverage)}<br>${esc(m.mission_id)}</p>
              ${m.metrics?.agent_call_id ? "规划调用 " + esc(m.metrics.agent_call_id) : ""}
              ${m.metrics?.replan_of ? "原任务 " + esc(m.metrics.replan_of) : ""}
              <ol>${(m.metrics?.workflow??[]).map((e:WorkflowEvent)=>"<li>"+esc(states[e.state]??e.state)+"　"+esc(new Date(e.at).toLocaleTimeString())+"</li>").join("")}</ol></article>`,
        )
        .join("") +
      r.incidents
        .map(
          (e: any) =>
            `<button data-incident="${esc(e.incident_id)}">${esc(e.state)} · ${esc(e.verdict)} · ${esc(e.incident_id)}</button>`,
        )
        .join("");
    $("records")
      .querySelectorAll<HTMLButtonElement>("button")
      .forEach(
        (b) =>
          (b.onclick = () => {
            ($("lookup") as HTMLInputElement).value = b.dataset.incident!;
            $("audit").click();
          }),
      );
  } catch (e) {
    text("error", e);
  }
};
for (const choice of ["approve", "reject"])
  action(choice, async () => {
    const seq = version,
      approve = choice === "approve";
    const r = await api("hitl/dispatch", {
      incident_id: incident.incident_id,
      action: choice,
      commander_name: val("actor"),
      reason: val("reason"),
      manual_confirmed: ($("confirmed") as HTMLInputElement).checked,
      ...(approve
        ? {
            confirmation_token: incident.routing.confirmation_token,
            route_id: incident.routing.route_id,
          }
        : {}),
    });
    if (seq !== version) return;
    ($("lookup") as HTMLInputElement).value = incident.incident_id;
    const scopeNote=approve?(incident.routing.response_plan?.route_review_only?" · 仅林道":" · 林道与模拟编组"):"";
    text("ticket", "已登记模拟决定 · " + r.state + scopeNote);
    text("evidenceReview","");
    incident = {...incident, state:r.state};
    controls();
    await audit();
  });
async function list() {
  const seq = version,
    r = await api("forest-health/anomalies?" + query());
  if (seq !== version) return;
  marks = r.anomalies;
  const comparison:SeasonComparison|null = r.comparison;
  text("seasons","同一快照记录两个季次后可比较相同网格。");
  if (comparison) {
    $("seasons").innerHTML = "<h3>" + esc(comparison.earlier) + " → " + esc(comparison.later) +
      "</h3><p>同格取最高复核优先级。缺记录不代表恢复，变化不代表确诊。</p>" +
      comparison.cells.map((c,i) => {
        const a=c.previous, b=c.current;
        const label=!a?"新记录":!b?"本季无有效记录":a===b?"持平":a>b?"优先级上升":"优先级下降";
        return btn("cell"+i, "格 " + c.row + " / " + c.col + "　" + esc(a) + " → " + esc(b) + "　" + label);
      }).join("");
    comparison.cells.forEach((c,i)=>action("cell"+i,()=>{
      const mark = marks.find(m=>m.anomaly_id===c.anomaly_id);
      if (mark) locate(mark.location);
    }));
  }
  const seasons = [
    ...new Set<string>(
      marks.map((m) => m.notes).filter((s) => /^\d{4}-\d{2}$/.test(s)),
    ),
  ].sort();
  text(
    "changes",
    seasons
      .map((s) => {
        const set = marks.filter((m) => m.notes === s);
        return (
          s +
          " · " +
          set.length +
          " 条，优先复核 " +
          set.filter((m) => m.priority === "P1").length +
          " 条"
        );
      })
      .join(" / ") || "暂无季次数据",
  );
  $("marks").innerHTML = marks.map((m,i) => {
    const cell = mission?.metrics.forest_revisits?.find((c:any) => c.anomaly_ids.includes(m.anomaly_id));
    const status = m.annotation_status === "rejected" ? "已排除" : m.annotation_status === "confirmed" ? "保留疑点" : "待核验";
    return '<article><b>' + esc(m.notes) + ' · ' + esc(m.priority) + ' · ' + status +
      (cell ? cell.planned ? ' · 已排入航线' : ' · 未覆盖' : '') + '</b><p>' + esc(m.evidence.join(" ")) +
      ' · ' + esc(m.location.map((n:number) => num(n,5))) + '</p>' + btn("loc"+i,"定位") +
      btn("keep"+i,"保留疑点") + btn("dismiss"+i,"排除") + '</article>';
  }).join("") || "暂无记录";
  marks.forEach((m, i) => {
    action("loc"+i, () => locate(m.location));
    for (const [prefix, status] of [["keep","confirmed"],["dismiss","rejected"]]) {
      action(prefix+i, async () => {
        const actor = val("reviewer").trim();
        if (!actor) throw Error("请填写模拟核验人");
        const snapshot = data.snapshot_id;
        await api("forest-health/anomalies/" + encodeURIComponent(m.anomaly_id) + "/review?" + query(),
          {actor, annotation_status:status}, "PATCH");
        if (data?.snapshot_id === snapshot) { invalidatePlan(); await list(); }
      });
    }
  });
  map();
}
action("list", list);
action("mark", async () => {
  if (!val("season") || !val("evidence").trim() || !val("uncertainty"))
    throw Error("填写季次、证据和不确定度");
  await api("forest-health/anomalies", {
    ...scope(),
    location: coordinates(),
    severity: val("severity"),
    uncertainty: +val("uncertainty"),
    notes: val("season"),
    evidence: [val("evidence")],
  });
  invalidatePlan();
  await list();
});
$("mission-mode").onchange = () => {
  ($("forest") as HTMLDetailsElement).open =
    val("mission-mode") === "forest_health";
  if (data && val("mission-mode") === "forest_health") list().catch(e => text("error",e));
};
for (const k of ["geo", "csv"])
  action(k, async () => {
    await list();
    const content =
      k === "geo"
        ? JSON.stringify({
            type: "FeatureCollection",
            features: marks.map((m) => ({
              type: "Feature",
              geometry: { type: "Point", coordinates: m.location },
              properties: {
                season: m.notes,
                priority: m.priority, annotation_status:m.annotation_status, uncertainty:m.uncertainty,
                evidence: m.evidence,
              },
            })),
          })
        : "season,longitude,latitude,priority,annotation_status,uncertainty\n" +
          marks
            .map((m) =>
              [m.notes.replace(/[^0-9-]/g, ""), ...m.location, m.priority, m.annotation_status, m.uncertainty].join(
                ",",
              ),
            )
            .join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([content]));
    a.download = "forest." + (k === "geo" ? "geojson" : "csv");
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
async function boot() {
  tab(0);
  controls();
  for (const id of ["plan", "compare", "study", "assess", "randomFire", "preview", "ask", "mcp", "ablate", "mark", "three", "heat", "list"])
    ($(id) as HTMLButtonElement).disabled = true;
  const { sectors } = await api("sectors");
  text("health", "服务已连接");
  const choices = sectors.filter((s: any) =>
    !["tianmushan", "daxinganling"].includes(s.id) || s.available);
  $("sector").innerHTML = sectors
    .map(
      (s: any) =>
        `<option value="${esc(s.id)}" ${s.available ? "" : choices.includes(s) ? "disabled" : "disabled hidden"}>${esc(s.name)}${s.available ? "" : " · 缺少快照"}</option>`,
    )
    .join("");
  const requested = new URLSearchParams(location.search).get("sector");
  const preferred = requested || "liangshan_4km";
  const entry = choices.find((s: any) => s.id === preferred);
  if ((requested || entry) && !entry?.available) {
    ($("sector") as HTMLSelectElement).selectedIndex = -1;
    text("region", "样区不可用");
    throw Error("SECTOR_NOT_READY · 所选样区未就绪，请选择有快照的样区。");
  }
  const selected = entry ?? choices.find((s: any) => s.available);
  if (!selected) throw Error("SECTOR_NOT_READY · 没有可用样区");
  ($("sector") as HTMLSelectElement).value = selected.id;
  if (selected.id.endsWith("_4km")) {
    ($("planner") as HTMLSelectElement).value = "risk_weighted_multi";
    ($("planner-uav-count") as HTMLSelectElement).value = "2";
  }
  await refresh();
}
boot().catch((e) => text("error", e));
