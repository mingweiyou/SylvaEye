import { describe, expect, it } from "vitest";
import { measureRoute, weakest, nearestSample, type Sample } from "./routeProfile";

const point = (x: number, y: number, m: number): Sample => ({
  xyz: [x, y, 2000 + x], terrain_m: 1900 + x, agl_m: 100, gsd_m_px: 0.092,
  link: { min_margin_m: m, los: m >= 0, status: m < 0 ? "COMM_OCCLUDED" : "LOS_CLEAR" },
});

describe("distance-based flight profile", () => {
  it("tracks horizontal metres from base through return without bridging a corner", () => {
    const profile = [point(300,400,0), point(300,0,4), point(0,0,1)];
    const track = measureRoute({ waypoints:[[0,0,2000]], profile, uav_id:"a" });
    expect(track.metres).toEqual([500,900,1200]);
    expect(nearestSample(track.metres,track.spans[0],805)).toBe(1);
    expect(weakest(profile,track.spans[0])).toBe(0);
  });
  it("never drops a sample or a narrow outage at a section boundary", () => {
    const profile = Array.from({length:450},(_,i)=>point((i+1)*25,0,i===199 ? -0.01 : 1));
    const track = measureRoute({ waypoints:[[0,0,2000]], profile, uav_id:"a" });
    expect(track.spans).toEqual([{first:0,last:199},{first:199,last:399},{first:399,last:449}]);
    expect(weakest(profile,track.spans[0])).toBe(199);
    expect(weakest(profile,track.spans[1])).toBe(199);
    expect(nearestSample(track.metres,track.spans[1],0)).toBe(199);
    expect(nearestSample(track.metres,track.spans[1],1e5)).toBe(399);
  });
});
