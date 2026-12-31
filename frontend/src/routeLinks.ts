import type { CoverageMap } from "./coverage";
import type { FlightRoute, RouteView, Sample } from "./routeProfile";

export const relayed = (p: Sample) => p.link.los && p.link.status === "RELAY_TWO_HOP_CLEAR";
export const direct = (p: Sample) => p.link.direct_margin_m ?? (relayed(p) ? undefined : p.link.min_margin_m);
export const blind = (p: Sample) => (direct(p) ?? Infinity) < 0;

export type Relay = { relay_available?: boolean; position_xyz?: number[] | null };
export type LinkOverlay = {
  stretches: number[][][];
  relays: number[][];
  blocked: number;
  restored: number;
};

// Each leg's last sample is its waypoint. Match the two patrol endpoints
// from opposite ends so hidden outbound/return legs don't leak onto the map.
function patrolOnly({waypoints, profile}: FlightRoute) {
  if (waypoints.length < 3) return [];
  const matches = (p: Sample, target: number[]) =>
    p.xyz[0] === target[0] && p.xyz[1] === target[1];
  const first = profile.findIndex(p => matches(p, waypoints[1]));
  if (first < 0) return [];
  let last = profile.length - 1;
  while (last >= first && !matches(profile[last], waypoints[waypoints.length-2])) last--;
  return profile.slice(first, last + 1);
}

export function routeLinks(plan: {routes: FlightRoute[]; relay?: Relay}, view: RouteView, overview?: CoverageMap) {
  const result: LinkOverlay = {stretches: [], relays: [], blocked: 0, restored: 0};
  function collect(samples: Sample[], relay?: Relay) {
    let stretch: number[][] | undefined;
    let usesRelay = false;
    for (const p of samples) {
      if (!blind(p)) {
        stretch = undefined;
        continue;
      }
      if (!stretch) result.stretches.push(stretch = []);
      stretch.push(p.xyz);
      result.blocked++;
      if (relayed(p)) {
        result.restored++;
        usesRelay = true;
      }
    }
    const xyz = relay?.position_xyz;
    if (usesRelay && relay?.relay_available && xyz?.length === 3 && xyz.every(Number.isFinite)
        && !result.relays.some(pos => pos[0] === xyz[0] && pos[1] === xyz[1])) {
      result.relays.push(xyz);
    }
  }
  if (overview) {
    for (const route of overview.routes)
      collect(overview.transfers ? route.profile : patrolOnly(route), route.relay);
  } else if (view.fleet) {
    for (const route of plan.routes) collect(route.profile, plan.relay);
  } else {
    collect(plan.routes[view.craft].profile.slice(view.first, view.last + 1), plan.relay);
  }
  return result.blocked ? result : undefined;
}
