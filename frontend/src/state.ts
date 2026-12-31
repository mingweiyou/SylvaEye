import type { ManualAnomalyRecord } from './api'

export type AppState = {
  health: any | null
  sectors: any | null
  selectedSector: string
  snapshotId: string
  sourceMode: 'snapshot_only' | 'online_preferred'
  missionMode: 'wildfire' | 'forest_health'
  ingest: any | null
  overview: any | null
  selectedMissionId: string
  streamEvents: any[]
  patrol: any | null
  ab: any | null
  incident: any | null
  spreadMinutes: 15 | 30 | 60
  agent: any | null
  audit: any | null
  loading: boolean
  error: string | null
  validationError: string | null
  offline: boolean
  stale: boolean
  sseStatus: 'idle' | 'connecting' | 'connected' | 'disconnected'
  hitlStatus: 'pending' | 'approved' | 'rejected' | 'unavailable'
  anomalies: ManualAnomalyRecord[]
  mapSelection: { location: [number, number]; x: number; y: number } | null
  mapLayers: { risk: boolean; route: boolean; signals: boolean }
}

export const initialState = (): AppState => ({ health: null, sectors: null, selectedSector: 'liangshan-teaching', snapshotId: '', sourceMode: 'snapshot_only', missionMode: 'wildfire', ingest: null, overview: null, selectedMissionId: '', streamEvents: [], patrol: null, ab: null, incident: null, spreadMinutes: 30, agent: null, audit: null, loading: false, error: null, validationError: null, offline: false, stale: false, sseStatus: 'idle', hitlStatus: 'unavailable', anomalies: [], mapSelection: null, mapLayers: { risk: true, route: true, signals: true } })

export function displayValue(value: unknown): string {
  return value === null || value === undefined || value === '' ? '暂无' : String(value)
}
