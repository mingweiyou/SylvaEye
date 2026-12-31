type Point = { x: number; y: number }

export function drawTerrain(canvas: HTMLCanvasElement, data: any, overlays: any = {}, overlaysOnly = false): void {
  const context = canvas.getContext('2d')
  if (!context) return
  const ratio = typeof window === 'undefined' ? 1 : window.devicePixelRatio || 1
  const width = Math.max(1, canvas.clientWidth)
  const height = Math.max(1, canvas.clientHeight)
  canvas.width = width * ratio
  canvas.height = height * ratio
  context.setTransform(ratio, 0, 0, ratio, 0, 0)
  context.clearRect(0, 0, width, height)
  if (!overlaysOnly) {
    context.fillStyle = '#16251e'
    context.fillRect(0, 0, width, height)
  }

  const dem = data?.dem_values || data?.dem?.values || data?.dem_grid?.values || data?.terrain?.dem?.values
  const riskGrid = data?.risk_grid
  const rows = Array.isArray(dem) ? dem.length : Array.isArray(riskGrid) ? riskGrid.length : 0
  const cols = rows ? Math.max(1, ...((Array.isArray(dem) ? dem : riskGrid).map((row: unknown) => Array.isArray(row) ? row.length : 0))) : 0
  if (rows && cols) {
    const values = !overlaysOnly && Array.isArray(dem) ? dem : null
    const validElevations = values?.flat().filter((value: unknown) => typeof value === 'number' && Number.isFinite(value)) || []
    const minElevation = validElevations.length ? Math.min(...validElevations) : 0
    const maxElevation = validElevations.length ? Math.max(...validElevations) : 0
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const x = c * width / cols
        const y = r * height / rows
        const cellWidth = width / cols + 1
        const cellHeight = height / rows + 1
        if (values && Number.isFinite(values[r]?.[c])) {
          const elevation = maxElevation === minElevation ? 0.5 : (values[r][c] - minElevation) / (maxElevation - minElevation)
          context.fillStyle = elevationGradient(elevation)
          context.fillRect(x, y, cellWidth, cellHeight)
        }
        const risk = overlays.layers?.risk === false ? null : riskGrid?.[r]?.[c]
        if (typeof risk === 'number' && Number.isFinite(risk)) {
          context.globalAlpha = 0.58
          context.fillStyle = riskGradient(Math.max(0, Math.min(1, risk)))
          context.fillRect(x, y, cellWidth, cellHeight)
          context.globalAlpha = 1
        }
      }
    }
  } else if (!overlaysOnly) {
    context.fillStyle = '#b8d6bd'
    context.font = '14px system-ui'
    context.fillText('暂无经核验的 DEM / 风险栅格', 16, 28)
  }

  const bounds = data?.dem_bounds || data?.bbox || data?.terrain?.bbox || data?.sector?.bbox || overlays.geographicBounds
  const gridBounds = data?.dem_bounds || data?.bbox || data?.terrain?.bbox || data?.sector?.bbox || (rows && cols ? { west: 0, south: 0, east: (cols - 1) * Number(data?.terrain?.grid_spacing_m || data?.grid_spacing_m || data?.dem?.grid_spacing_m || 1), north: (rows - 1) * Number(data?.terrain?.grid_spacing_m || data?.grid_spacing_m || data?.dem?.grid_spacing_m || 1) } : null)
  if (overlays.selection) drawSelection(context, overlays.selection, width, height)
  const routeBounds = gridBounds || bounds
  const roads = overlays.layers?.roads === false ? [] : features(data?.roads || data?.osm?.features).filter((feature: any) => feature?.properties?.highway || String(feature?.properties?.kind || '').toLowerCase().includes('road'))
  const waterFeatures = [...features(data?.water_points), ...features(data?.osm?.features).filter((feature: any) => feature?.properties?.water || feature?.properties?.waterway || feature?.properties?.natural === 'water' || String(feature?.properties?.kind || '').toLowerCase().includes('water'))]
  roads.forEach((feature: any) => drawGeometry(context, feature, width, height, '#e2c27d', routeBounds))
  waterFeatures.forEach((feature: any) => {
    if (feature?.geometry?.type === 'Point') drawPoint(context, feature, width, height, '#77bfea', bounds)
    else drawGeometry(context, feature, width, height, '#77bfea', routeBounds)
  })
  const fireFeatures = overlays.layers?.signals === false ? [] : features(data?.fire_points || data?.firms_hotspots)
  fireFeatures.forEach((feature: any) => drawPoint(context, feature, width, height, '#ff865f', bounds))
  if (overlays.waterPoint) drawPoint(context, overlays.waterPoint, width, height, '#56c8ff', bounds)
  const routes = overlays.layers?.route === false ? [] : overlays.routes || []
  routes.forEach((route: any) => {
    const waypoints = route?.waypoints
    if (Array.isArray(waypoints)) drawLocalRoute(context, waypoints, width, height, gridBounds, '#78d4a0')
    else drawGeometry(context, route, width, height, '#78d4a0', routeBounds)
  })
  const spread = overlays.layers?.signals === false ? null : overlays.spread
  if (spread) drawGeometry(context, spread, width, height, '#ec5b5b', bounds, true)
  if (overlays.layers?.signals !== false) (data?.fire_line || data?.fireline || data?.fire_lines || []).forEach((line: any) => drawGeometry(context, line, width, height, '#ec5b5b', routeBounds, true))
}

