import { describe, expect, it } from 'vitest'
import { drawTerrain } from './canvas'

describe('terrain canvas', () => {
  it('draws a risk grid when a canvas context is available', () => {
    const fills: string[] = []
    const strokes: string[] = []
    const context = {
      fillStyle: '', lineWidth: 1, strokeStyle: '', globalAlpha: 1,
      setTransform: () => undefined, clearRect: () => undefined,
      fillRect: () => undefined, fillText: () => undefined,
      beginPath: () => undefined, arc: () => undefined, fill: () => undefined, stroke: () => strokes.push(String(context.strokeStyle)),
      moveTo: () => undefined, lineTo: () => undefined, closePath: () => undefined,
    } as unknown as CanvasRenderingContext2D
    Object.defineProperty(context, 'fillStyle', { set: value => fills.push(String(value)), get: () => fills.at(-1) })
    const canvas = { clientWidth: 300, clientHeight: 200, getContext: () => context } as unknown as HTMLCanvasElement
    drawTerrain(canvas, { risk_grid: [[0.1, 0.9]] })
    expect(fills.some(value => value.startsWith('rgb('))).toBe(true)
  })

  it('omits disabled map layers and draws the selected map point', () => {
    const fills: string[] = []
    const strokes: string[] = []
    const context = {
      fillStyle: '', lineWidth: 1, strokeStyle: '', globalAlpha: 1,
      setTransform: () => undefined, clearRect: () => undefined,
      fillRect: () => undefined, fillText: () => undefined,
      beginPath: () => undefined, arc: () => undefined, fill: () => undefined, stroke: () => strokes.push(String(context.strokeStyle)),
      moveTo: () => undefined, lineTo: () => undefined, closePath: () => undefined,
    } as unknown as CanvasRenderingContext2D
    Object.defineProperty(context, 'fillStyle', { set: value => fills.push(String(value)), get: () => fills.at(-1) })
    const canvas = { clientWidth: 300, clientHeight: 200, getContext: () => context } as unknown as HTMLCanvasElement
    drawTerrain(canvas, { risk_grid: [[0.9]], fire_points: [{ longitude: 0.5, latitude: 0.5 }] }, { layers: { risk: false, route: false, signals: false }, selection: { x: 0.25, y: 0.75 } })
    expect(fills.some(value => value.startsWith('rgb('))).toBe(false)
    expect(fills).toContain('#fff1a8')
    expect(strokes).toContain('#fff1a8')
  })

  it('draws route overlays without repainting the DEM canvas background', () => {
    const fills: string[] = []
    const strokes: string[] = []
    const context = {
      fillStyle: '', lineWidth: 1, strokeStyle: '', globalAlpha: 1,
      setTransform: () => undefined, clearRect: () => undefined,
      fillRect: () => undefined, fillText: () => undefined,
      beginPath: () => undefined, arc: () => undefined, fill: () => undefined, stroke: () => strokes.push(String(context.strokeStyle)),
      moveTo: () => undefined, lineTo: () => undefined, closePath: () => undefined,
    } as unknown as CanvasRenderingContext2D
    Object.defineProperty(context, 'fillStyle', { set: value => fills.push(String(value)), get: () => fills.at(-1) })
    const canvas = { clientWidth: 300, clientHeight: 200, getContext: () => context } as unknown as HTMLCanvasElement
    drawTerrain(canvas, {}, { routes: [{ waypoints: [[0, 0], [1, 1]] }] }, true)
    expect(fills).toEqual([])
    expect(strokes).toContain('#78d4a0')
  })

  it('draws provided DEM relief and roads without fire-point markers', () => {
    const fills: string[] = []
    const strokes: string[] = []
    const context = {
      fillStyle: '', lineWidth: 1, strokeStyle: '', globalAlpha: 1,
      setTransform: () => undefined, clearRect: () => undefined,
      fillRect: () => undefined, fillText: () => undefined,
      beginPath: () => undefined, arc: () => undefined, fill: () => undefined, stroke: () => strokes.push(String(context.strokeStyle)),
      moveTo: () => undefined, lineTo: () => undefined, closePath: () => undefined,
    } as unknown as CanvasRenderingContext2D
    Object.defineProperty(context, 'fillStyle', { set: value => fills.push(String(value)), get: () => fills.at(-1) })
    const canvas = { clientWidth: 300, clientHeight: 200, getContext: () => context } as unknown as HTMLCanvasElement
    drawTerrain(canvas, {
      dem_values: [[100, 110], [130, 160]],
      dem_bounds: { west: 102, south: 27, east: 102.2, north: 27.2 },
      roads: { type: 'FeatureCollection', features: [{ type: 'Feature', properties: { highway: 'track' }, geometry: { type: 'LineString', coordinates: [[102, 27], [102.2, 27.2]] } }] },
      fire_points: { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: { type: 'Point', coordinates: [102.1, 27.1] }, properties: {} }] },
    }, { waterPoint: { geometry: { type: 'Point', coordinates: [102.15, 27.15] } } })
    expect(fills.filter(value => value.startsWith('rgb(')).length).toBeGreaterThan(1)
    expect(fills).not.toContain('#ff8074')
    expect(strokes).toContain('#e2c27d')
  })
})
