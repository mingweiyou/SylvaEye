import { describe, expect, it } from 'vitest'
import { displayValue, initialState } from './state'

describe('workbench state', () => {
  it('keeps missing values explicit', () => {
    expect(displayValue(null)).toBe('暂无')
    expect(displayValue(undefined)).toBe('暂无')
    expect(displayValue(0)).toBe('0')
  })
  it('starts in snapshot teaching mode', () => {
    const state = initialState()
    expect(state.sourceMode).toBe('snapshot_only')
    expect(state.spreadMinutes).toBe(30)
    expect(state.hitlStatus).toBe('unavailable')
    expect(state.missionMode).toBe('wildfire')
    expect(state.snapshotId).toBe('')
    expect(state.anomalies).toEqual([])
    expect(state.mapSelection).toBeNull()
    expect(state.mapLayers).toEqual({ risk: true, route: true, signals: true })
  })
})
