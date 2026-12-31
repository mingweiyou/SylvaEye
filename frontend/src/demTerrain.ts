import {
  BoxGeometry,
  BufferGeometry,
  CanvasTexture,
  CatmullRomCurve3,
  CircleGeometry,
  Color,
  ConeGeometry,
  CylinderGeometry,
  DirectionalLight,
  DoubleSide,
  Float32BufferAttribute,
  GridHelper,
  Group,
  HemisphereLight,
  InstancedMesh,
  Line,
  LineBasicMaterial,
  Material,
  MathUtils,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Object3D,
  PerspectiveCamera,
  Points,
  PointsMaterial,
  Scene,
  SphereGeometry,
  Sprite,
  SpriteMaterial,
  TorusGeometry,
  Vector3,
  WebGLRenderer,
} from 'three'

type DemInput = {
  dem_values?: unknown
  dem_bounds?: { west?: number; south?: number; east?: number; north?: number }
  teaching_example?: boolean
}

export function routeAltitudeAboveGround(agl: number, verticalScale: number): number {
  return agl * verticalScale
}

export type TerrainRoute =
  | { key: string; kind: 'builtin'; index: 0 | 1; name: string }
  | { key: string; kind: 'local'; name: string; waypoints: [number, number][] }
  | { key: string; kind: 'geographic'; name: string; waypoints: { longitude: number; latitude: number }[] }

const AUTO_CRUISE_SPEED_MPS = 36
const MANUAL_FLIGHT_SPEED_MPS = 36

export type FlightControlState = { mode: 'idle' | 'auto' | 'manual'; routeIndex: number; agl: number; speed: number; keys: string[]; progress: number; xRatio: number; zRatio: number }
export type TerrainFlightController = { setState: (state: FlightControlState) => void; getTelemetry: () => { xRatio: number; zRatio: number; agl: number; speed: number; progress: number; coverageRate: number; coveredAreaKm2: number; distanceKm: number }; dispose: () => void }

function renderDemValues(data: DemInput, sourceRows: number[][]): number[][] {
  const teachingDem = data.teaching_example === true
  const subdivision = teachingDem ? 4 : 1
  return Array.from({ length: (sourceRows.length - 1) * subdivision + 1 }, (_, row) => {
    const sourceY = row / subdivision
    const y0 = Math.min(Math.floor(sourceY), sourceRows.length - 1)
    const y1 = Math.min(y0 + 1, sourceRows.length - 1)
    const fy = sourceY - y0
    return Array.from({ length: (sourceRows[0].length - 1) * subdivision + 1 }, (_, column) => {
      const sourceX = column / subdivision
      const x0 = Math.min(Math.floor(sourceX), sourceRows[0].length - 1)
      const x1 = Math.min(x0 + 1, sourceRows[0].length - 1)
      const fx = sourceX - x0
      const top = sourceRows[y0][x0] * (1 - fx) + sourceRows[y0][x1] * fx
      const bottom = sourceRows[y1][x0] * (1 - fx) + sourceRows[y1][x1] * fx
      return top * (1 - fy) + bottom * fy
    })
  })
}

