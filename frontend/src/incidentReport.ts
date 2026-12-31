import type {FireAssessment, IncidentPlan} from "./api";

const esc=(v:unknown)=>String(v??"缺失").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
const n=(v:unknown,d=1)=>typeof v==="number" && Number.isFinite(v)?v.toFixed(d):"—";
const point=(v?:number[])=>v?.map(x=>n(x,5)).join(", ")??"—";
const statuses:Record<IncidentPlan["status"],string>={
  REVIEW_ONLY:"建议复拍",NO_RESPONSE:"保留记录",NO_ROUTE:"无可用安全路线",BLOCKED:"审批受阻",
  UNREGISTERED:"资源未登记",SHORTAGE:"资源有缺口",REVIEW_READY:"模拟编组待复核"
};
export function reportHtml(f:FireAssessment) {
  const t=f.triage, a=t.inputs, e=t.environment, source=t.telemetry, r=f.routing;
  const p=r.response_plan!, review=t.visual_review;
  const alarm=t.verdict==="CONFIRMED_WILDFIRE";
  const origin=source ? `随航模拟遥测 · ${esc(source.uav_id)} · 第 ${source.sequence+1} 个航点 · AGL ${n(source.agl_m)} m`
    : t.agent_call_id ? "智能体预览转入 · 演练输入" : "手动演练输入";
  const full=r.fire_path;
  const water=r.water_point, props=water?.properties;
  const kind=props?.water==="reservoir"||props?.landuse==="reservoir"?"水库":props?.water==="pond"?"池塘":"水系要素";
  const spread=f.spread.spread;
  const timeline=spread ? `<div class="fireTimes">${(["15","30","60"] as const).map(m=>
    `<div>${m} min<strong>${n(spread[m]?.properties?.area_ha,2)} ha</strong></div>`).join("")}</div>`
    : "<p>气象证据不全，无法计算 15 / 30 / 60 分钟包络。</p>";
  const geo=r.route?.geometry as {coordinates?:number[][]}|undefined;
  const pts=geo?.coordinates;
  const same=r.distance_m!=null && r.baseline_distance_m!=null && Math.abs(r.distance_m-r.baseline_distance_m)<0.05;
  const table=p.required?`<table><thead><tr><th>资源</th><th>登记</th><th>需求</th><th>拟配</th><th>缺口</th></tr></thead><tbody>${(["vehicles","personnel","equipment"] as const).map((k,i)=>
    `<tr><th>${["车辆","人员","装备"][i]}</th><td>${r.resource_review?.resources?.[k]??"—"}</td><td>${p.required?.[k]}</td><td>${p.proposed?.[k]??"—"}</td><td>${p.shortfall?.[k]??"—"}</td></tr>`).join("")}</tbody></table>`:"";
  return `<article class="fireReport">
  <div class="fireFinding ${alarm?"alarm":""}"><b>火情分析报告 · ${esc(p.conclusion)}</b>
  <p>${esc(t.reason)}。</p>
  <small>${esc(t.verdict)} · 教学近似</small></div>
  ${review?`<section class="visualRecord"><b>人工影像复核 · ${({fire:"确认明火",false_alarm:"排除明火",recheck:"仍需补拍"})[review.decision]}</b>
    <p>初筛　${esc(review.initial_verdict)}<br>${esc(review.reviewer)} · ${esc(review.reviewed_at)}<br>依据　${esc(review.reason)}</p>
    <small>${review.media_type==="local_image"?"本地图片":"本地视频截帧"} · 画面摘要 ${esc(review.frame_sha256.slice(0,16))}… · 未核验来源</small></section>`:""}
  <h3>01　双光模拟遥测与环境</h3>
  <p>${origin}<br>经纬度　${point(a?.location)}</p>
  <dl><dt>红外温升</dt><dd>${n(a?.delta_t_c)} °C</dd><dt>可见光烟羽</dt><dd>${n(a?.smoke_conf,2)}</dd>
  <dt>快照风速</dt><dd>${n(e?.wind_speed_mps,2)} m/s</dd><dt>阵风</dt><dd>${n(a?.wind_ms)} m/s</dd>
  <dt>风向</dt><dd>${n(a?.wind_dir_deg)}°</dd><dt>DEM 坡度</dt><dd>${n(a?.slope_deg)}°</dd></dl>
  <p>明火告警要求温升 ≥ 80°C 且烟羽 ≥ 0.55。温升 &lt; 40°C 且烟羽 &lt; 0.20 倾向裸岩误报，其余需复核。</p>
  <h3>02　${alarm?"蔓延包络":"假设起火的对照包络"}</h3>${timeline}
  ${spread?`<p>按快照阵风与坡度计算，包络向 ${n(f.spread.parameters?.downwind_deg,0)}° 偏移，长半轴每分钟增长 ${n(f.spread.parameters?.semi_major_rate_m_min)} m。面积为完整包络，可能超出地图边界。</p>`:""}
  <p>教学近似，不能用于现场预测。</p>
  <h3>03　应急处置方案 · 教学模拟</h3>
  <b class="firePlanState">${statuses[p.status]}</b>
  ${p.required?`<p>需求 ${p.teams_required} 组 · 库存可组 ${p.teams_available??"—"} 组 · 本次拟配 ${p.teams_proposed} 组</p>${table}<p>${esc(p.assumption)}</p>`:""}
  <ol>${p.steps.map(step=>`<li>${esc(step)}</li>`).join("")}</ol>
  ${alarm?`<h3>04　OSM 林道与水源</h3>
  <p>巡护基站　${point(r.station?.location)}<br>按 ${r.screen_minutes} min 包络筛路 · 路网 ${r.road_count??"—"} 段，排除 ${r.excluded_road_count??"—"} 段<br>水系 ${r.water_count??"—"} 处，其中水库 ${r.reservoir_count??"—"} 处</p>
  ${full?`<b>巡护基站 → 林道交接点 → 火源点 · 模拟全程 ${n(full.properties.total_m)} m</b>
  <p>火源点　${point(full.geometry.coordinates.at(-1))}<br>林道段（含接入） ${n(r.distance_m)} m · 地形推演段 ${n(full.properties.terrain_m)} m<br>紫色虚线为地形推演，进入火势包络，不可通行。仅林道段参与模拟审批和估时。</p>`:""}
  ${pts?.length?`<b>${same?"筛选后与原路等长":"避险绕行候选路径"} · ${n(r.distance_m)} m</b>
  <p>原路 ${n(r.baseline_distance_m)} m · 林道估时 ${n(r.eta_min)} min（按 3 m/s）<br>模拟接入段　${n(r.station_gap_m)} m，已计入总路程<br>林道交接点　${point(pts.at(-1))}<br>交接点距包络　${n(r.perimeter_gap_m)} m，后续无已核验路径</p>`:"<p>无可用安全路线，到达时间不可判定。</p>"}
  <p>${water?`候选${kind}　${point(water.location)}<br>林道交接点至邻近路点 ${n(water.network_m)} m，路点距水系 ${n(water.gap_m)} m。末段未验证。`:"未找到可达的候选水源。"}
  <br>从无人机起降基站出发，虚线接入段为教学假设，未核验实际通行与取水条件。</p>
  <small>${esc(r.status)}　${esc(r.warnings?.join(" · ")??"")}</small>`:""}
  <details><summary>数据来源与事件编号</summary>
  <p>快照　${esc(f.snapshot_id)}<br>快照时间　${esc(e?.snapshot_time)}<br>天气　${esc(e?.weather_source)} · ${esc(e?.observed_at)}<br>路网　${esc(e?.osm_attribution)} · ${esc(e?.osm_status)}<br>事件　${esc(f.incident_id)}
  ${source?`<br>任务　${esc(source.mission_id)}<br>遥测记录　${esc(source.recorded_at)}`:""}
  ${t.agent_call_id?`<br>研判调用　${esc(t.agent_call_id)}`:""}</p></details>
  <p>纯软件教学仿真 · 双指标规则 · 未接入真实传感器，未调度资源。</p></article>`;
}

