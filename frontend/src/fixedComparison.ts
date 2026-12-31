export type FixedLimit = {
  x: number;
  y: number;
  dem_m: number;
  agl_m: number;
  flight_altitude_m: number;
  origin_dem_m: number;
  leg_distance_m: number;
  leg_agl_m: number[];
  gsd_m_px: number | null;
  saved: false;
};

export function isFixedLimit(code: string, value: unknown): value is FixedLimit {
  const d = value as Partial<FixedLimit> | null;
  if (!d || d.saved !== false || typeof d.agl_m !== "number") return false;
  const blocked = (code === "THERMAL_GSD_BLUR" && d.agl_m > 180) ||
    (code === "TERRAIN_COLLISION_RISK" && d.agl_m < 40);
  return blocked && [d.x, d.y, d.dem_m, d.agl_m, d.flight_altitude_m,
    d.origin_dem_m, d.leg_distance_m].every(Number.isFinite) &&
    (d.gsd_m_px === null || Number.isFinite(d.gsd_m_px)) &&
    Array.isArray(d.leg_agl_m) && d.leg_agl_m.length >= 2 &&
    d.leg_agl_m.every(Number.isFinite) && d.leg_agl_m.at(-1) === d.agl_m;
}

// Plot only the sampled portion of this leg. No extrapolation beyond the first rejection.
export function fixedCard(d: FixedLimit): string {
  const high = d.agl_m > 180;
  const limit = high ? 180 : 40;
  const delta = Math.abs(d.agl_m - limit);
  const diff = delta < 0.01 ? "不足 0.01" : delta.toFixed(2);
  const samples = d.leg_agl_m;
  const min = Math.min(limit, ...samples);
  const max = Math.max(limit, ...samples);
  const y = (height: number) => 74 - 58 * (height - min) / (max - min);
  const points = samples.map((h,i) => (8 + 268 * i / (samples.length - 1)) + "," + y(h));
  const gsd = d.gsd_m_px == null ? "不可计算" : d.gsd_m_px.toFixed(3) + " m/px";
  return `<article class="fixedCard" role="status">
    <strong>定高对照 · 离地高度${high ? "过高" : "过低"}</strong>
    <div class="fixedValue"><b>${d.agl_m.toFixed(2)} m</b> ${high ? "超过上限" : "低于下限"} ${diff} m</div>
    <p>飞行海拔固定在 ${d.flight_altitude_m.toFixed(2)} m。此处地面海拔为 ${d.dem_m.toFixed(2)} m，${high ? "地势降低，离地高度增大" : "地势升高，离地间距不足"}。</p>
    <svg viewBox="0 0 340 88" role="img" aria-label="越界航段离地高度，虚线为${limit}米限制">
      <path d="M8 ${y(limit)} H285" stroke="#b54525" stroke-dasharray="5 4"/>
      <text x="290" y="${y(limit)+4}" fill="#973417" font-size="13">${limit} m</text>
      <polyline points="${points.join(" ")}" fill="none" stroke="#126b5b" stroke-linejoin="round" stroke-width="2.5"/>
      <circle cx="276" cy="${y(d.agl_m)}" r="5" fill="#c33c18" stroke="white"/>
    </svg>
    <div class="fixedLabels"><span>段起点 · 离地 ${samples[0].toFixed(2)} m</span><span>越界点 · 距段起点 ${d.leg_distance_m.toFixed(1)} m</span></div>
    <p>该点 GSD ${gsd}。对照已停止，未创建任务。</p>
    <button id="tryTerrain">切换 DEM 仿地并重新规划</button>
  </article>`;
}