export function buildDemGeometry(data: DemInput): BufferGeometry | null {
  const values = data.dem_values
  const bounds = data.dem_bounds
  if (!Array.isArray(values) || values.length < 2 || !bounds) return null
  const rows = values as unknown[]
  if (!rows.every(row => Array.isArray(row) && row.length === (rows[0] as unknown[]).length) || (rows[0] as unknown[]).length < 2) return null
  const { west, east, south, north } = bounds
  if (![west, east, south, north].every(value => typeof value === 'number' && Number.isFinite(value)) || !(east! > west! && north! > south!)) return null
  const sourceRows = rows as number[][]
  for (const row of sourceRows) {
    for (const elevation of row) {
      if (typeof elevation !== 'number' || !Number.isFinite(elevation)) return null
    }
  }
  const renderRows = renderDemValues(data, sourceRows)
  const renderRowsCount = renderRows.length
  const renderColumnsCount = renderRows[0].length
  const minElevation = Math.min(...renderRows.flat())
  const maxElevation = Math.max(...renderRows.flat())
  const centerLatitude = ((south! + north!) / 2) * Math.PI / 180
  const width = (east! - west!) * 111320 * Math.cos(centerLatitude)
  const depth = (north! - south!) * 110540
  const positions: number[] = []
  const colors: number[] = []
  const color = new Color()

  for (let row = 0; row < renderRowsCount; row++) {
    for (let column = 0; column < renderColumnsCount; column++) {
      const elevation = renderRows[row][column]
      positions.push(column / (renderColumnsCount - 1) * width - width / 2, elevation - minElevation, row / (renderRowsCount - 1) * depth - depth / 2)
      color.setHSL(0.30 - (maxElevation === minElevation ? 0 : (elevation - minElevation) / (maxElevation - minElevation)) * 0.22, 0.48, 0.38 + (maxElevation === minElevation ? 0 : (elevation - minElevation) / (maxElevation - minElevation)) * 0.22)
      colors.push(color.r, color.g, color.b)
    }
  }

  const indices: number[] = []
  for (let row = 0; row < renderRowsCount - 1; row++) {
    for (let column = 0; column < renderColumnsCount - 1; column++) {
      const topLeft = row * renderColumnsCount + column
      const topRight = topLeft + 1
      const bottomLeft = topLeft + renderColumnsCount
      const bottomRight = bottomLeft + 1
      indices.push(topLeft, bottomLeft, topRight, topRight, bottomLeft, bottomRight)
    }
  }
  const geometry = new BufferGeometry()
  geometry.setAttribute('position', new Float32BufferAttribute(positions, 3))
  geometry.setAttribute('color', new Float32BufferAttribute(colors, 3))
  geometry.setIndex(indices)
  geometry.computeVertexNormals()
  return geometry
}

// buildDemGeometry has already removed the minimum elevation.
export function scaleRelativeHeights(geometry: BufferGeometry, verticalScale: number) {
  const vertices = geometry.getAttribute('position')
  for (let i=0;i<vertices.count;i++) vertices.setY(i,vertices.getY(i)*verticalScale)
  vertices.needsUpdate = true
  geometry.computeVertexNormals()
}

