import type { FlightRoute } from "./routeProfile";
import type { Relay } from "./routeLinks";

export type SortieRoute = FlightRoute & {
  distance_m: number;
  energy_wh: number;
  return_wh: number;
  return_reserve_wh: number;
};
export type CoverageRound = {
  routes: SortieRoute[];
  relay: Relay & {hover_wh?: number; return_reserve_wh?: number};
  visited_count: number;
  covered_count: number;
  high_risk_visited: number;
  sortie_limit_m: number;
  fleet_energy_wh: number;
  min_remaining_wh: number;
};
export type CoverageStudy = {
  mission_id: string;
  risk_revision: number;
  uav_count: number;
  total_cells: number;
  planner: "risk_weighted_multi" | "uniform_single";
  high_risk_count: number;
  rounds: CoverageRound[];
  complete: boolean;
  stop_reason: string | null;
  remaining_cells: [number, number][];
  simulated: true;
  preview_only: true;
};
export type CoverageMap = {
  transfers?:boolean; aggregate:boolean; weighted:boolean; focusRisk?:boolean;
  routes: (SortieRoute & {relay: Relay})[]; remaining: [number, number][];
};
export const surveyColor = (id:number) => ["#006e88","#b34b04","#743ab5"][id-1] ?? craftColor(id);
export const craftColor = (id:number) =>
  ["#1ce8ef", "#ffdb49", "#eab0ff"][id-1] ?? `hsl(` + ((id*137)%360) + " 95% 72%)";
export const fleetLabel = (n:number) => ["","单机","双机","三机"][n] ?? n+" 机";

export function coverageView(study:CoverageStudy, round:number, aircraft:number) {
  const rounds = round ? [study.rounds[round-1]] : study.rounds;
  const last = rounds[rounds.length-1];
  const routes = rounds.flatMap(r=>r.routes);
  const byCraft = Array.from({length:study.uav_count},(_,i)=>{
    const flights = routes.filter(r=>r.uav_id==="uav-"+(i+1));
    return {
      number:i+1, count:flights.length,
      distance: flights.reduce((n,r)=>n+r.distance_m,0),
      spent: flights.reduce((n,r)=>n+r.energy_wh,0),
      reserve: flights.length ? Math.min(...flights.map(r=>r.return_reserve_wh)) : null
    };
  });
  const map:CoverageMap = {
    aggregate: !round, weighted:study.planner==="risk_weighted_multi",
    routes:rounds.flatMap(round=>round.routes
      .filter(r=>!aircraft || r.uav_id==="uav-"+aircraft)
      .map(r=>({...r,relay:round.relay}))),
    remaining:round ? [] : study.remaining_cells,
  };
  return {map, byCraft, last, sorties:routes.length,
    energy:rounds.reduce((n,r)=>n+r.fleet_energy_wh,0),
    reserve:Math.min(...rounds.map(r=>r.min_remaining_wh))};
}

export const coverageMarkup = `
<div class="routeActions scopeActions">
<button id="fleet" aria-pressed="false">单次飞行航线</button>
<button id="allRoutes" aria-pressed="false">全部航线</button>
<span id="scopeLabel" role="status"></span>
</div>
<div id="coveragePanel" hidden>
<div class="routeActions">
<div class="spanActions"><button id="prevRound" aria-label="上一轮">‹</button>
<select id="round" aria-label="换电轮次"></select><button id="nextRound" aria-label="下一轮">›</button></div>
<select id="roundCraft" aria-label="多轮航线机号"></select>
</div><div class="routeActions coverageSwitches">
<label class="transferSwitch" id="focusRiskLabel"><input id="focusRisk" type="checkbox" checked>突出高危</label>
<label class="transferSwitch"><input id="transfers" type="checkbox">显示出返程</label>
<span id="coverageStatus"></span></div>
<div id="coverageDetail" aria-live="polite"></div>
</div>`;

export function coverageSummary(study:CoverageStudy, round:number, aircraft:number) {
  const v = coverageView(study,round,aircraft);
  const {last}=v;
  const reason:Record<string,string> = {COMM_OCCLUDED:"余下航段通视未通过", INSUFFICIENT_ENERGY:"返程或中继预算不足",
    ROUND_LIMIT:"达到试算轮次上限", RANGE_EXCEEDED:"超过航程上限", NO_PROGRESS:"没有新增可达航点"};
  const cards=v.byCraft.filter(c=>!aircraft || aircraft===c.number).map(c=>`<div class="craftStat" style="--craft:${surveyColor(c.number)}">
    <b>${c.number} 号机</b> ${c.count ? `· ${c.count} 架次 · ${(c.distance/1000).toFixed(1)} km
    <div>${round?"本轮":"累计"}耗电 ${c.spent.toFixed(1)} Wh · 最少余 ${c.reserve!.toFixed(1)} Wh</div>` : "· 本轮待命"}</div>`).join("");
  const status=study.complete ? (round && last.visited_count<study.total_cells ? "后续待巡 "+(study.total_cells-last.visited_count)+" 格" : "全图已排入计划") :
    "未排入 "+study.remaining_cells.length+" 格 · "+(reason[study.stop_reason ?? ""] ?? "需复核");
  const high = study.high_risk_count;
  const priority = high>0 ? `<div class="priorityRow"><b>高危到点 ${last.high_risk_visited} / ${high}</b>
    <span>${round ? "本轮新增 "+(last.high_risk_visited-(study.rounds[round-2]?.high_risk_visited??0))+" 格" :
    "首轮 "+study.rounds[0].high_risk_visited+" 格"}</span></div>
    <progress aria-label="累计高危到点" max="${high}" value="${last.high_risk_visited}"></progress>` : "";
  const shorter = round && last.sortie_limit_m<32000 ?
    `<div>本轮为满足通视要求，含返航上限缩短至 ${last.sortie_limit_m/1000} km / 机</div>` : "";
  const html=`<div class="coverageTotals">${round ? "全队截至第 "+round+" 轮" : "全机组合计"} · 到点 ${last.visited_count} / ${study.total_cells} 格
    · 扫描范围 ${last.covered_count} / ${study.total_cells} 格</div>${priority}${shorter}
    <div class="craftStats">${cards}</div>
    <div>全队${round ? "本轮" : "累计"} ${v.sorties} 架次 · 含中继耗电 ${v.energy.toFixed(1)} Wh · 单电池最低余量 ${v.reserve.toFixed(1)} Wh</div>`;
  return {html,status,map:v.map};
}
