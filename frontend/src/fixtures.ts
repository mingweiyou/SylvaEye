export const offlineFixture = {
  simulated: true,
  teaching_example: true,
  snapshot_id: 'liangshan_teaching_v1',
  source_freshness: { dem: { status: 'historical', source_mode: 'snapshot' }, weather: { status: 'historical', source_mode: 'snapshot' } },
  terrain: { min_elevation_m: 1000, max_elevation_m: 1260, grid_spacing_m: 30 },
  risk_grid: [[0.18, 0.42, 0.68, 0.82], [0.22, 0.51, 0.74, 0.9], [0.12, 0.38, 0.6, 0.76], [0.08, 0.28, 0.48, 0.7]],
  fire_points: [{ longitude: 102.1, latitude: 27.1, confidence: 0.91 }],
  roads: [],
  water_points: [],
  algorithm_version: 'offline-fixture-v1',
}

export const offlinePatrol = { simulated: true, metrics: { coverage_rate: 0.62, total_energy_wh: 128, los_pass_rate: 0.94, min_remaining_wh: 472 }, gsd_m_px: 0.0923, agl_m: 100, routes: [], warnings: ['教学离线 fixture，无实时航线'] }
export const offlineIncident = { simulated: true, triage: { verdict: 'RECHECK_NEEDED', inputs: { delta_t_c: null, smoke_conf: null } }, spread: { '15': null, '30': null, '60': null }, routing: { status: 'NO_SAFE_ROUTE', route: null, route_id: null, confirmation_token: null, eta_min: null, warnings: ['离线数据无安全路线'] }, state: 'ASSESSED', incident_id: 'offline-incident', warnings: ['离线教学数据'] }
