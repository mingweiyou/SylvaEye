import { describe, expect, it, vi } from 'vitest'
import { planOriginalPatrol, createManualAnomaly, fetchManualAnomalies, fetchConsoleOverview, planPatrol, reviewManualAnomaly, updateManualAnomaly, type ManualAnomalyCreateRequest, type ManualAnomalyRecord, type ManualAnomalyReviewRequest, type ManualAnomalyPatchRequest, type SectorsResponse } from './api'

describe('API contracts', () => {
  it('includes explicit unavailable sectors without inventing snapshots', () => {
    const unavailable = { id: 'tianmushan', name: '天目山', captured_at: null, snapshot_id: null, available: false, teaching_example: null, verified_source: null, status: 'not_available' } as const
    const response: SectorsResponse = {
      sectors: [unavailable],
      request_id: 'test-request',
      algorithm_version: '0.1.0-scaffold',
      data_freshness: 'unavailable',
    }
    expect(response.sectors[0].snapshot_id).toBeNull()
    expect(response.sectors[0].available).toBe(false)
    expect(response.sectors[0].status).toBe('not_available')
  })
  it('preserves API error details for teaching responses', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 422, json: async () => ({ error: { code: 'TERRAIN_COLLISION_RISK', message: 'unsafe simulated profile', details: { simulated_agl_min_m: 18, simulated_agl_max_m: 135 } } }) })
    vi.stubGlobal('fetch', fetchMock)
    await expect(planPatrol({ sector_id: 'test-sector', snapshot_id: 'test-snapshot', agl_m: 100, uav_count: 1, mission_mode: 'wildfire', flight_mode: 'fixed_altitude' })).rejects.toMatchObject({ status: 422, code: 'TERRAIN_COLLISION_RISK', details: { simulated_agl_min_m: 18, simulated_agl_max_m: 135 } })
    vi.unstubAllGlobals()
  })
})

describe('console overview API', () => {
  it('requests the current sector and snapshot and returns mission/incident data', async () => {
    const overview = { sector_id: 'forest-1', snapshot_id: 'snap-1', missions: [{ mission_id: 'mission-1', status: 'planned', uav_count: 1, created_at: '2026-12-11T00:00:00Z', metrics: {}, routes: [], latest_telemetry: [] }], incidents: [], request_id: 'request-1', algorithm_version: 'v1' }
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => overview })
    vi.stubGlobal('fetch', fetchMock)
    const result = await fetchConsoleOverview('forest-1', 'snap-1')
    expect(result.missions[0].mission_id).toBe('mission-1')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/console/overview?sector_id=forest-1&snapshot_id=snap-1')
    vi.unstubAllGlobals()
  })
})

describe('manual forest-health anomaly API', () => {
  it('uses the current sector and snapshot for list and review operations', async () => {
    const anomaly: ManualAnomalyRecord = {
      anomaly_id: 'anomaly-1', sector_id: 'liangshan-teaching', snapshot_id: 'liangshan_teaching_v1',
      location: [102.1, 27.1], severity: 'high', uncertainty: 0.4, evidence: ['人工观察'], notes: '现场复核',
      priority: 'P2', annotation_status: 'pending_review', assessment_type: 'suspected_anomaly_manual_review', classification_notice: '未进行自动识别或诊断',
    }
    const response = { anomalies: [anomaly], sector_id: anomaly.sector_id, snapshot_id: anomaly.snapshot_id, request_id: 'test' }
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => response })
    vi.stubGlobal('fetch', fetchMock)

    const listed = await fetchManualAnomalies(anomaly.sector_id, anomaly.snapshot_id)
    expect(listed.anomalies[0].anomaly_id).toBe('anomaly-1')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/forest-health/anomalies?sector_id=liangshan-teaching&snapshot_id=liangshan_teaching_v1')

    const review: ManualAnomalyReviewRequest = { annotation_status: 'confirmed', actor: '教学模拟核验员' }
    await reviewManualAnomaly(anomaly.anomaly_id, anomaly.sector_id, anomaly.snapshot_id, review)
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/forest-health/anomalies/anomaly-1/review?sector_id=liangshan-teaching&snapshot_id=liangshan_teaching_v1')
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual(review)
    vi.unstubAllGlobals()
  })

  it('patches edited manual anomaly fields within the selected scope', async () => {
    const patch: ManualAnomalyPatchRequest = { severity: 'critical', uncertainty: 0.2, evidence: ['更新后的人工观察'], notes: '复核补充', actor: '教学模拟记录员' }
    const anomaly: ManualAnomalyRecord = { anomaly_id: 'anomaly-1', sector_id: 'liangshan-teaching', snapshot_id: 'liangshan_teaching_v1', location: [102.1, 27.1], severity: 'critical', uncertainty: 0.2, evidence: ['更新后的人工观察'], notes: '复核补充', priority: 'P1', annotation_status: 'pending_review', assessment_type: 'suspected_anomaly_manual_review', classification_notice: '未进行自动识别或诊断' }
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ anomaly, request_id: 'test' }) })
    vi.stubGlobal('fetch', fetchMock)
    const result = await updateManualAnomaly(anomaly.anomaly_id, anomaly.sector_id, anomaly.snapshot_id, patch)
    expect(result.anomaly.priority).toBe('P1')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/forest-health/anomalies/anomaly-1?sector_id=liangshan-teaching&snapshot_id=liangshan_teaching_v1')
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual(patch)
    vi.unstubAllGlobals()
  })

  it('posts typed manual fields for record creation', async () => {
    const payload: ManualAnomalyCreateRequest = { sector_id: 'liangshan-teaching', snapshot_id: 'liangshan_teaching_v1', location: [102.1, 27.1], severity: 'medium', uncertainty: 0.5, evidence: ['人工观察'], notes: '', actor: '教学模拟记录员' }
    const created: ManualAnomalyRecord = { ...payload, anomaly_id: 'new-id', priority: 'P3', annotation_status: 'pending_review', assessment_type: 'suspected_anomaly_manual_review', classification_notice: '未进行自动识别或诊断' }
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ anomaly: created, request_id: 'test' }) })
    vi.stubGlobal('fetch', fetchMock)
    const result = await createManualAnomaly(payload)
    expect(result.anomaly.anomaly_id).toBe('new-id')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/forest-health/anomalies')
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual(payload)
    vi.unstubAllGlobals()
  })
})

it("sends only the original seven fields to the opt-in R1 endpoint", async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response("{}"))
  vi.stubGlobal("fetch",fetchMock)
  try {
    const payload = {sector_id:"liangshan_4km",snapshot_id:"liangshan_4km_20261216",agl_m:100,
      uav_count:1,enable_relay:false,planner:"uniform_single",flight_mode:"terrain_following"} as const
    await planOriginalPatrol(payload)
    const [url,options] = fetchMock.mock.calls[0]
    expect(url).toMatch(/\/api\/v1\/patrol\/plan\?contract=r1$/)
    expect(options.method).toBe("POST")
    expect(JSON.parse(options.body)).toEqual(payload)
  } finally { vi.unstubAllGlobals() }
})
