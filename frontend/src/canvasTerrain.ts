import { drawTerrain } from './canvas'
import type { FlightControlState, TerrainFlightController, TerrainRoute } from './demTerrain'

type DemInput = { dem_values: number[][]; dem_bounds: { west: number; south: number; east: number; north: number } }

export function canvasTerrainController(container: HTMLElement, data: DemInput, _routes: TerrainRoute[] = []): TerrainFlightController {
  container.replaceChildren()
  const canvas = container.ownerDocument.createElement('canvas')
  canvas.className = 'terrain-canvas-fallback'
  canvas.setAttribute('aria-label', 'Canvas 2D 地形降级视图')
  canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%'
  container.append(canvas)
  const context = canvas.getContext('2d')
  if (!context) return { setState() {}, getTelemetry() { return { xRatio: 0.5, zRatio: 0.5, agl: 80, speed: 0, progress: 0, coverageRate: 0, coveredAreaKm2: 0, distanceKm: 0 } }, dispose() { canvas.remove() } }
  const draw = () => drawTerrain(canvas, data)
  draw()
  const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(draw)
  observer?.observe(container)
  let state: FlightControlState = { mode: 'idle', routeIndex: 0, agl: 80, speed: 0, keys: [], progress: 0, xRatio: 0.5, zRatio: 0.5 }
  return {
    setState(next) { state = next },
    getTelemetry() { return { xRatio: state.xRatio, zRatio: state.zRatio, agl: state.agl, speed: state.speed, progress: state.progress, coverageRate: 0, coveredAreaKm2: 0, distanceKm: 0 } },
    dispose() { observer?.disconnect(); canvas.remove() },
  }
}
