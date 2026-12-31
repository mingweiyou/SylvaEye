import { expect, test } from "vitest";
import { isFixedLimit, fixedCard, type FixedLimit } from "./fixedComparison";

const low: FixedLimit = {
  saved:false, x:30, y:0, origin_dem_m:1100, dem_m:1161, flight_altitude_m:1200,
  agl_m:39, gsd_m_px:0.036, leg_agl_m:[100,39], leg_distance_m:30,
};

test("rising terrain describes loss of clearance and stops at the failing point", () => {
  expect(isFixedLimit("TERRAIN_COLLISION_RISK",low)).toBe(true);
  expect(fixedCard(low)).toContain("低于下限 1.00 m");
  expect(fixedCard({...low,agl_m:-1,leg_agl_m:[100,-1],gsd_m_px:null})).toContain("不可计算");
});

test("other guards, exact boundaries and incomplete profiles are not fixed-height failures", () => {
  for (const [agl_m,code] of [[40,"TERRAIN_COLLISION_RISK"],[180,"THERMAL_GSD_BLUR"]] as const)
    expect(isFixedLimit(code,{...low,agl_m,leg_agl_m:[100,agl_m]})).toBe(false);
  expect(isFixedLimit("THERMAL_GSD_BLUR",{agl_m:220})).toBe(false);
  expect(isFixedLimit("RISK_UNAVAILABLE",low)).toBe(false);
  for (const patch of [{saved:true},{x:NaN},{leg_agl_m:[100]},{leg_agl_m:[50,38]}])
    expect(isFixedLimit("TERRAIN_COLLISION_RISK",{...low,...patch})).toBe(false);
});
