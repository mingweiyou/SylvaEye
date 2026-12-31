export type SystemSettings = {
  mode: 'demo' | 'real'
  drone: { address: string | null; port: number | null; baud_rate: number | null; protocol: string | null; connection_status: string; verified: boolean }
  cameras: { id: string; name: string; url: string; connection_status: string; verified: boolean }[]
  weather_location: string
  resources: { vehicles: number; personnel: number; equipment: number }
}
export type SystemSettingsPatch = {
  mode?: 'demo' | 'real'
  drone?: Partial<Pick<SystemSettings['drone'], 'address' | 'port' | 'baud_rate' | 'protocol'>>
  cameras?: Pick<SystemSettings['cameras'][number], 'id' | 'name' | 'url'>[]
  weather_location?: string
  resources?: Partial<SystemSettings['resources']>
}
export type WeatherResult = { location: WeatherLocation; status: 'available' | 'unavailable'; source: string; weather: { current?: { temperature_2m?: number; relative_humidity_2m?: number; wind_speed_10m?: number; wind_gusts_10m?: number; time?: string } } | null }
export type WeatherLocation = { code: string; name: string; latitude: number; longitude: number }
export type RoutePreset = { id: string; name: string; waypoints: { longitude: number; latitude: number }[]; created_at?: string }
export type ImageryFile = { id: string; filename: string; size_bytes: number; uploaded_at: string; preview_url: string; bounds: { west: number; south: number; east: number; north: number } }
export const fetchSettings = () => request<SystemSettings>('/api/v1/settings')
export const patchSettings = (payload: SystemSettingsPatch) => request<SystemSettings>('/api/v1/settings', { method: 'PATCH', body: JSON.stringify(payload) })
export const fetchRoutePresets = () => request<{ routes: RoutePreset[] }>('/api/v1/settings/routes')
export const createRoutePreset = (payload: Pick<RoutePreset, 'name' | 'waypoints'>) => request<RoutePreset>('/api/v1/settings/routes', { method: 'POST', body: JSON.stringify(payload) })
export const deleteRoutePreset = (id: string) => request<void>(`/api/v1/settings/routes/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const fetchWeatherLocations = () => request<{ locations: WeatherLocation[] }>('/api/v1/settings/weather/locations')
export const fetchWeather = (location: string) => request<WeatherResult>(`/api/v1/settings/weather?location=${encodeURIComponent(location)}`)
export const fetchImagery = () => request<{ imagery: ImageryFile[] }>('/api/v1/settings/imagery')
export const fetchImageryPreview = (id: string) => `/api/v1/settings/imagery/${encodeURIComponent(id)}/preview`
export const uploadImagery = async (file: File): Promise<ImageryFile> => {
  const form = new FormData()
  form.append('file', file)
  return request<ImageryFile>('/api/v1/settings/imagery', { method: 'POST', body: form })
}
export type WorkflowEvent = {state:string; at:string}
export type ResourceReview = {resources:SystemSettings['resources']|null; simulated:true; verified:false; notice:string}
export type TelemetryRef = {uav_id:string;sequence:number}
export type IncidentPlan = {
  simulated:true;status:"REVIEW_ONLY"|"NO_RESPONSE"|"NO_ROUTE"|"BLOCKED"|"UNREGISTERED"|"SHORTAGE"|"REVIEW_READY";
  conclusion:string;teams_required:number;teams_available:number|null;teams_proposed:number;
  required:SystemSettings["resources"]|null;proposed:SystemSettings["resources"]|null;
  shortfall:SystemSettings["resources"]|null;steps:string[];assumption:string;route_review_only:boolean;
}
export type Station={location:[number,number]; xyz:[number,number,number]; simulated:true};
export type VisualDecision = "fire" | "false_alarm" | "recheck";
export interface VisualReviewRequest {
  sector_id:string; snapshot_id:string; evidence_digest:string; reviewer:string; reason:string;
  decision:VisualDecision; media_type:"local_image"|"local_video"; frame_sha256:string; manual_confirmed:boolean;
}
export type VisualRecord=Omit<VisualReviewRequest,"evidence_digest">&{
  initial_verdict:string; previous_evidence_digest:string; reviewed_at:string; simulated:true;
};
export type FireAssessment = { workflow?: WorkflowEvent[]; incident_id: string; sector_id: string; snapshot_id: string; simulated: boolean; state: string; triage: { visual_review?:VisualRecord; method?: "dual_indicator_rules"; sensor_fusion?: false; input_origin?: "scenario_input"|"simulated_telemetry";
    telemetry?: TelemetryRef & {mission_id:string;agl_m:number;recorded_at:string;simulated:true};
    agent_call_id?:string;
    environment?:{wind_speed_mps:number|null;observed_at:string|null;snapshot_time:string|null;weather_source:string|null;osm_status:string|null;osm_attribution:string|null}; verdict: string; reason?: string; inputs?: { delta_t_c?: number; smoke_conf?: number; location?: [number, number]; wind_ms?: number; wind_dir_deg?: number; slope_deg?: number } }; spread: { hypothetical?:boolean; parameters?:{downwind_deg?:number;semi_major_rate_m_min?:number}; simulated?: boolean; teaching_approximation?: boolean; warning?: string; spread?: Record<'15' | '30' | '60', { area_m2?: number; properties?: { area_m2?: number; area_ha?: number }; geometry?: unknown; type?: string }> }; routing: { fire_path?:{type:"Feature"; geometry:{type:"LineString";coordinates:[number,number][]};
    properties:{road_end_index:number;terrain_m:number;total_m:number;simulated:true;approvable:false}}|null;
    station?:Station|null; station_gap_m?:number|null; perimeter_gap_m?:number|null;
    entry_location?:[number,number]|null; evidence_digest?:string; response_plan?:IncidentPlan; screen_minutes?:number; road_count?:number;water_count?:number;
    reservoir_count?:number; baseline_distance_m?:number; resource_review?: ResourceReview; status: string; route_id: string | null; confirmation_token: string | null; route?: { type?: string; geometry?: unknown; properties?: Record<string, unknown> } | null; water_point?: { network_m?:number; gap_m?:number; location?: [number, number]; type?: string; geometry?: unknown; properties?: Record<string, unknown> } | null; warnings?: string[]; distance_m?: number; eta_min?: number; excluded_road_count?: number }; warnings?: string[] }
export type AgentExplanation = {
  evidence: { incident_id: string; sector_id: string; snapshot_id: string; verdict: string }
  explanation: { text: string; read_only: boolean; teaching_simulation: boolean }
  complete: { incident_id: string; can_approve: boolean }
}
export type DispatchResult = { simulated?:true; audit_status?:"AUDIT_RECORDED"; incident_id: string; state: string; event_id: string; sha256_digest: string; identity_note?: string }
export type DispatchAudit = { workflow?:WorkflowEvent[]; incident_id: string; events: { event_id?: string; actor?: string; action: string; sha256_digest: string; signed_at: string; valid: boolean }[]; valid: boolean }
export const assessIncident = (payload: { telemetry_ref?:TelemetryRef; agent_call_id?:string; sector_id: string; snapshot_id: string; delta_t_c: number; smoke_conf: number; location: [number, number]; mission_id?:string|null; wind_ms?:number; wind_dir_deg?:number; slope_deg?:number }) => request<FireAssessment>('/api/v1/incidents/assess', { method: 'POST', body: JSON.stringify(payload) })
export const hitlDispatch = (payload: { incident_id: string; action: 'approve' | 'reject'; route_id?: string; confirmation_token?: string; manual_confirmed?: true; commander_name: string; reason: string }) => request<DispatchResult>('/api/v1/hitl/dispatch', { method: 'POST', body: JSON.stringify(payload) })
export const fetchAudit = (id: string) => request<DispatchAudit>(`/api/v1/audit/dispatch/${encodeURIComponent(id)}`)
export const fetchAuditExport = (id: string, format: 'html' | 'json') => fetch(`/api/v1/audit/dispatch/${encodeURIComponent(id)}/export?format=${format}`).then(async response => {
  if (!response.ok) throw new Error(`审计导出失败（${response.status}）`)
  return response
})
export const fetchAgentExplanation = async (incidentId: string, sectorId: string, snapshotId: string): Promise<AgentExplanation> => {
  const params = new URLSearchParams({ sector_id: sectorId, snapshot_id: snapshotId })
  const response = await fetch(`/api/v1/agent/explain/${encodeURIComponent(incidentId)}?${params}`, { headers: { Accept: 'text/event-stream' } })
  if (!response.ok) throw new Error(`解释请求失败（${response.status}）`)

  const events: Partial<AgentExplanation> = {}
  const stream = (await response.text()).replace(/\r\n?/g, '\n')
  for (const frame of stream.split('\n\n')) {
    let name = ''
    const data: string[] = []
    for (const line of frame.split('\n')) {
      if (line.startsWith('event:')) name = line.slice(6).replace(/^ /, '')
      if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
    }
    if (data.length && (name === 'evidence' || name === 'explanation' || name === 'complete')) {
      events[name] = JSON.parse(data.join('\n'))
    }
  }
  const { evidence, explanation, complete } = events
  if (evidence?.incident_id !== incidentId || evidence.sector_id !== sectorId || evidence.snapshot_id !== snapshotId ||
      typeof explanation?.text !== 'string' || complete?.incident_id !== incidentId) {
    throw new Error('解释流不完整或来源证据不匹配')
  }
  return { evidence, explanation, complete }
}
export type HealthResponse = { status: 'ok'; service: string; version: string; database: 'ok' | 'unavailable'; online_sources: 'not_configured' | 'available'; request_id: string; algorithm_version: string }
export type SectorSummary = { id: string; name: string; captured_at: string | null; snapshot_id?: string | null; available: boolean; teaching_example?: boolean | null; verified_source?: boolean | null; status: 'available' | 'not_available' }
export type SectorsResponse = { sectors: SectorSummary[]; request_id: string; algorithm_version: string; data_freshness: 'unavailable' | 'historical' | 'fresh' | 'degraded' | 'stale' }
export type SectorIngestRequest = { sector_id: string; mode?: 'snapshot_only' | 'online_preferred'; snapshot_id?: string }
export type SourceFreshness = { origin_snapshot_id?: string | null; source_name?: string | null; license_attribution?: string | null; source_mode: 'snapshot' | 'online' | 'none'; status: 'fresh' | 'historical' | 'stale' | 'degraded' | 'unavailable' | 'timeout'; source_time?: string | null; snapshot_time?: string | null; fallback_reason?: string | null }
export type SectorIngestResponse = RiskView & { station?:Station|null; workflow_state?:"SNAPSHOT_READY"|"DATA_UNAVAILABLE"; sector: SectorSummary; snapshot_id: string; snapshot_time: string; teaching_example: boolean; terrain_mode: 'real' | 'simulated'; simulation: { mode: 'teaching_simulation'; notice?: string; uav: { id: string; status: string; agl_m: number; ground_speed_mps: number; battery_pct: number; battery_wh: number; estimated_endurance_min: number; link_quality_pct: number; position: [number, number] } | null; terrain?: { label: string; grid_spacing_m: number; elevation_min_m: number; elevation_max_m: number; relief_m: number; bbox: { west: number; south: number; east: number; north: number } } }; risk_grid?: number[][]; verified_source?: boolean; data_freshness: 'unavailable' | 'historical' | 'fresh' | 'degraded' | 'stale'; dem_values?: number[][]; elevation?: Record<string, unknown>; dem_bounds?: { west: number; south: number; east: number; north: number }; dem?: { values?: number[][]; bounds?: { west: number; south: number; east: number; north: number }; grid_spacing_m?: number; resolution_m?: number; source?: string; status?: string }; terrain?: { min_elevation_m?: number; max_elevation_m?: number; grid_spacing_m?: number; bbox?: { west: number; south: number; east: number; north: number } }; sources?: Record<string, { status?: string; source?: string; resolution_m?: number; captured_at?: string; reason?: string }>; source_metadata: { snapshot_id?: string; teaching_example?: boolean; manifest?: Record<string, unknown>; sources?: Record<string, SourceFreshness>; [key: string]: unknown }; source_freshness: Record<string, SourceFreshness>; [key: string]: unknown }
export type ConsoleTelemetry = { uav_id: string; sequence: number; position: number[]; agl_m: number | null; gsd_m_px: number | null; los_margin_m: number | null; battery_wh: number | null; event_type: string; ts: string }
export type ConsoleMission = { mission_mode?:"wildfire"|"forest_health"|null; planner?:string|null; mission_id: string; status: string; uav_count: number; created_at: string; metrics: Record<string, unknown>; routes: unknown[]; latest_telemetry: ConsoleTelemetry[] }
export type ConsoleIncident = { incident_id: string; verdict: string; state: string; created_at: string; route_status: string; location: number[] }
export type ConsoleOverview = { sector_id: string; snapshot_id: string; missions: ConsoleMission[]; incidents: ConsoleIncident[]; request_id: string; algorithm_version: string }
export const fetchConsoleOverview = (sectorId: string, snapshotId: string) => {
  const params = new URLSearchParams({ sector_id: sectorId, snapshot_id: snapshotId })
  return request<ConsoleOverview>(`/api/v1/console/overview?${params.toString()}`)
}

export type ApiError = { code?: string; message?: string; details?: unknown; request_id?: string }

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== 'undefined' && options?.body instanceof FormData
  const response = await fetch(url, { headers: isFormData ? {} : { 'Content-Type': 'application/json' }, ...options })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    const error = body?.error as ApiError | undefined
    const detail = error?.code ? ` [${error.code}]` : ''
    const requestId = body?.request_id ? `（request_id: ${body.request_id}）` : ''
    const failure = new Error(`${error?.message || `请求失败（${response.status}）`}${detail}${requestId}`)
    Object.assign(failure, { status: response.status, code: error?.code, details: error?.details })
    throw failure
  }
  return body as T
}
export const fetchHealth = () => request<HealthResponse>('/api/v1/health')
export const fetchPlanningCatalog = () => request<SectorSummary[]>("/api/v1/patrol/plan")
export const fetchSectors = () => request<SectorsResponse>('/api/v1/sectors')
export const ingestSector = (payload: SectorIngestRequest) => request<SectorIngestResponse>('/api/v1/sectors/ingest', { method: 'POST', body: JSON.stringify(payload) })
export type PatrolPlanRequest = { risk_revision?:number; replan_of?:string; exercise_position?: "random" | "preset"; thermal_case?: 'none' | 'rock' | 'smoke' | 'recheck'; sector_id: string; snapshot_id: string; agl_m: number; uav_count: number; mission_mode: 'wildfire' | 'forest_health'; enable_relay?: boolean; planner?: 'risk_weighted_multi' | 'uniform_single'; flight_mode?: 'terrain_following' | 'fixed_altitude' }
export type R1PatrolPlanRequest = Omit<PatrolPlanRequest,'mission_mode'|'thermal_case'|'exercise_position'|'replan_of'|'risk_revision'>
export const planOriginalPatrol = (payload:R1PatrolPlanRequest) =>
  request<any>('/api/v1/patrol/plan?contract=r1', {method:'POST', body:JSON.stringify(payload)})
export const planPatrol = (payload: PatrolPlanRequest) => request<any>('/api/v1/patrol/plan', { method: 'POST', body: JSON.stringify(payload) })
export type McpStudyRequest = PatrolABCompareRequest
export type PatrolABCompareRequest = Pick<PatrolPlanRequest, 'sector_id' | 'snapshot_id' | 'agl_m' | 'uav_count'>
export type PatrolABMetrics = { coverage_rate: number; geometric_coverage_rate: number; total_energy_wh: number; los_pass_rate: number }
export type PatrolABCompareResponse = {
  sector_id: string
  snapshot_id: string
  request_id: string
  algorithm_version: string
  simulated: true
  baseline: PatrolABMetrics
  proposed: PatrolABMetrics
  delta: PatrolABMetrics
  explanation: { baseline: string; proposed: string }
}
export const comparePatrol = (payload: PatrolABCompareRequest) => request<PatrolABCompareResponse>('/api/v1/patrol/ab-compare', { method: 'POST', body: JSON.stringify(payload) })
export type ModelProvider = { endpoint: string; model: string; api_key: string }
export type ChatTurn = { question: string; answer: string }
export type AgentCommandRequest = {
  text: string; sector_id?: string; snapshot_id?: string; provider?: ModelProvider
  mission_mode?: 'wildfire' | 'forest_health'; planner?: 'risk_weighted_multi' | 'uniform_single'
  risk_revision?: number; enable_relay?: boolean
} & (
  | { agent_mode: 'template' | 'llm' }
  | { agent_mode: 'chat'; chat_history?: ChatTurn[]; chat_mission_id?: string }
)
export const agentCommand = (payload: AgentCommandRequest) => request<any>('/api/v1/agent/command', { method: 'POST', body: JSON.stringify(payload) })
export type ManualAnomalyStatus = 'pending_review' | 'confirmed' | 'rejected'
export type ManualAnomalyRecord = {
  anomaly_id: string
  sector_id: string
  snapshot_id: string
  location: [number, number]
  severity: 'low' | 'medium' | 'high' | 'critical'
  uncertainty: number
  evidence: string[]
  notes: string
  priority: 'P1' | 'P2' | 'P3' | 'P4'
  annotation_status: ManualAnomalyStatus
  assessment_type: string
  classification_notice: string
  actor?: string
  updated_at?: string
}
export type ManualAnomalyCreateRequest = Omit<ManualAnomalyRecord, 'anomaly_id' | 'priority' | 'annotation_status' | 'assessment_type' | 'classification_notice' | 'actor' | 'updated_at'> & { actor: string }
export type ManualAnomalyReviewRequest = { annotation_status: Exclude<ManualAnomalyStatus, 'pending_review'>; actor: string }
export type ManualAnomalyPatchRequest = Partial<Pick<ManualAnomalyRecord, 'location' | 'severity' | 'uncertainty' | 'evidence' | 'notes'>> & { actor?: string }
export type ManualAnomalyResponse = { anomaly: ManualAnomalyRecord; request_id: string; identity_note?: string; [key: string]: unknown }
export type SeasonCell = { row:number; col:number; previous:string|null; current:string|null; anomaly_id:string }
export type SeasonComparison = { earlier:string; later:string; cells:SeasonCell[] }
export type AblationRequest = Omit<PatrolABCompareRequest,"uav_count">
export type AblationTrial = { planner:"uniform_single"|"risk_weighted_multi"; uav_count:number; enable_relay:boolean; usable:boolean; status:string; high_risk_coverage:number|null; geometric_coverage_rate:number|null; los_pass_rate:number|null; fleet_energy_wh:number|null; min_remaining_wh:number|null; relay_hover_wh:number|null }
export type AblationResponse = AblationRequest & {risk_revision:number; request_id:string; simulated:true; preview_only:true; trials:AblationTrial[]}
export type ManualAnomalyListResponse = { comparison?:SeasonComparison|null; anomalies: ManualAnomalyRecord[]; sector_id: string; snapshot_id: string; request_id: string }

export const fetchManualAnomalies = (sectorId: string, snapshotId: string) => {
  const params = new URLSearchParams({ sector_id: sectorId, snapshot_id: snapshotId })
  return request<ManualAnomalyListResponse>(`/api/v1/forest-health/anomalies?${params.toString()}`)
}
export const createManualAnomaly = (payload: ManualAnomalyCreateRequest) =>
  request<ManualAnomalyResponse>('/api/v1/forest-health/anomalies', { method: 'POST', body: JSON.stringify(payload) })
export const updateManualAnomaly = (anomalyId: string, sectorId: string, snapshotId: string, payload: ManualAnomalyPatchRequest) => {
  const params = new URLSearchParams({ sector_id: sectorId, snapshot_id: snapshotId })
  return request<ManualAnomalyResponse>(`/api/v1/forest-health/anomalies/${encodeURIComponent(anomalyId)}?${params.toString()}`, { method: 'PATCH', body: JSON.stringify(payload) })
}
export const reviewManualAnomaly = (anomalyId: string, sectorId: string, snapshotId: string, payload: ManualAnomalyReviewRequest) => {
  const params = new URLSearchParams({ sector_id: sectorId, snapshot_id: snapshotId })
  return request<ManualAnomalyResponse>(`/api/v1/forest-health/anomalies/${encodeURIComponent(anomalyId)}/review?${params.toString()}`, { method: 'PATCH', body: JSON.stringify(payload) })
}
export const verifyAudit = (id: string) => request<any>('/api/v1/audit/verify', { method: 'POST', body: JSON.stringify({ incident_id: id }) })

export type RiskCell = { row:number; col:number; level:"high"|"low" };
export type RiskLayer = { revision:number; cells:RiskCell[]; operator:string|null; reason:string|null; updated_at:string|null };
export type RiskView = {risk_layer:RiskLayer; base_risk_grid:number[][]; risk_grid:number[][]; high_risk_count:number; high_risk_threshold:number};
export type RiskUpdate = {sector_id:string; snapshot_id:string; revision:number; cells:RiskCell[]; operator:string; reason:string};
