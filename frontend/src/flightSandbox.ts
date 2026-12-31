import * as THREE from 'three'

type TerrainInput = { dem_values?: number[][]; elevation?: number[][]; dem_grid?: { values?: number[][] }; dem_bounds?: { west: number; south: number; east: number; north: number }; bbox?: { west: number; south: number; east: number; north: number }; terrain?: { min_elevation_m?: number; max_elevation_m?: number; grid_spacing_m?: number; bbox?: { west: number; south: number; east: number; north: number }; dem?: { values?: number[][] } }; sector?: { bbox?: { west: number; south: number; east: number; north: number }; verified_source?: boolean }; teaching_example?: boolean; verified_source?: boolean; sources?: { dem?: { resolution_m?: number; grid_spacing_m?: number; source?: string; status?: string; captured_at?: string; reason?: string }; [key: string]: unknown }; source_metadata?: Record<string, unknown>; dem?: { values?: number[][]; bounds?: { west: number; south: number; east: number; north: number }; grid_spacing_m?: number; resolution_m?: number; source?: string; status?: string } }
type FlightMode = 'fixed_altitude' | 'terrain_following'
export type FlightStrategy = 'direct' | 'elevated' | 'relay'
export type FlightMetrics = { minAgl: number; maxAgl: number; maxGsd: number; collision: boolean; gsdFail: boolean; terrainSource: 'dem' | 'teaching'; minClearance: number | null; occluded: boolean | null; linkAvailability: number | null }

export function terrainDisplayMode(input: TerrainInput): 'dem' | 'teaching' | 'unavailable' {
  const values = input.dem_values || input.elevation || input.dem?.values
  const bounds = input.dem_bounds || input.dem?.bounds || input.terrain?.bbox
  if (Array.isArray(values) && values.length > 1 && Boolean(bounds)) return 'dem'
  return input.teaching_example === true ? 'teaching' : 'unavailable'
}

export function createTeachingTerrain(): TerrainInput {
  const count = 45
  const values = Array.from({ length: count }, (_, row) => Array.from({ length: count }, (_, column) => {
    const x = column / (count - 1)
    const z = row / (count - 1)
    const ridgeA = 205 * Math.exp(-((x - 0.28) ** 2 / 0.018 + (z - 0.5) ** 2 / 0.11))
    const ridgeB = 325 * Math.exp(-((x - 0.72) ** 2 / 0.028 + (z - 0.52) ** 2 / 0.16))
    const valley = -85 * Math.exp(-((x - 0.5) ** 2 / 0.012 + (z - 0.5) ** 2 / 0.2))
    const rolling = 24 * Math.sin(x * Math.PI * 3) * Math.cos(z * Math.PI * 2)
    return Math.round(1800 + ridgeA + ridgeB + valley + rolling)
  }))
  return { dem_values: values, dem_bounds: { west: 102, south: 27, east: 102.045, north: 27.036 }, terrain: { min_elevation_m: 1715, max_elevation_m: 2145, grid_spacing_m: 100 } }
}