export function mountDemTerrain(container: HTMLElement, data: DemInput, routes: TerrainRoute[] = []): TerrainFlightController | null {
  const geometry = buildDemGeometry(data)
  if (!geometry) return null
  let renderer: WebGLRenderer
  try {
    renderer = new WebGLRenderer({ antialias: false })
  } catch {
    geometry.dispose()
    return null
  }

  const scene = new Scene()
  scene.background = new Color('#101e18')
  const width = Math.max(1, container.clientWidth)
  const height = Math.max(1, container.clientHeight)
  const bounds = data.dem_bounds!
  const meanLatitude = ((bounds.south! + bounds.north!) / 2) * Math.PI / 180
  const terrainWidth = (bounds.east! - bounds.west!) * 111320 * Math.cos(meanLatitude)
  const terrainDepth = (bounds.north! - bounds.south!) * 110540
  const demRows = data.dem_values as number[][]
  const elevations = demRows.flat()
  const minElevation = Math.min(...elevations)
  const maxElevation = Math.max(...elevations)
  const renderRows = renderDemValues(data, demRows)
  const renderElevations = renderRows.flat()
  const renderMinElevation = Math.min(...renderElevations)
  const renderMaxElevation = Math.max(...renderElevations)
  const verticalScale = Math.max(1, Math.max(terrainWidth, terrainDepth) * 0.24 / Math.max(renderMaxElevation - renderMinElevation, 1))
  const terrainHeight = (renderMaxElevation - renderMinElevation) * verticalScale
  scaleRelativeHeights(geometry,verticalScale)
  const maxSpan = Math.max(terrainWidth, terrainDepth)
  const spacingX = terrainWidth / Math.max(demRows[0].length - 1, 1)
  const spacingZ = terrainDepth / Math.max(demRows.length - 1, 1)
  const droneScale = Math.max(2.8, maxSpan * 0.0007)
  const camera = new PerspectiveCamera(43, width / height, 0.1, maxSpan * 6)
  const target = new Vector3(0, terrainHeight * 0.32, 0)
  let azimuth = 0.22
  let polar = 0.93
  let distance = maxSpan * 1.56
  const updateCamera = () => {
    camera.position.set(
      target.x + distance * Math.sin(polar) * Math.sin(azimuth),
      target.y + distance * Math.cos(polar),
      target.z + distance * Math.sin(polar) * Math.cos(azimuth),
    )
    camera.lookAt(target)
  }
  updateCamera()

  scene.add(new HemisphereLight(0xd9f4df, 0x253b2d, 2.2))
  const sunlight = new DirectionalLight(0xffedcc, 2.8)
  sunlight.position.set(-terrainWidth * 0.45, Math.max(terrainHeight, 100) * 2, terrainDepth * 0.5)
  scene.add(sunlight)

  const terrainMaterial = new MeshStandardMaterial({ vertexColors: true, roughness: 0.92, metalness: 0.02, side: DoubleSide })
  const mesh = new Mesh(geometry, terrainMaterial)
  scene.add(mesh)
  const wireMaterial = new MeshBasicMaterial({ color: 0x8be5a9, wireframe: true, transparent: true, opacity: 0.12 })
  const wire = new Mesh(geometry, wireMaterial)
  wire.position.y = 0.6
  scene.add(wire)
  const grid = new GridHelper(maxSpan, 20, 0x7dbb8d, 0x47705a)
  grid.position.y = -Math.max(terrainHeight * 0.035, 2)
  scene.add(grid)

  const treeCount = 64
  const trunkGeometry = new CylinderGeometry(1.5, 2.1, 1, 5)
  trunkGeometry.translate(0, 0.5, 0)
  const crownGeometry = new ConeGeometry(1, 1, 6)
  crownGeometry.translate(0, 0.5, 0)
  const trunks = new InstancedMesh(trunkGeometry, new MeshStandardMaterial({ color: 0x694229, roughness: 1 }), treeCount)
  const crowns = new InstancedMesh(crownGeometry, new MeshStandardMaterial({ color: 0x176444, roughness: 0.95 }), treeCount)
  const crownHighlights = new InstancedMesh(crownGeometry, new MeshStandardMaterial({ color: 0x287a4c, roughness: 0.95 }), treeCount)
  const dummy = new Object3D()
  let seed = 2026
  const random = () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296 }
  const sampleHeight = (x: number, z: number) => {
    const row = Math.max(0, Math.min(renderRows.length - 1, (z / terrainDepth + 0.5) * (renderRows.length - 1)))
    const col = Math.max(0, Math.min(renderRows[0].length - 1, (x / terrainWidth + 0.5) * (renderRows[0].length - 1)))
    const r0 = Math.floor(row), c0 = Math.floor(col)
    const r1 = Math.min(r0 + 1, renderRows.length - 1), c1 = Math.min(c0 + 1, renderRows[0].length - 1)
    const fy = row - r0, fx = col - c0
    return ((renderRows[r0][c0] * (1 - fx) + renderRows[r0][c1] * fx) * (1 - fy) + (renderRows[r1][c0] * (1 - fx) + renderRows[r1][c1] * fx) * fy - renderMinElevation) * verticalScale
  }
  let placedTrees = 0
  while (placedTrees < treeCount) {
    const x = (random() - 0.5) * terrainWidth * 0.94
    const z = (random() - 0.5) * terrainDepth * 0.94
    const y = sampleHeight(x, z)
    const scale = 14 + random() * 18
    dummy.position.set(x, y, z)
    dummy.rotation.y = random() * Math.PI * 2
    dummy.scale.set(scale * 0.12, scale, scale * 0.12)
    dummy.updateMatrix()
    trunks.setMatrixAt(placedTrees, dummy.matrix)
    dummy.position.y = y + scale * 0.54
    dummy.scale.set(scale * 0.65, scale * 0.85, scale * 0.65)
    dummy.updateMatrix()
    crowns.setMatrixAt(placedTrees, dummy.matrix)
    dummy.position.y = y + scale * 0.83
    dummy.scale.set(scale * 0.42, scale * 0.63, scale * 0.42)
    dummy.updateMatrix()
    crownHighlights.setMatrixAt(placedTrees, dummy.matrix)
    placedTrees++
  }
  scene.add(trunks, crowns, crownHighlights)

  const builtinRoutes = [
    [new Vector3(-terrainWidth * 0.36, 0, -terrainDepth * 0.28), new Vector3(terrainWidth * 0.28, 0, -terrainDepth * 0.3), new Vector3(terrainWidth * 0.34, 0, terrainDepth * 0.24), new Vector3(-terrainWidth * 0.28, 0, terrainDepth * 0.3)],
    [new Vector3(-terrainWidth * 0.32, 0, terrainDepth * 0.3), new Vector3(-terrainWidth * 0.18, 0, -terrainDepth * 0.25), new Vector3(terrainWidth * 0.18, 0, terrainDepth * 0.22), new Vector3(terrainWidth * 0.34, 0, -terrainDepth * 0.28)],
  ]
  const presetRoutes = routes.map(route => {
    if (route.kind === 'builtin') return builtinRoutes[route.index]
    const points = route.kind === 'geographic'
      ? route.waypoints.map(({ longitude, latitude }) => new Vector3(
        MathUtils.clamp((longitude - bounds.west!) * 111320 * Math.cos(meanLatitude) - terrainWidth / 2, -terrainWidth / 2, terrainWidth / 2),
        0,
        MathUtils.clamp((bounds.north! - latitude) * 110540 - terrainDepth / 2, -terrainDepth / 2, terrainDepth / 2),
      ))
      : route.waypoints.map(([x, z]) => new Vector3(
        MathUtils.clamp(x, -terrainWidth / 2, terrainWidth / 2),
        0,
        MathUtils.clamp(z, -terrainDepth / 2, terrainDepth / 2),
      ))
    return points.length > 1 ? points : builtinRoutes[0]
  })
  const flightCurves = presetRoutes.map(points => new CatmullRomCurve3(points, true, 'centripetal'))
  let controlState: FlightControlState = { mode: 'idle', routeIndex: 0, agl: 100, speed: AUTO_CRUISE_SPEED_MPS, keys: [], progress: 0, xRatio: -0.36, zRatio: -0.28 }
  const coverageColumns = 20
  const coverageRows = 20
  const coveredCells = new Set<number>()
  let distanceTravelled = 0
  let previousFlightPosition: Vector3 | null = null
  const markCoverage = (position: Vector3, agl: number) => {
    const cellWidth = terrainWidth / coverageColumns
    const cellDepth = terrainDepth / coverageRows
    const radiusX = Math.max(agl * 0.7, cellWidth * 0.75)
    const radiusZ = Math.max(agl * 0.7, cellDepth * 0.75)
    const minColumn = Math.max(0, Math.floor((position.x - radiusX + terrainWidth / 2) / cellWidth))
    const maxColumn = Math.min(coverageColumns - 1, Math.floor((position.x + radiusX + terrainWidth / 2) / cellWidth))
    const minRow = Math.max(0, Math.floor((position.z - radiusZ + terrainDepth / 2) / cellDepth))
    const maxRow = Math.min(coverageRows - 1, Math.floor((position.z + radiusZ + terrainDepth / 2) / cellDepth))
    for (let row = minRow; row <= maxRow; row++) {
      for (let column = minColumn; column <= maxColumn; column++) {
        const cellX = (column + 0.5) * cellWidth - terrainWidth / 2
        const cellZ = (row + 0.5) * cellDepth - terrainDepth / 2
        if (((cellX - position.x) / radiusX) ** 2 + ((cellZ - position.z) / radiusZ) ** 2 <= 1) coveredCells.add(row * coverageColumns + column)
      }
    }
  }
  const coverageAreaKm2 = terrainWidth * terrainDepth / 1_000_000 / (coverageColumns * coverageRows)
  const flightHeight = Math.max(45, terrainHeight * 0.11)
  const routeGeometry = new BufferGeometry()
  const routeLine = new Line(routeGeometry, new LineBasicMaterial({ color: 0x75f0be, transparent: true, opacity: 0.72 }))
  scene.add(routeLine)
  const waypointsGeometry = new BufferGeometry()
  const waypoints = new Points(waypointsGeometry, new PointsMaterial({ color: 0xd9ff8a, size: Math.max(6, droneScale * 5), sizeAttenuation: false }))
  scene.add(waypoints)
  const routeHeight = (point: Vector3) => sampleHeight(point.x, point.z) + controlState.agl * verticalScale
  const updateRouteVisuals = (routeIndex: number) => {
    if (!flightCurves[routeIndex]) return
    routeGeometry.setFromPoints(presetRoutes[routeIndex].map(point => new Vector3(point.x, routeHeight(point), point.z)))
    waypointsGeometry.setFromPoints(presetRoutes[routeIndex].map(point => new Vector3(point.x, routeHeight(point) + 2, point.z)))
  }
  updateRouteVisuals(0)

  const drone = new Group()
  drone.visible = routes.length > 0
  const aircraftScale = droneScale * 3
  drone.scale.setScalar(aircraftScale)
  const darkMetal = new MeshBasicMaterial({ color: 0xffb52e })
  const carbon = new MeshBasicMaterial({ color: 0xf1fff7 })
  const body = new Mesh(new BoxGeometry(8, 3.2, 10), darkMetal)
  drone.add(body)
  const battery = new Mesh(new BoxGeometry(4.5, 2.3, 5), new MeshStandardMaterial({ color: 0x45614f, roughness: 0.55 }))
  battery.position.y = 2.2
  drone.add(battery)
  const nose = new Mesh(new SphereGeometry(1.8, 12, 10), new MeshBasicMaterial({ color: 0xffb940 }))
  nose.position.set(0, -1, 5)
  drone.add(nose)
  const rotors: Group[] = []
  for (const [x, z] of [[-15, -13], [15, -13], [-15, 13], [15, 13]]) {
    const arm = new Mesh(new CylinderGeometry(0.8, 1, Math.hypot(x, z), 8), carbon)
    arm.position.set(x / 2, 0, z / 2)
    arm.rotation.z = Math.atan2(x, z)
    drone.add(arm)
    const motor = new Mesh(new CylinderGeometry(2.4, 2.8, 2.3, 10), darkMetal)
    motor.position.set(x, 1.2, z)
    drone.add(motor)
    const rotor = new Group()
    rotor.add(new Mesh(new CircleGeometry(11, 20), new MeshBasicMaterial({ color: 0x23a47a, transparent: true, opacity: 0.5, side: DoubleSide })))
    for (let blade = 0; blade < 2; blade++) {
      const prop = new Mesh(new BoxGeometry(17, 0.22, 1.35), new MeshBasicMaterial({ color: 0xa8e7cb, transparent: true, opacity: 0.78 }))
      prop.rotation.y = blade * Math.PI / 2
      rotor.add(prop)
    }
    rotor.position.set(x, 2.5, z)
    drone.add(rotor)
    rotors.push(rotor)
    const led = new Mesh(new SphereGeometry(1.05, 8, 8), new MeshBasicMaterial({ color: x < 0 ? 0xff645d : 0x62efb1 }))
    led.position.set(x, 0.4, z)
    drone.add(led)
  }
  const landing = new Mesh(new BoxGeometry(25, 1.1, 1.2), carbon)
  landing.position.y = -5
  drone.add(landing)
  const landingOther = landing.clone()
  landingOther.rotation.y = Math.PI / 2
  drone.add(landingOther)
  scene.add(drone)
  const droneGlow = new Mesh(new TorusGeometry(31 * aircraftScale, Math.max(1.3, 2 * aircraftScale), 8, 48), new MeshBasicMaterial({ color: 0x2ca875, transparent: true, opacity: 0.95, depthTest: false }))
  droneGlow.rotation.x = Math.PI / 2
  scene.add(droneGlow)

  const droneMarker = new Sprite(new SpriteMaterial({ color: 0xffc14d, depthTest: false }))
  droneMarker.scale.set(120, 120, 1)
  const markerCanvas = document.createElement('canvas')
  markerCanvas.width = 256
  markerCanvas.height = 128
  const markerContext = markerCanvas.getContext('2d')!
  markerContext.fillStyle = 'rgba(5, 18, 13, 0.82)'
  markerContext.strokeStyle = '#ffd27a'
  markerContext.lineWidth = 4
  markerContext.beginPath()
  markerContext.roundRect(4, 4, 248, 120, 18)
  markerContext.fill()
  markerContext.stroke()
  markerContext.fillStyle = '#fff0c1'
  markerContext.font = 'bold 34px sans-serif'
  markerContext.textAlign = 'center'
  markerContext.fillText('SIM UAV', 128, 54)
  markerContext.fillStyle = '#ffd27a'
  markerContext.font = 'bold 27px sans-serif'
  markerContext.fillText('仿真巡航', 128, 98)
  droneMarker.material.map = new CanvasTexture(markerCanvas)
  scene.add(droneMarker)

  renderer.setPixelRatio(1)
  renderer.setSize(width, height)
  renderer.domElement.classList.add('dem-terrain-canvas')
  renderer.domElement.setAttribute('aria-label', '可鼠标拖动旋转和滚轮缩放的三维林区地形，显示模拟无人机巡航')
  container.prepend(renderer.domElement)

  let dragging = false
  let dragged = false
  let dragStartX = 0
  let dragStartY = 0
  let lastX = 0
  let lastY = 0
  const pointerDown = (event: PointerEvent) => {
    dragging = true
    dragged = false
    dragStartX = lastX = event.clientX
    dragStartY = lastY = event.clientY
    renderer.domElement.setPointerCapture(event.pointerId)
  }
  const pointerMove = (event: PointerEvent) => {
    if (!dragging) return
    const dx = event.clientX - lastX
    const dy = event.clientY - lastY
    if (Math.abs(dx) + Math.abs(dy) > 2) dragged = true
    if (event.buttons === 2 || event.shiftKey) {
      const panScale = distance / Math.max(container.clientHeight, 1)
      const right = new Vector3(Math.cos(azimuth), 0, -Math.sin(azimuth))
      target.addScaledVector(right, -dx * panScale)
      target.y += dy * panScale
    } else {
      azimuth -= dx * 0.006
      polar = MathUtils.clamp(polar + dy * 0.004, 0.12, 1.25)
    }
    lastX = event.clientX
    lastY = event.clientY
    updateCamera()
  }
  const pointerUp = () => { dragging = false; if (dragged) container.dataset.terrainDragged = 'true' }
  const wheel = (event: WheelEvent) => {
    event.preventDefault()
    distance = MathUtils.clamp(distance * Math.exp(event.deltaY * 0.001), maxSpan * 0.18, maxSpan * 2.8)
    updateCamera()
  }
  const contextMenu = (event: Event) => event.preventDefault()
  renderer.domElement.addEventListener('pointerdown', pointerDown)
  renderer.domElement.addEventListener('pointermove', pointerMove)
  renderer.domElement.addEventListener('pointerup', pointerUp)
  renderer.domElement.addEventListener('pointercancel', pointerUp)
  renderer.domElement.addEventListener('wheel', wheel, { passive: false })
  renderer.domElement.addEventListener('contextmenu', contextMenu)

  let animationFrame = 0
  const startedAt = performance.now()
  let previousFrame = startedAt
  const animate = (now: number) => {
    const elapsed = (now - startedAt) / 1000
    const deltaSeconds = Math.min((now - previousFrame) / 1000, 0.05)
    previousFrame = now
    const activeCurve = flightCurves[controlState.routeIndex]
    let position: Vector3
    let ahead: Vector3
    if (controlState.mode === 'auto') {
      controlState.progress = (controlState.progress + deltaSeconds * controlState.speed / Math.max(activeCurve.getLength(), 1)) % 1
      position = activeCurve.getPointAt(controlState.progress)
      position.y = routeHeight(position)
      controlState.xRatio = position.x / terrainWidth
      controlState.zRatio = position.z / terrainDepth
      ahead = activeCurve.getPointAt((controlState.progress + 0.002) % 1)
    } else if (controlState.mode === 'manual') {
      const speed = controlState.speed * deltaSeconds
      const diagonal = controlState.keys.length > 1 ? Math.SQRT1_2 : 1
      if (controlState.keys.includes('w')) controlState.zRatio -= speed * diagonal / terrainDepth
      if (controlState.keys.includes('s')) controlState.zRatio += speed * diagonal / terrainDepth
      if (controlState.keys.includes('a')) controlState.xRatio -= speed * diagonal / terrainWidth
      if (controlState.keys.includes('d')) controlState.xRatio += speed * diagonal / terrainWidth
      controlState.xRatio = MathUtils.clamp(controlState.xRatio, -0.43, 0.43)
      controlState.zRatio = MathUtils.clamp(controlState.zRatio, -0.43, 0.43)
      position = new Vector3(controlState.xRatio * terrainWidth, 0, controlState.zRatio * terrainDepth)
      ahead = position.clone().add(new Vector3(controlState.keys.includes('d') ? 1 : controlState.keys.includes('a') ? -1 : 0, 0, controlState.keys.includes('s') ? 1 : controlState.keys.includes('w') ? -1 : 0))
    } else {
      position = new Vector3(controlState.xRatio * terrainWidth, 0, controlState.zRatio * terrainDepth)
      ahead = position.clone().add(new Vector3(0, 0, -1))
    }
    const groundHeight = sampleHeight(position.x, position.z)
    drone.position.set(position.x, routeHeight(position), position.z)
    if (controlState.mode !== 'idle') {
      if (previousFlightPosition) {
        const segment = position.clone().sub(previousFlightPosition)
        const flightDistance = Math.hypot(segment.x, segment.z)
        distanceTravelled += flightDistance
        const steps = Math.max(1, Math.ceil(flightDistance / (Math.min(terrainWidth / coverageColumns, terrainDepth / coverageRows) * 0.45)))
        for (let step = 0; step <= steps; step++) markCoverage(previousFlightPosition.clone().lerp(position, step / steps), controlState.agl)
      } else {
        markCoverage(position, controlState.agl)
      }
      previousFlightPosition = position.clone()
    } else {
      previousFlightPosition = null
    }
    drone.rotation.y = Math.atan2(ahead.x - position.x, ahead.z - position.z)
    if (controlState.mode === 'idle') drone.position.y += Math.sin(elapsed * 3.5) * Math.max(verticalScale * 1.8, 1)
    droneGlow.position.set(drone.position.x, drone.position.y - 4, drone.position.z)
    droneGlow.scale.setScalar(0.94 + Math.sin(elapsed * 4) * 0.05)
    droneMarker.position.set(drone.position.x + 60 * aircraftScale, drone.position.y + 16 * aircraftScale, drone.position.z)
    droneMarker.material.opacity = controlState.mode === 'idle' ? 0.92 : 1
    rotors.forEach((rotor, index) => { rotor.rotation.y = elapsed * (index % 2 ? -48 : 48) })
    renderer.render(scene, camera)
    animationFrame = requestAnimationFrame(animate)
  }
  const resize = () => {
    const nextWidth = Math.max(1, container.clientWidth)
    const nextHeight = Math.max(1, container.clientHeight)
    camera.aspect = nextWidth / nextHeight
    camera.updateProjectionMatrix()
    renderer.setSize(nextWidth, nextHeight)
  }
  const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize)
  observer?.observe(container)
  window.addEventListener('resize', resize)
  animationFrame = requestAnimationFrame(animate)
  return {
    setState: state => {
      const routeChanged = state.routeIndex !== controlState.routeIndex
      const modeChanged = state.mode !== controlState.mode
      const aglChanged = state.agl !== controlState.agl
      const progress = state.mode === 'auto' ? Math.max(0, Math.min(0.999, Number.isFinite(state.progress) ? state.progress : controlState.progress)) : controlState.progress
      const preserveManualPosition = controlState.mode === 'manual' && state.mode === 'manual'
      controlState = {
        ...state,
        xRatio: preserveManualPosition ? controlState.xRatio : state.xRatio,
        zRatio: preserveManualPosition ? controlState.zRatio : state.zRatio,
        speed: Math.max(0, state.speed),
        routeIndex: MathUtils.clamp(state.routeIndex, 0, flightCurves.length - 1),
        progress: routeChanged || (modeChanged && state.mode === 'auto') ? 0 : progress,
      }
      if (routeChanged || aglChanged) updateRouteVisuals(controlState.routeIndex)
      else if (modeChanged && controlState.mode === 'auto') controlState.progress = 0
    },
    getTelemetry: () => ({ xRatio: controlState.xRatio, zRatio: controlState.zRatio, agl: controlState.agl, speed: controlState.mode === 'manual' ? (controlState.keys.length ? controlState.speed : 0) : controlState.mode === 'auto' ? controlState.speed : 0, progress: controlState.progress, coverageRate: coveredCells.size / (coverageColumns * coverageRows), coveredAreaKm2: coveredCells.size * coverageAreaKm2, distanceKm: distanceTravelled / 1000 }),
    dispose: () => {
      observer?.disconnect()
      window.removeEventListener('resize', resize)
      renderer.domElement.removeEventListener('pointerdown', pointerDown)
      renderer.domElement.removeEventListener('pointermove', pointerMove)
      renderer.domElement.removeEventListener('pointerup', pointerUp)
      renderer.domElement.removeEventListener('pointercancel', pointerUp)
      renderer.domElement.removeEventListener('wheel', wheel)
      renderer.domElement.removeEventListener('contextmenu', contextMenu)
      cancelAnimationFrame(animationFrame)
      const geometries = new Set<BufferGeometry>()
      const materials = new Set<Material>()
      scene.traverse(object => {
        if (!(object instanceof Mesh) && !(object instanceof Line) && !(object instanceof Points)) return
        geometries.add(object.geometry)
        const objectMaterials = Array.isArray(object.material) ? object.material : [object.material]
        objectMaterials.forEach(material => materials.add(material))
      })
      geometries.forEach(item => item.dispose())
      materials.forEach(item => item.dispose())
      renderer.dispose()
      renderer.forceContextLoss()
      renderer.domElement.remove()
    },
  }
}