export function downloadReport(f:FireAssessment, canvas:HTMLCanvasElement, minute:string, legend:string) {
  const page=`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>林翼智巡 · 火情分析与处置方案</title>
  <style>body{max-width:780px;margin:24px auto;padding:0 18px;color:#163932;font:16px/1.7 system-ui;overflow-wrap:anywhere}h3{border-top:1px solid #bdd1c9;padding-top:12px}img{width:100%;max-width:570px}table{width:100%;text-align:center;border-collapse:collapse}td,th{border:1px solid #b6cbc3}dl{display:grid;grid-template-columns:repeat(4,1fr)}dd{margin:0;font-weight:bold}.fireTimes{display:flex;justify-content:space-around;background:#edf6f1;padding:12px}strong{display:block}.fireFinding{background:#f4f3e6;padding:12px}figure,table,dl{break-inside:avoid}h3{break-after:avoid}</style>
  <h2>林翼智巡 · 火情分析与模拟处置</h2>${reportHtml(f).replace("<details>","<details open>")}
  <figure><img alt="本次研判地图" src="${canvas.toDataURL("image/png")}"><figcaption>地图显示 ${esc(minute)} min · ${esc(legend)}</figcaption></figure></html>`;
  const url=URL.createObjectURL(new Blob([page],{type:"text/html;charset=utf-8"}));
  const link=document.createElement("a");
  link.href=url; link.download="火情报告-"+f.incident_id+".html";
  link.click(); setTimeout(()=>URL.revokeObjectURL(url),5000);
}
