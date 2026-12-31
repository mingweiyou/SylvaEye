import {expect,it} from "vitest";
import {coverageView,coverageSummary,type CoverageStudy} from "./coverage";

const route = (n:number)=>({uav_id:"uav-"+n,waypoints:[],profile:[],energy_wh:400,return_wh:20,
  return_reserve_wh:200,distance_m:29000});
const first={routes:[route(1),route(2)],visited_count:8,covered_count:10,high_risk_visited:3,sortie_limit_m:32000,relay:{},fleet_energy_wh:800,min_remaining_wh:200};
const study:CoverageStudy={mission_id:"example",simulated:true,preview_only:true,risk_revision:0,
  planner:"risk_weighted_multi",high_risk_count:4,
  total_cells:12,uav_count:2,rounds:[first,{...first,routes:[route(2)],visited_count:10,covered_count:12,high_risk_visited:4,sortie_limit_m:8000,
  fleet_energy_wh:450,relay:{hover_wh:50,position_xyz:[0,1,2]}}],complete:false,remaining_cells:[[0,1],[0,2]],stop_reason:"COMM_OCCLUDED"};
it("sums separate flights and retains IDs when the other aircraft is idle",()=>{
  const all=coverageView(study,0,2);
  expect(all.map.routes.map(r=>r.uav_id)).toEqual(["uav-2","uav-2"]);
  expect(all.energy).toBe(1250);
  expect(all.sorties).toBe(3);
  expect(all.byCraft[1].distance).toBe(58000);
  expect(coverageView(study,2,1).map.routes).toEqual([]);
  expect(coverageSummary(study,2,1).html).toContain("本轮待命");
});
it("reports cumulative high-risk stops and per-round changes independently of camera coverage",()=>{
  expect(coverageSummary(study,0,0).map.weighted).toBe(true);
  expect(coverageSummary(study,0,0).map.aggregate).toBe(true);
  expect(coverageSummary(study,1,0).html).toContain("高危到点 3 / 4");
  const second=coverageSummary(study,2,2);
  expect(second.html).toContain("本轮新增 1 格");
  expect(second.html).toContain("8 km");
  expect(second.html).not.toContain("1 号机");
  expect(second.map.aggregate).toBe(false);
  expect(coverageSummary({...study,planner:"uniform_single"},0,0).map.weighted).toBe(false);
});
it("does not equate camera coverage with an exhaustive visit",()=>{
  const summary=coverageSummary(study,0,0);
  expect(summary.status).toContain("未排入 2 格");
  expect(summary.map.remaining).toEqual(study.remaining_cells);
  expect(summary.html).toContain("扫描范围 12 / 12");
  expect(summary.html).toContain("到点 10 / 12");
});
