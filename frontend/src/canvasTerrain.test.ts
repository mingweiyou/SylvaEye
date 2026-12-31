import { afterEach, describe, expect, it, vi } from 'vitest'
import { canvasTerrainController } from './canvasTerrain'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('Canvas terrain fallback', () => {
  it('mounts a 2D canvas, draws the supplied DEM and disposes cleanly', () => {
    const fillRect = vi.fn()
    const fillText = vi.fn()
    const canvas = {
      className: '',
      setAttribute: vi.fn(),
      style: { cssText: '' },
      clientWidth: 320,
      clientHeight: 180,
      width: 0,
      height: 0,
      remove: vi.fn(),
      getContext: vi.fn(() => ({ setTransform: vi.fn(), clearRect: vi.fn(), fillRect, fillText })),
    } as unknown as HTMLCanvasElement
    const append = vi.fn()
    const replaceChildren = vi.fn()
    const ownerDocument = { createElement: vi.fn(() => canvas) }
    const container = { clientWidth: 320, clientHeight: 180, append, replaceChildren, ownerDocument } as unknown as HTMLElement
    const controller = canvasTerrainController(container, { dem_values: [[100, 120], [130, 160]], dem_bounds: { west: 0, south: 0, east: 1, north: 1 } })

    expect(replaceChildren).toHaveBeenCalledOnce()
    expect(append).toHaveBeenCalledWith(canvas)
    expect(canvas.setAttribute).toHaveBeenCalledWith('aria-label', 'Canvas 2D 地形降级视图')
    expect(fillRect).toHaveBeenCalled()
    controller.dispose()
    expect(canvas.remove).toHaveBeenCalledOnce()
  })
})
