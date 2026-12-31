import { describe, expect, it } from "vitest";
import { direct, linkSummary, nextBlind, weakestDirect } from "./linkDemo";
import type { Sample } from "./routeProfile";
import { routeLinks } from "./routeLinks";

const point = (m:number,original?:number):Sample => ({
  xyz:[0,0,200], terrain_m:100, agl_m:100, gsd_m_px:0.092,
  link:{los:m>=0, min_margin_m:m, direct_margin_m:original,
    status:original!==undefined ? "RELAY_TWO_HOP_CLEAR" : m<0 ? "COMM_OCCLUDED" : "LOS_CLEAR"}
});

describe("visible communication layer", () => {
  const view = {craft:0, fleet:false, first:0, last:0, gaps:false};
  const relay = {relay_available:true,position_xyz:[30,20,280]};
  const profile = [point(0),point(10,-8),point(12,-4),point(3),point(-3)];
  const route = {profile,waypoints:[[0,0,200]],uav_id:"uav-1"};
  const plan = {routes:[route],relay};
  it("only marks the selected span and keeps separated blind runs apart", () => {
    expect(routeLinks(plan,view)).toBeUndefined();
    expect(routeLinks(plan,{...view,first:4,last:4})).toMatchObject({blocked:1,restored:0,relays:[]});
    const layer = routeLinks(plan,{...view,fleet:true});
    expect(layer).toMatchObject({blocked:3,restored:2,relays:[relay.position_xyz]});
    expect(layer?.stretches.map(s=>s.length)).toEqual([2,1]);
  });
  it("never invents a relay or infers a blind point from an unknown direct margin", () => {
    const p = point(1,-3);
    delete p.link.direct_margin_m;
    expect(routeLinks({routes:[{...route,profile:[p]}],relay},view)).toBeUndefined();
    expect(routeLinks({...plan,relay:{...relay,relay_available:false}},{...view,fleet:true})?.relays).toEqual([]);
  });
  it("follows each sortie's relay and excludes hidden base transfers", () => {
    const xyz=(x:number)=>[x,0,200];
    const sortie = {
      ...route, distance_m:40, energy_wh:30,return_wh:10,return_reserve_wh:570,
      waypoints:[xyz(0),xyz(2),xyz(4),xyz(0)],relay,
      profile:[1,2,3,4,3,2,1,0].map((x,i)=>({...([0,5].includes(i)?point(2,-1):point(3)),xyz:xyz(x)}))
    };
    const map={aggregate:true,weighted:true,routes:[sortie],remaining:[]};
    expect(routeLinks(plan,view,map)).toBeUndefined();
    const second={...sortie,relay:{relay_available:true,position_xyz:[50,0,220]},
      profile:sortie.profile.map((p,i)=>i===2?{...p,link:point(5,-1).link}:p)};
    expect(routeLinks(plan,view,{...map,routes:[sortie,second]})).toMatchObject({
      blocked:1,relays:[second.relay.position_xyz]
    });
    expect(routeLinks(plan,view,{...map,transfers:true,routes:[sortie,second]})).toMatchObject({
      blocked:5,relays:[relay.position_xyz,second.relay.position_xyz]
    });
  });
});
const summary = (profile:Sample[]) => linkSummary([{profile,waypoints:[[0,0,200]],uav_id:"uav-1"}]);

describe("original LOS on the planned route",()=>{
  it("counts recovered points once and keeps exactly zero clear",()=>{
    const points = [point(0),point(-0.01),point(72,-46)];
    expect(weakestDirect(points)).toBe(2);
    expect(summary(points)).toBe("直连受阻 2 点 · 中继恢复 1 点");
    expect(summary([point(0)])).toBe("本航线直连全通");
  });
  it("jumps between continuous stretches and wraps around",()=>{
    const points = [point(-3),point(21,-1),point(0),point(0,-9)];
    expect(nextBlind(points,0)).toBe(3);
    expect(nextBlind(points,3)).toBe(0);
    expect(nextBlind([point(0)],0)).toBeUndefined();
  });
  it("never uses a restored margin as a missing direct measurement",()=>{
    const p = point(5,-3);
    delete p.link.direct_margin_m;
    expect(direct(p)).toBeUndefined();
    expect(summary([p])).toBe("缺少直连记录");
  });
});
