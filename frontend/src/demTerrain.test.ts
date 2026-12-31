import { describe, expect, it } from 'vitest'
import { scaleRelativeHeights, buildDemGeometry, mountDemTerrain, routeAltitudeAboveGround } from './demTerrain'
import { calculateFlightMetrics, createTeachingTerrain, terrainDisplayMode } from './flightSandbox'

describe('DEM terrain geometry', () => {
  it('keeps cruise height relative to sampled terrain elevation', () => {
    const verticalScale = 2
    const agl = 100
    const groundHeights = [0, 55, 120]
    const routeHeights = groundHeights.map(ground => ground + routeAltitudeAboveGround(agl, verticalScale))
    expect(routeHeights).toEqual([200, 255, 320])
    expect(routeHeights.map((height, index) => height - groundHeights[index])).toEqual([200, 200, 200])
    expect(new Set(routeHeights).size).toBe(groundHeights.length)
  })

  it('builds indexed elevation vertices from supplied DEM values and bounds', () => {
    const geometry = buildDemGeometry({
      dem_values: [[100, 110], [130, 160]],
      dem_bounds: { west: 102, south: 27, east: 102.2, north: 27.2 },
    })
    expect(geometry).not.toBeNull()
    expect(geometry!.getAttribute('position').count).toBe(4)
    expect(geometry!.getAttribute('position').getY(0)).toBe(0)
    expect(geometry!.getAttribute('position').getY(3)).toBe(60)
    expect(geometry!.index?.count).toBe(6)
    geometry!.dispose()
  })

  it('keeps every flat DEM point at the supplied elevation even when teaching data is refined', () => {
    const source = [[1000, 1000, 1000], [1000, 1000, 1000], [1000, 1000, 1000]]
    const teaching = buildDemGeometry({
      dem_values: source,
      dem_bounds: { west: 102, south: 27, east: 102.2, north: 27.2 },
      teaching_example: true,
    })!
    const actual = buildDemGeometry({
      dem_values: source,
      dem_bounds: { west: 102, south: 27, east: 102.2, north: 27.2 },
    })!
    expect(teaching.getAttribute('position').count).toBe(81)
    expect(teaching.getAttribute('position').getY(40)).toBe(0)
    expect(Math.min(...Array.from(teaching.getAttribute('position').array).filter((_value, index) => index % 3 === 1))).toBe(0)
    expect(Array.from({length: 81}, (_, i) => teaching.getAttribute('position').getY(i))).toEqual(Array(81).fill(0))
    expect(actual.getAttribute('position').count).toBe(9)
    expect(Array.from(actual.getAttribute('position').array).filter((_value, index) => index % 3 === 1).every(value => value === 0)).toBe(true)
    teaching.dispose()
    actual.dispose()
  })

  it('preserves real relief and interpolates only inside the measured corners', () => {
    const geometry = buildDemGeometry({
      dem_values: [[1000, 1040], [1080, 1120]],
      dem_bounds: { west: 102, south: 27, east: 102.2, north: 27.2 },
      teaching_example: true,
    })!
    const position = geometry.getAttribute('position')
    expect(position.count).toBe(25)
    for (let i = 0; i < 25; i++) {
      expect(position.getY(i)).toBe(10 * (i % 5) + 20 * Math.floor(i / 5))
    }
    geometry.dispose()
  })

  it('returns no geometry when DEM values or geographic bounds are unavailable', () => {
    expect(buildDemGeometry({ dem_values: [], dem_bounds: { west: 0, south: 0, east: 1, north: 1 } })).toBeNull()
    expect(buildDemGeometry({ dem_values: [[1, 2], [3, 4]] })).toBeNull()
    expect(buildDemGeometry({ dem_values: [[1, 2], [3, Number.NaN]], dem_bounds: { west: 0, south: 0, east: 1, north: 1 } })).toBeNull()
  })

  it('signals Canvas fallback when the snapshot has no DEM grid', () => {
    const container = { clientWidth: 300, clientHeight: 200 } as HTMLElement
    expect(mountDemTerrain(container, { dem_values: [], dem_bounds: { west: 0, south: 0, east: 1, north: 1 } })).toBeNull()
  })

  it('requires a real DEM unless an explicit teaching fixture is selected', () => {
    expect(terrainDisplayMode({})).toBe('unavailable')
    expect(terrainDisplayMode({ teaching_example: true })).toBe('teaching')
    expect(terrainDisplayMode({ dem_values: [[1, 2], [3, 4]], dem_bounds: { west: 0, south: 0, east: 1, north: 1 } })).toBe('dem')
  })

  it('models fixed-altitude ridge clearance and terrain-following GSD from DEM values', () => {
    const terrain = createTeachingTerrain().dem_values!
    const fixed = calculateFlightMetrics(terrain, 'fixed_altitude', 100)
    const following = calculateFlightMetrics(terrain, 'terrain_following', 100)
    expect(fixed.collision).toBe(true)
    expect(fixed.minAgl).toBeLessThan(40)
    expect(following.minAgl).toBe(100)
    expect(following.maxGsd).toBeCloseTo(0.0923, 4)
    expect(following.gsdFail).toBe(false)
  })
})

it('uses the same local datum for high mountain mesh and sampled altitude',()=>{
 const mesh=buildDemGeometry({dem_values:[[1510,1580],[1700,2251]],dem_bounds:{west:102,east:102.04,south:27,north:27.04}})!
 scaleRelativeHeights(mesh,2)
 expect(mesh.getAttribute('position').getY(0)).toBe(0)
 expect(mesh.getAttribute('position').getY(3)).toBe(1482)
 mesh.dispose()
})