function drawSelection(context: CanvasRenderingContext2D, selection: { x: number; y: number }, width: number, height: number): void {
  const x = selection.x * width
  const y = selection.y * height
  context.beginPath()
  context.arc(x, y, 9, 0, Math.PI * 2)
  context.strokeStyle = '#fff1a8'
  context.lineWidth = 2
  context.stroke()
  context.beginPath()
  context.arc(x, y, 2, 0, Math.PI * 2)
  context.fillStyle = '#fff1a8'
  context.fill()
}

function features(value: any): any[] {
  if (Array.isArray(value)) return value
  if (Array.isArray(value?.features)) return value.features
  return value?.geometry ? [value] : []
}

function elevationGradient(value: number): string {
  const red = Math.round(39 + value * 90)
  const green = Math.round(93 + value * 87)
  const blue = Math.round(68 + value * 48)
  return `rgb(${red}, ${green}, ${blue})`
}

function riskGradient(value: number): string {
  const red = Math.round(75 + value * 180)
  const green = Math.round(170 - value * 100)
  const blue = Math.round(105 - value * 45)
  return `rgb(${red}, ${green}, ${blue})`
}

function drawPoint(context: CanvasRenderingContext2D, item: any, width: number, height: number, color: string, bounds: any): void {
  const coordinate = item?.geometry?.coordinates || (item?.longitude !== undefined && item?.latitude !== undefined ? [item.longitude, item.latitude] : null)
  const point = project(coordinate, width, height, bounds)
  if (!point) return
  context.fillStyle = color
  context.beginPath()
  context.arc(point.x, point.y, 4, 0, Math.PI * 2)
  context.fill()
}

function drawLocalRoute(context: CanvasRenderingContext2D, waypoints: number[][], width: number, height: number, bounds: any, color: string): void {
  const points = waypoints.map(([x, y]) => project([x, y], width, height, bounds)).filter(Boolean) as Point[]
  if (points.length < 2) return
  context.strokeStyle = color
  context.lineWidth = 2.5
  context.beginPath()
  points.forEach((point, index) => index ? context.lineTo(point.x, point.y) : context.moveTo(point.x, point.y))
  context.stroke()
}

function drawGeometry(context: CanvasRenderingContext2D, item: any, width: number, height: number, color: string, bounds: any, fill = false): void {
  const geometry = item?.geometry || item
  const coordinates = geometry?.coordinates
  if (!Array.isArray(coordinates)) return
  let lines: unknown[][] = []
  if (geometry.type === 'LineString') lines = [coordinates]
  else if (geometry.type === 'MultiLineString') lines = coordinates
  else if (geometry.type === 'Polygon') lines = coordinates
  else if (geometry.type === 'MultiPolygon') lines = coordinates.flat()
  else if (coordinates.length && typeof coordinates[0]?.[0] === 'number') lines = [coordinates]
  lines.forEach(line => {
    const points = line.map((coordinate: unknown) => project(coordinate, width, height, bounds)).filter(Boolean) as Point[]
    if (points.length < 2) return
    context.beginPath()
    points.forEach((point, index) => index ? context.lineTo(point.x, point.y) : context.moveTo(point.x, point.y))
    if (fill) {
      context.closePath()
      context.globalAlpha = 0.2
      context.fillStyle = color
      context.fill()
      context.globalAlpha = 1
    }
    context.strokeStyle = color
    context.lineWidth = fill ? 2 : 1.5
    context.stroke()
  })
}

function project(coordinate: any, width: number, height: number, bounds: any): Point | null {
  if (!Array.isArray(coordinate) || coordinate.length < 2 || !coordinate.every((value: unknown) => typeof value === 'number' && Number.isFinite(value))) return null
  const [x, y] = coordinate
  const west = Number(bounds?.west ?? 0)
  const east = Number(bounds?.east ?? 1)
  const south = Number(bounds?.south ?? 0)
  const north = Number(bounds?.north ?? 1)
  if (!(east > west && north > south)) return null
  return { x: ((x - west) / (east - west)) * width, y: (1 - (y - south) / (north - south)) * height }
}