export function calculateFlightMetrics(values: number[][], mode: FlightMode, targetAgl: number, pitchUm = 12, focalMm = 13, progress = 1, strategy: FlightStrategy = 'direct'): FlightMetrics {
  const rows = values.length
  const columns = values[0].length
  const center = values[Math.floor(rows / 2)]
  const endColumn = Math.max(1, Math.min(columns - 1, Math.round(progress * (columns - 1))))
  const base = center[0]
  const elevationGain = strategy === 'elevated' ? 60 : 0
  const flightTarget = targetAgl + elevationGain
  const agls = center.slice(0, endColumn + 1).map(elevation => mode === 'terrain_following' ? flightTarget : base + flightTarget - elevation)
  const minAgl = Math.min(...agls)
  const maxAgl = Math.max(...agls)
  const maxGsd = maxAgl * pitchUm / (focalMm * 1000)
  const segmentClearance = (from: number, to: number, fromZ: number, toZ: number) => {
    let minimum = Number.POSITIVE_INFINITY
    for (let column = from; column <= to; column++) {
      const t = (column - from) / Math.max(1, to - from)
      minimum = Math.min(minimum, fromZ + (toZ - fromZ) * t - center[column] - 15)
    }
    return minimum
  }
  const directClearance = segmentClearance(0, endColumn, center[0] + targetAgl + 30, mode === 'terrain_following' ? center[endColumn] + flightTarget : base + flightTarget)
  let minClearance = directClearance
  const relayColumn = Math.floor(endColumn / 2)
  if (strategy === 'relay' && endColumn > 2) {
    const relayZ = center[relayColumn] + targetAgl + 60
    minClearance = Math.min(segmentClearance(0, relayColumn, center[0] + targetAgl + 30, relayZ), segmentClearance(relayColumn, endColumn, relayZ, mode === 'terrain_following' ? center[endColumn] + flightTarget : base + flightTarget))
  }
  let availableLinks = 0
  for (let column = 1; column <= endColumn; column++) {
    const endpointZ = mode === 'terrain_following' ? center[column] + flightTarget : base + flightTarget
    const clearance = strategy === 'relay' && column > relayColumn
      ? Math.min(segmentClearance(0, relayColumn, center[0] + targetAgl + 30, center[relayColumn] + targetAgl + 60), segmentClearance(relayColumn, column, center[relayColumn] + targetAgl + 60, endpointZ))
      : segmentClearance(0, column, center[0] + targetAgl + 30, endpointZ)
    if (clearance >= 0) availableLinks++
  }
  const occluded = minClearance < 0
  return { minAgl, maxAgl, maxGsd, collision: minAgl < 40, gsdFail: maxGsd > 0.17, terrainSource: 'dem', minClearance, occluded, linkAvailability: availableLinks / endColumn * 100 }
}

export function mountFlightSandbox(container: HTMLElement, input: TerrainInput, mode: FlightMode, targetAgl: number, progress = 0, strategy: FlightStrategy = 'direct'): (((mode: FlightMode, targetAgl: number, progress?: number, strategy?: FlightStrategy) => FlightMetrics | null) & { dispose: () => void }) | null {
  const suppliedValues = input.dem_values || input.elevation || input.dem?.values
  const suppliedBounds = input.dem_bounds || input.dem?.bounds || input.terrain?.bbox
  const hasDem = Array.isArray(suppliedValues) && suppliedValues.length > 1 && Boolean(suppliedBounds)
  const isTeaching = input.teaching_example === true
  if (!hasDem && !isTeaching) {
    container.innerHTML = '<div class="flight-empty-state"><strong>无可用 DEM 地形</strong><span>当前数据源没有真实高程网格，剖面与飞行指标暂不可计算。</span></div>'
    const unavailableUpdate = (() => null) as unknown as (((mode: FlightMode, targetAgl: number, progress?: number, strategy?: FlightStrategy) => FlightMetrics | null) & { dispose: () => void })
    unavailableUpdate.dispose = () => undefined
    return unavailableUpdate
  }
  const data = hasDem ? { ...input, dem_values: suppliedValues, dem_bounds: suppliedBounds } as TerrainInput : createTeachingTerrain()
  const values = data.dem_values!
  const rows = values.length
  const columns = values[0].length
  const bounds = data.dem_bounds!
  const latitude = (bounds.south + bounds.north) / 2 * Math.PI / 180
  const width = (bounds.east - bounds.west) * 111320 * Math.cos(latitude)
  const depth = (bounds.north - bounds.south) * 110540
  const minElevation = Math.min(...values.flat())
  const maxElevation = Math.max(...values.flat())
  const heightRange = maxElevation - minElevation
  const exaggeration = Math.max(1, Math.min(2.5, width / Math.max(heightRange, 1) * 0.16))
  const positions: number[] = []
  const colors: number[] = []
  const indices: number[] = []
  const color = new THREE.Color()
  values.forEach((line, row) => line.forEach((elevation, column) => {
    positions.push(column / (columns - 1) * width - width / 2, (elevation - minElevation) * exaggeration, row / (rows - 1) * depth - depth / 2)
    const normalized = (elevation - minElevation) / Math.max(1, heightRange)
    const forestTone = 0.295 + Math.sin(row * 0.27 + column * 0.19) * 0.018
    color.setHSL(forestTone, 0.56, 0.2 + normalized * 0.22)
    colors.push(color.r, color.g, color.b)
    if (row < rows - 1 && column < columns - 1) {
      const a = row * columns + column
      indices.push(a, a + columns, a + 1, a + 1, a + columns, a + columns + 1)
    }
  }))
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3))
  geometry.setIndex(indices)
  geometry.computeVertexNormals()

  let renderer: THREE.WebGLRenderer
  try { renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true }) } catch { geometry.dispose(); return null }
  const scene = new THREE.Scene()
  scene.background = new THREE.Color('#172334')
  const canvasWidth = Math.max(1, container.clientWidth)
  const canvasHeight = Math.max(1, container.clientHeight)
  const terrainHeight = heightRange * exaggeration
  const camera = new THREE.PerspectiveCamera(42, canvasWidth / canvasHeight, 0.1, Math.max(width, depth) * 5)
  const distance = Math.max(width, depth)
  camera.position.set(distance * 0.62, Math.max(terrainHeight * 1.45, distance * 0.43), distance * 0.95)
  camera.lookAt(0, terrainHeight * 0.38, 0)
  scene.add(new THREE.HemisphereLight(0xdcecff, 0x243729, 2.1))
  const sun = new THREE.DirectionalLight(0xffe6bd, 2.2)
  sun.position.set(-width, terrainHeight * 2, depth)
  scene.add(sun)
  const mountain = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.96, metalness: 0, side: THREE.DoubleSide }))
  scene.add(mountain)
  const canopyGeometry = new THREE.ConeGeometry(Math.max(width * 0.012, 6), Math.max(terrainHeight * 0.13, 20), 6)
  const canopyMaterials = [0x174a35, 0x1d5a3d, 0x246747, 0x2d754d].map(tone => new THREE.MeshStandardMaterial({ color: tone, roughness: 1 }))
  const forest = new THREE.InstancedMesh(canopyGeometry, canopyMaterials[0], Math.floor(rows * columns * 0.075))
  const instance = new THREE.Object3D()
  const canopyColor = new THREE.Color()
  let canopyIndex = 0
  for (let row = 1; row < rows - 1; row += 2) for (let column = 1; column < columns - 1; column += 2) {
    if ((row * 13 + column * 7) % 5 !== 0 || canopyIndex >= forest.count) continue
    const elevation = values[row][column]
    const canopyHeight = Math.max(terrainHeight * (0.035 + ((row * 7 + column * 3) % 9) * 0.004), 7)
    instance.position.set(column / (columns - 1) * width - width / 2, (elevation - minElevation) * exaggeration + canopyHeight * 0.38, row / (rows - 1) * depth - depth / 2)
    const scale = 0.58 + ((row * 3 + column * 11) % 8) * 0.055
    instance.scale.set(scale, canopyHeight / Math.max(terrainHeight * 0.13, 20), scale)
    instance.rotation.y = (row * 17 + column * 13) % 6
    instance.updateMatrix()
    forest.setMatrixAt(canopyIndex, instance.matrix)
    canopyColor.setHex([0x174a35, 0x1d5a3d, 0x246747, 0x2d754d][(row + column) % 4])
    forest.setColorAt(canopyIndex, canopyColor)
    canopyIndex++
  }
  forest.count = canopyIndex
  scene.add(forest)
  const boundaryPoints = [new THREE.Vector3(-width / 2, 2, -depth / 2), new THREE.Vector3(width / 2, 2, -depth / 2), new THREE.Vector3(width / 2, 2, depth / 2), new THREE.Vector3(-width / 2, 2, depth / 2), new THREE.Vector3(-width / 2, 2, -depth / 2)]
  const boundary = new THREE.Line(new THREE.BufferGeometry().setFromPoints(boundaryPoints), new THREE.LineBasicMaterial({ color: '#4fe3b0', transparent: true, opacity: 0.72 }))
  scene.add(boundary)
  const grid = new THREE.GridHelper(Math.max(width, depth), 12, 0x526b7b, 0x334655)
  grid.position.y = -0.5
  scene.add(grid)

  const centerRow = Math.floor(rows / 2)
  const flightLine = new THREE.Group()
  scene.add(flightLine)
  const aircraft = new THREE.Group()
  const body = new THREE.Mesh(new THREE.SphereGeometry(Math.max(width * 0.008, 5), 12, 8), new THREE.MeshStandardMaterial({ color: '#f4f7fb', roughness: 0.55 }))
  body.scale.set(1.5, 0.55, 0.65)
  aircraft.add(body)
  const wing = new THREE.Mesh(new THREE.BoxGeometry(Math.max(width * 0.075, 35), 2, Math.max(width * 0.009, 5)), new THREE.MeshStandardMaterial({ color: '#27c4ff', roughness: 0.55 }))
  aircraft.add(wing)
  aircraft.position.x = -width * 0.15
  aircraft.position.z = 0
  scene.add(aircraft)

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
  renderer.setSize(canvasWidth, canvasHeight)
  renderer.domElement.setAttribute('aria-label', 'DEM 高程三角网三维地形与仿真飞行剖面')
  container.prepend(renderer.domElement)
  const sampleTerrain = (column: number) => values[centerRow][Math.max(0, Math.min(columns - 1, column))]
  const terrainProfile = container.querySelector<HTMLElement>('.flight-profile')
  const sourceStatus = input.verified_source === true || input.sector?.verified_source === true || input.sources?.dem?.status === 'verified' || input.dem?.status === 'verified'
  const update = (nextMode: FlightMode, nextTarget: number, nextProgress = 0, nextStrategy: FlightStrategy = 'direct'): FlightMetrics => {
    const endColumn = Math.max(1, Math.min(columns - 1, Math.round(nextProgress * (columns - 1))))
    const metrics = calculateFlightMetrics(values, nextMode, nextTarget, 12, 13, nextProgress, nextStrategy)
    const base = sampleTerrain(0)
    const elevationGain = nextStrategy === 'elevated' ? 60 : 0
    const points: THREE.Vector3[] = []
    const colors: number[] = []
    for (let column = 0; column <= endColumn; column++) {
      const terrain = sampleTerrain(column)
      const agl = nextMode === 'terrain_following' ? nextTarget + elevationGain : base + nextTarget + elevationGain - terrain
      const x = column / (columns - 1) * width - width / 2
      const y = (terrain - minElevation) * exaggeration + agl * exaggeration
      points.push(new THREE.Vector3(x, y, 0))
      const bad = agl < 40 || agl > 180
      colors.push(bad ? 1 : 0.12, bad ? 0.2 : 0.78, bad ? 0.34 : 1)
    }
    flightLine.children.forEach(child => { (child as THREE.Line).geometry?.dispose(); const material = (child as THREE.Line).material; if (material) (Array.isArray(material) ? material : [material]).forEach(item => item.dispose()) })
    flightLine.clear()
    const lineGeometry = new THREE.BufferGeometry().setFromPoints(points)
    const lineMaterial = new THREE.LineBasicMaterial({ color: metrics.collision || metrics.gsdFail ? '#ff4965' : '#29c5ff' })
    flightLine.add(new THREE.Line(lineGeometry, lineMaterial))
    const losFrom = new THREE.Vector3(-width / 2, (sampleTerrain(0) - minElevation) * exaggeration + (nextTarget + 30) * exaggeration, 0)
    const losTo = new THREE.Vector3(points[points.length - 1].x, points[points.length - 1].y, 0)
    flightLine.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([losFrom, losTo]), new THREE.LineBasicMaterial({ color: metrics.occluded ? '#ff596c' : '#f7d477', transparent: true, opacity: 0.8 })))
    if (nextStrategy === 'relay' && endColumn > 2) {
      const relayColumn = Math.floor(endColumn / 2)
      const relayPoint = new THREE.Vector3(points[relayColumn].x, points[relayColumn].y + 60 * exaggeration, 0)
      const marker = new THREE.Mesh(new THREE.SphereGeometry(Math.max(width * 0.009, 5), 8, 8), new THREE.MeshBasicMaterial({ color: '#f7d477' }))
      marker.position.copy(relayPoint)
      flightLine.add(marker)
      flightLine.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([losFrom, relayPoint, losTo]), new THREE.LineBasicMaterial({ color: '#f7d477', transparent: true, opacity: 0.8 })))
    }
    const markers = new THREE.Group()
    points.forEach((point, column) => {
      const agl = nextMode === 'terrain_following' ? nextTarget + elevationGain : base + nextTarget + elevationGain - sampleTerrain(column)
      if (agl < 40 || agl > 180) {
        const marker = new THREE.Mesh(new THREE.SphereGeometry(Math.max(width * 0.006, 3), 8, 8), new THREE.MeshBasicMaterial({ color: '#ff4965' }))
        marker.position.copy(point)
        markers.add(marker)
      }
    })
    flightLine.add(markers)
    const progress = Math.max(0, Math.min(1, nextProgress))
    const aircraftPoint = new THREE.Vector3(-width / 2 + width * progress, 0, 0)
    let nearestPoint = points[Math.min(points.length - 1, Math.floor(progress * endColumn))]
    let nearestDistance = Number.POSITIVE_INFINITY
    for (const point of points) {
      const distanceToTrack = point.distanceTo(aircraftPoint)
      if (distanceToTrack < nearestDistance) { nearestPoint = point; nearestDistance = distanceToTrack }
    }
    aircraft.position.set(nearestPoint.x, nearestPoint.y + Math.max(heightRange * 0.025, 8), nearestPoint.z)
    if (terrainProfile) {
      const profileWidth = Math.max(220, container.clientWidth)
      const profileHeight = 130
      const elevations = values[centerRow].slice(0, endColumn + 1)
      const low = Math.min(...elevations)
      const high = Math.max(...elevations)
      const coords = elevations.map((elevation, index) => `${(index / Math.max(1, endColumn) * profileWidth).toFixed(1)},${(profileHeight - 8 - (elevation - low) / Math.max(high - low, 1) * (profileHeight - 25)).toFixed(1)}`).join(' ')
      const flightCoords = points.map((point, index) => `${(index / Math.max(1, endColumn) * profileWidth).toFixed(1)},${(profileHeight - 8 - (point.y / exaggeration - (minElevation + low)) / Math.max(high - low, 1) * (profileHeight - 25)).toFixed(1)}`).join(' ')
      const markerX = progress * profileWidth
      terrainProfile.style.cssText = `position:absolute;z-index:2;left:10px;right:10px;bottom:40px;height:${profileHeight}px;pointer-events:none`
      terrainProfile.innerHTML = `<svg viewBox="0 0 ${profileWidth} ${profileHeight}" preserveAspectRatio="none" style="width:100%;height:100%;overflow:visible"><polygon points="0,${profileHeight} ${coords} ${profileWidth},${profileHeight}" fill="rgba(82,145,99,.32)"/><polyline points="${coords}" fill="none" stroke="#6fcf82" stroke-width="2"/><polyline points="${flightCoords}" fill="none" stroke="#34c9ff" stroke-width="2"/><line x1="${markerX}" x2="${markerX}" y1="0" y2="${profileHeight}" stroke="#fff" stroke-dasharray="3 3"/><circle cx="${markerX}" cy="${profileHeight - 8 - (values[centerRow][Math.min(endColumn, Math.round(progress * endColumn))] - low) / Math.max(high - low, 1) * (profileHeight - 25)}" r="4" fill="#fff"/></svg>`
    }
    renderer.render(scene, camera)
    const minEl = container.closest('.flight-sandbox')
    if (minEl) {
      const write = (id: string, value: string) => { minEl.querySelectorAll<HTMLElement>(`[data-flight-readout="${id}"]`).forEach(element => { element.textContent = value }) }
      write('min-agl', `${metrics.minAgl.toFixed(0)} m`)
      write('current-agl', `${(nextMode === 'terrain_following' ? nextTarget : base - sampleTerrain(Math.floor(progress * (columns - 1))) + nextTarget).toFixed(0)} m`)
      write('max-gsd', `${metrics.maxGsd.toFixed(3)} m/px`)
      write('max-agl', `${metrics.maxAgl.toFixed(0)} m`)
      const warnings = [metrics.collision ? '山脊净空 <40 m：撞山红警' : '', metrics.gsdFail ? '深谷 GSD >0.17 m/px：超出规划分辨率红线' : ''].filter(Boolean)
      write('line-status', isTeaching ? '教学示意：不可代表链路实测' : metrics.occluded ? 'LOS 遮挡：当前链路不可用' : 'LOS 通视：当前剖面可用')
      write('min-clearance', isTeaching ? '教学示意' : `${metrics.minClearance!.toFixed(1)} m`)
      write('link-rate', isTeaching ? '教学示意' : `${metrics.linkAvailability!.toFixed(1)}%`)
      write('coverage', '暂无后端规划结果')
      write('battery', '未提供调度结果')
      write('resolution', `${(1 / metrics.maxGsd).toFixed(1)} × ${(1 / metrics.maxGsd).toFixed(1)} px / 1 m²`)
      write('progress', `${Math.round(progress * 100)}%`)
      write('fire-status', isTeaching ? '教学地形：示意估算，非实测判读' : '真实火点识别结果未提供')
      write('alarm', metrics.occluded ? '链路告警 · LOS 地形遮挡' : metrics.collision ? '红色告警 · 净空不足 / 山脊撞山风险' : metrics.gsdFail ? '橙色告警 · GSD 超过规划红线' : '当前无告警')
      const demResolution = input.dem?.resolution_m ?? input.dem?.grid_spacing_m ?? input.sources?.dem?.resolution_m ?? input.sources?.dem?.grid_spacing_m ?? input.terrain?.grid_spacing_m
      write('source', isTeaching ? '教学 fixture 地形（明确示意，非真实 DEM）' : `DEM ${demResolution ? `· 网格间距 ${demResolution} m` : '· 分辨率未提供'} · ${sourceStatus ? '来源已核验' : '来源未核验'}`)
      const warning = minEl.querySelector<HTMLElement>('[data-flight-readout="line-status"]')
      if (warning) warning.className = `sandbox-status ${metrics.collision || metrics.gsdFail ? 'is-bad' : 'is-good'}`
      const alarm = minEl.querySelector<HTMLElement>('[data-flight-readout="alarm"]')
      if (alarm) alarm.className = `alarm-indicator ${metrics.collision ? 'is-bad' : metrics.gsdFail ? 'is-warn' : 'is-good'}`
      const firePixel = minEl.querySelector<HTMLElement>('.fire-pixel')
      if (firePixel) firePixel.style.setProperty('--pixel-count', String(Math.max(1, Math.min(10, Math.floor(1 / metrics.maxGsd)))))
    }
    return { ...metrics, terrainSource: isTeaching ? 'teaching' : 'dem', minClearance: isTeaching ? null : metrics.minClearance, occluded: isTeaching ? null : metrics.occluded, linkAvailability: isTeaching ? null : metrics.linkAvailability }
  }
  const resize = () => {
    const w = Math.max(1, container.clientWidth)
    const h = Math.max(1, container.clientHeight)
    camera.aspect = w / h
    camera.updateProjectionMatrix()
    renderer.setSize(w, h)
    renderer.render(scene, camera)
  }
  const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize)
  observer?.observe(container)
  window.addEventListener('resize', resize)
  update(mode, targetAgl, progress, strategy)
  return Object.assign(update, { dispose: () => { observer?.disconnect(); window.removeEventListener('resize', resize); geometry.dispose(); mountain.material.dispose(); canopyGeometry.dispose(); canopyMaterials.forEach(material => material.dispose()); boundary.geometry.dispose(); (boundary.material as THREE.Material).dispose(); flightLine.children.forEach(child => { (child as THREE.Line).geometry?.dispose(); ((child as THREE.Line).material as THREE.Material)?.dispose() }); renderer.dispose(); renderer.domElement.remove() } })
}
