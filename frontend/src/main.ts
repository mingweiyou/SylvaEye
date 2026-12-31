import { assessIncident, comparePatrol, type PatrolABCompareRequest, type PatrolABCompareResponse, type PatrolABMetrics, createRoutePreset, deleteRoutePreset, fetchAgentExplanation, fetchAudit, fetchAuditExport, fetchHealth, fetchImagery, fetchImageryPreview, fetchRoutePresets, fetchSectors, fetchSettings, fetchWeather, fetchWeatherLocations, hitlDispatch, ingestSector, patchSettings, planPatrol, uploadImagery, type AgentExplanation, type DispatchAudit, type DispatchResult, type FireAssessment, type ImageryFile, type RoutePreset, type SystemSettings, type WeatherLocation, type WeatherResult } from './api'
import { drawTerrain } from './canvas'
import { startTeachingStream, type StreamState } from './stream'
import { canvasTerrainController } from './canvasTerrain'
import type { FlightControlState, TerrainFlightController, TerrainRoute } from './demTerrain'
import { displayValue } from './state'
import './style.css'

type Sector = { id: string; name: string; available: boolean; snapshot_id?: string | null; teaching_example?: boolean | null; verified_source?: boolean | null }
type MissionMode = 'wildfire' | 'forest_health'
type Planner = 'risk_weighted_multi' | 'uniform_single'
const app = document.querySelector<HTMLDivElement>('#app')!
const escape = (value: unknown) => displayValue(value).replace(/[&<>"']/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]!)
let sectors: Sector[] = []
let selectedSector = 'liangshan-teaching'
let mode: 'snapshot_only' | 'online_preferred' = 'snapshot_only'
let ingest: any = null
let health: any = null
let patrol: any = null
let patrolComparison: { input: PatrolABCompareRequest; result: PatrolABCompareResponse } | null = null
let streamState: StreamState = { status: 'disconnected', lastSequence: 0 }
let streamEvents: { type?: string; sequence?: number; [key: string]: unknown }[] = []
let stopStream: (() => void) | null = null
let relayEnabled = false
let plannerSelection: Planner = 'uniform_single'
let missionMode: MissionMode = 'wildfire'
let plannerUavCount = 1
let riskLayerEnabled = true
let loading = false
let error = ''
let flightController: TerrainFlightController | null = null
let terrainRenderId = 0
let flightActive = false
let selectedRoute = 0
let flightRoutes: TerrainRoute[] = []
let pressedKeys = new Set<string>()
let telemetryTimer = 0
let imgUrl = ''
let imageName = ''
let review = ''
let simulationFire: [number, number] | null = null
let controlMode: '自动' | '手动' = '自动'
let agl = 100
let flightSpeed = 36
let telemetryState = { xRatio: -0.36, zRatio: -0.28, agl, speed: 0, progress: 0, coverageRate: 0, coveredAreaKm2: 0, distanceKm: 0 }
let settings: SystemSettings = { mode: 'demo', drone: { address: null, port: null, baud_rate: null, protocol: null, connection_status: 'not_connected', verified: false }, cameras: [], weather_location: 'beijing', resources: { vehicles: 0, personnel: 0, equipment: 0 } }
let routePresets: RoutePreset[] = []
let weatherLocations: WeatherLocation[] = []
let imageryFiles: ImageryFile[] = []
let selectedImageryId = ''
let weatherResult: WeatherResult | null = null
let settingsError = ''
let settingsNotice = ''
let settingsBusy = false
let settingsView = false
type Workspace = 'sensing' | 'flight' | 'fire' | 'command'
let workspace: Workspace = 'sensing'
let fireAssessment: FireAssessment | null = null
let dispatchResult: DispatchResult | null = null
let dispatchAudit: DispatchAudit | null = null
let agentExplanation: AgentExplanation | { error: string } | null = null
let auditLookup = ''
let commanderName = ''
let commanderReason = ''
let commandBusy = false
let commandError = ''
let fireBusy = false
let fireError = ''
let assessmentLocation: [number, number] | null = null
let surfaceTemperature = 115
let backgroundTemperature = 20
let droneForm = { protocol: '', address: '', port: '', baud_rate: '' }
let cameraForm = { name: '', url: '' }
let resourceForm = { vehicles: 0, personnel: 0, equipment: 0 }
let dispatchResources = { vehicles: 0, personnel: 0, equipment: 0 }
let routeName = ''
let routeJson = '[{"longitude":116.4074,"latitude":39.9042},{"longitude":116.4174,"latitude":39.9142}]'

const sectorsMarkup = () => sectors.length
  ? sectors.map(item => `<option value="${escape(item.id)}" ${item.id === selectedSector ? 'selected' : ''} ${item.available ? '' : 'disabled'}>${escape(item.name)}${item.available ? '' : '（暂无快照）'}</option>`).join('')
  : '<option value="liangshan-teaching">样区列表载入中</option>'

const flightControlState = (): FlightControlState => ({ mode: flightActive ? (controlMode === '自动' ? 'auto' : 'manual') : 'idle', routeIndex: selectedRoute, agl, speed: flightSpeed, keys: [...pressedKeys], progress: telemetryState.progress, xRatio: telemetryState.xRatio, zRatio: telemetryState.zRatio })
const routeLabel = () => flightRoutes[selectedRoute]?.name || '林缘环线'
const snapshotGust = () => ingest?.weather?.gust_mps ?? ingest?.sources?.weather?.data?.gust_mps
const windGustStop = () => {
  const gust = snapshotGust()
  return typeof gust !== 'number' || !Number.isFinite(gust) || gust < 0 || gust > 12
}
const updatePressedKeys = (event: KeyboardEvent, pressed: boolean) => {
  const key = event.code.startsWith('Key') ? event.code.slice(3).toLowerCase() : event.key.toLowerCase()
  if (!['w', 'a', 's', 'd'].includes(key)) return
  const target = event.target as HTMLElement | null
  if (pressed && target?.closest('input:not([type="range"]), textarea, [contenteditable="true"]')) return
  if (!pressed) {
    pressedKeys.delete(key)
    sendFlightState()
    return
  }
  if (!flightActive || controlMode !== '手动' || settings.mode !== 'demo') return
  event.preventDefault()
  pressedKeys.add(key)
  sendFlightState()
}
document.addEventListener('keydown', event => updatePressedKeys(event, true), true)
document.addEventListener('keyup', event => updatePressedKeys(event, false), true)
window.addEventListener('blur', () => {
  pressedKeys.clear()
  sendFlightState()
})

function render(): void {
  if (flightController) telemetryState = flightController.getTelemetry()
  terrainRenderId++
  if (telemetryTimer) window.clearInterval(telemetryTimer)
  telemetryTimer = 0
  flightController?.dispose()
  flightController = null
  const weatherRaw = weatherResult?.status === 'available' ? weatherResult.weather : null
  const weather = weatherResult ? (weatherRaw ? { temperature_c: weatherRaw.current?.temperature_2m, relative_humidity_pct: weatherRaw.current?.relative_humidity_2m, wind_speed_mps: weatherRaw.current?.wind_speed_10m, gust_mps: weatherRaw.current?.wind_gusts_10m, source: weatherResult.source, observed_at: weatherRaw.current?.time } : null) : ingest?.weather || ingest?.sources?.weather?.data || null
  const demoMode = settings.mode === 'demo'
  const selectedImagery = imageryFiles.find(item => item.id === selectedImageryId) || imageryFiles[0]
  if (!selectedImageryId && selectedImagery) selectedImageryId = selectedImagery.id
  const hasImagery = !demoMode && Boolean(selectedImagery)
  const selectedImageryUrl = selectedImagery ? fetchImageryPreview(selectedImagery.id) : ''
  const dataMode = !demoMode && ingest?.terrain_mode === 'simulated' ? '真实模式 · 模拟地形未启用' : ingest?.terrain_mode === 'simulated' ? '模拟模式' : ingest?.terrain_mode === 'real' ? '真实地形 · 模拟无人机' : ingest?.teaching_example ? '教学数据' : ingest?.verified_source ? '来源已核验' : ingest ? '来源待核验' : '未载入数据'
  const simulation = demoMode ? ingest?.simulation || null : null
  const simulatedUav = simulation?.uav || null
  const simulatedTerrain = simulation?.terrain || null
  const timestamp = ingest?.snapshot_time || weather?.observed_at || weather?.updated_at
  const controlState = flightControlState()
  const flightTelemetry = telemetryState

  const bounds = ingest?.dem_bounds || ingest?.dem?.bounds || ingest?.bbox || ingest?.terrain?.bbox || ingest?.sector?.bbox
  const selectedRouteKey = flightRoutes[selectedRoute]?.key
  const routeCollection: TerrainRoute[] = [
    { key: 'builtin:forest-edge', kind: 'builtin', index: 0, name: '本地演示路线 1 · 林缘环线' },
    { key: 'builtin:ridge', kind: 'builtin', index: 1, name: '本地演示路线 2 · 山脊折线' },
  ]
  const plannedRoutes = Array.isArray(patrol?.routes) ? patrol.routes : []
  if (bounds) {
    const latitude = (Number(bounds.south) + Number(bounds.north)) / 2 * Math.PI / 180
    const width = (Number(bounds.east) - Number(bounds.west)) * 111320 * Math.cos(latitude)
    const depth = (Number(bounds.north) - Number(bounds.south)) * 110540
    const widthDegrees = Number(bounds.east) - Number(bounds.west)
    const depthDegrees = Number(bounds.north) - Number(bounds.south)
    plannedRoutes.forEach((route: any, index: number) => {
      const points = Array.isArray(route?.waypoints) ? route.waypoints : []
      const waypoints = points.filter((point: unknown) => Array.isArray(point) && point.length >= 3 && Number.isFinite(point[0]) && Number.isFinite(point[1])).map((point: number[]) => [Number(bounds.west) + point[0] / width * widthDegrees, Number(bounds.north) - point[1] / depth * depthDegrees] as [number, number])
      if (width > 0 && depth > 0 && waypoints.length > 1) routeCollection.push({ key: `backend:${route.uav_id || index}`, kind: 'local', name: `后端规划路线 · ${route.uav_id || `UAV ${index + 1}`}（教学仿真）`, waypoints })
    })
  }
  routeCollection.push(...routePresets.map(route => ({ key: `saved:${route.id}`, kind: 'geographic' as const, name: `已保存路线 · ${route.name}`, waypoints: route.waypoints })))
  flightRoutes = routeCollection
  const preservedRouteIndex = selectedRouteKey ? flightRoutes.findIndex(route => route.key === selectedRouteKey) : selectedRoute
  selectedRoute = preservedRouteIndex >= 0 && preservedRouteIndex < flightRoutes.length ? preservedRouteIndex : 0
  const demValues = ingest?.dem_values || ingest?.elevation || ingest?.dem?.values || ingest?.dem_grid?.values || ingest?.terrain?.dem?.values
  const hasDem = Array.isArray(demValues) && demValues.length > 1 && bounds && (demoMode || ingest?.terrain_mode !== 'simulated')
  const firePoints = Array.isArray(ingest?.fire_points) ? ingest.fire_points.length : Array.isArray(ingest?.firms_hotspots) ? ingest.firms_hotspots.length : 0
  const telemetry = ingest?.telemetry || ingest?.latest_telemetry || []
  const telemetryItem = Array.isArray(telemetry) ? telemetry[0] : null
  const coverage = patrol?.metrics?.coverage_rate
  const gustGuard = windGustStop()
  const geometricCoverage = patrol?.metrics?.geometric_coverage_rate
  const uncoveredHighRiskCells = patrol?.metrics?.uncovered_high_risk_cells || []
  const uncoveredHighRiskCount = Array.isArray(uncoveredHighRiskCells) ? uncoveredHighRiskCells.length : 0
  const sourceLine = `来源：${escape(ingest?.snapshot_id || '暂无')} · 采集时间：${escape(timestamp || '暂无')} · ${escape(dataMode)} · ${escape(ingest?.data_freshness || '暂无时效信息')}`
  const assessmentSpread = fireAssessment?.spread?.spread
  const assessmentRouting = fireAssessment?.routing
  const relay = patrol?.relay
  const comparisonMetrics = (metrics: PatrolABMetrics) => `风险覆盖 ${(metrics.coverage_rate * 100).toFixed(1)}% · 几何覆盖 ${(metrics.geometric_coverage_rate * 100).toFixed(1)}% · 总能耗 ${metrics.total_energy_wh.toFixed(2)} Wh · LOS 通过 ${(metrics.los_pass_rate * 100).toFixed(1)}%`
  const comparisonMarkup = patrolComparison ? `<div id="patrol-comparison" class="panel-note" role="status"><b>A/B 对比结果 · 教学仿真</b><p>快照：${escape(patrolComparison.result.snapshot_id)} · AGL ${patrolComparison.input.agl_m} m · 算法 ${escape(patrolComparison.result.algorithm_version)}</p><p>A · 均匀覆盖（1 架）：${comparisonMetrics(patrolComparison.result.baseline)}</p><p>B · 风险加权（${patrolComparison.input.uav_count} 架）：${comparisonMetrics(patrolComparison.result.proposed)}</p><small>两组的规划策略不同，机队规模也可能不同；结果不能归因于单一因素。</small></div>` : ''
  const streamMarkup = patrol?.mission_id ? `<div class="panel-note"><b>后端任务证据流</b><span> · ${escape(streamState.status)} · 最近序号 ${streamState.lastSequence}</span>${streamEvents.length ? streamEvents.map(event => `<p>${escape(event.type || 'event')} · #${escape(event.sequence ?? '未知序号')} · ${escape(event.message || JSON.stringify(event))}</p>`).join('') : '<p>尚无后端事件；本地飞行操控与此证据流相互独立。</p>'}</div>` : ''
  const assessmentWarnings = [...new Set([...(fireAssessment?.warnings || []), ...(assessmentRouting?.warnings || [])])]
  const assessmentMarkup = fireAssessment ? `<div class="assessment-result" role="status"><div class="panel-head"><h3>评估结果 · 教学/仿真</h3><span class="badge amber">${escape(fireAssessment.state)}</span></div><p><b>双指标分诊：</b>${escape(fireAssessment.triage.verdict)} · ΔT ${fireAssessment.triage.inputs?.delta_t_c == null ? '暂无' : `${escape(fireAssessment.triage.inputs.delta_t_c)} °C`} / 烟雾置信度 ${fireAssessment.triage.inputs?.smoke_conf == null ? '暂无' : escape(fireAssessment.triage.inputs.smoke_conf)}${fireAssessment.triage.reason ? ` · ${escape(fireAssessment.triage.reason)}` : ''}</p><div class="spread-grid">${(['15', '30', '60'] as const).map(minute => { const value = assessmentSpread?.[minute]; const area = value?.properties?.area_m2 ?? value?.area_m2; const hectares = value?.properties?.area_ha; return `<div><span>${minute} 分钟模拟蔓延</span><b>${area == null ? '暂无面积值' : `${Number(area).toFixed(0)} m²${hectares == null ? '' : ` · ${Number(hectares).toFixed(2)} ha`}`}</b></div>` }).join('')}</div><p><b>道路响应：</b>${escape(assessmentRouting?.status || '暂无')}${assessmentRouting?.distance_m == null ? '' : ` · 路线 ${Number(assessmentRouting.distance_m).toFixed(0)} m`}${assessmentRouting?.eta_min == null ? '' : ` · ETA ${Number(assessmentRouting.eta_min).toFixed(1)} 分钟`}${assessmentRouting?.excluded_road_count == null ? '' : ` · 排除道路 ${assessmentRouting.excluded_road_count} 条`}</p><p><b>水源：</b>${assessmentRouting?.water_point ? `${escape(assessmentRouting.water_point.properties?.name || assessmentRouting.water_point.properties?.waterway || assessmentRouting.water_point.properties?.kind || '评估水源点')}` : '未提供 / 不可用'}</p>${assessmentWarnings.length ? `<p class="panel-note warning-text">风险提示：${assessmentWarnings.map(escape).join(' · ')}</p>` : ''}<small>事件编号：${escape(fireAssessment.incident_id)} · ${escape(fireAssessment.spread.warning || '路线与蔓延均为教学模拟，不代表真实火情预测或处置建议。')} 地图显示评估点、30 分钟范围和响应路线。</small></div>` : '<p class="empty-note">提交参数后生成模拟评估。需要已载入样区快照。</p>'
  const auditMarkup = dispatchAudit ? `<div class="audit-events"><div class="panel-head"><h3>审计链</h3><span class="badge ${dispatchAudit.valid ? '' : 'amber'}">${dispatchAudit.valid ? 'SHA256 校验有效' : '校验未通过'}</span></div>${dispatchAudit.events.map(event => `<article><b>${escape(event.action)}</b><span>操作者：${escape(event.actor || '未记录')}</span><span>时间：${escape(event.signed_at)}</span><code>${escape(event.sha256_digest)}</code><span class="${event.valid ? 'valid' : 'invalid'}">${event.valid ? '哈希有效' : '哈希无效'}</span></article>`).join('') || '<p class="empty-note">暂无审计事件</p>'}<button id="audit-export" type="button" class="secondary">导出 HTML 审计</button></div>` : '<p class="empty-note">尚未查询审计记录。</p>'
  const explanationMarkup = agentExplanation == null ? '' : `<div class="panel-note" aria-label="只读 Agent 解释"><b>Agent 解释（只读）</b>${'error' in agentExplanation ? `<p role="status">${escape(agentExplanation.error)}</p>` : `<p>${escape(agentExplanation.explanation.text)}</p><small class="source-line">来源证据：事件 ${escape(agentExplanation.evidence.incident_id)} · 样区 ${escape(agentExplanation.evidence.sector_id)} · 快照 ${escape(agentExplanation.evidence.snapshot_id)} · 分诊 ${escape(agentExplanation.evidence.verdict)}</small>`}</div>`
  if (settingsView) {
    app.innerHTML = `<main class="console settings-page"><header class="topbar"><a class="brand" href="#"><span class="brand-icon">林</span><span><b>林域·巡护指挥中心</b><small>系统设置管理</small></span></a><div class="heading"><span>系统配置</span><strong>设备与资源设置</strong></div><div class="top-status"><button id="back-dashboard" class="secondary">返回大屏</button></div></header>${settingsError ? `<div class="notice error">${escape(settingsError)}</div>` : ''}${settingsNotice ? `<div class="notice">${escape(settingsNotice)}</div>` : ''}<section class="settings-grid"><article class="panel"><div class="panel-head"><h2>无人机参数配置</h2><span class="badge muted-badge">${escape(settings.drone.connection_status || 'not_connected')} · 未验证</span></div><p class="panel-note">保存配置不等于已连接；系统不会据此启用真实飞控。</p><label>协议<select id="drone-protocol"><option value="">请选择</option>${['MAVLink','串口','TCP','UDP'].map(item => `<option ${droneForm.protocol === item ? 'selected' : ''}>${item}</option>`).join('')}</select></label><label>地址<input id="drone-address" value="${escape(droneForm.address)}" placeholder="例如 192.168.1.10"></label><div class="settings-fields"><label>端口<input id="drone-port" type="number" min="1" max="65535" value="${escape(droneForm.port)}"></label><label>Baud rate<input id="drone-baud" type="number" min="300" max="921600" value="${escape(droneForm.baud_rate)}"></label></div><button id="save-drone" ${settingsBusy ? 'disabled' : ''}>保存无人机配置</button></article><article class="panel"><div class="panel-head"><h2>摄像头地址配置</h2><span class="badge muted-badge">状态保持 offline</span></div><label>名称<input id="camera-name" value="${escape(cameraForm.name)}" placeholder="摄像头名称"></label><label>视频地址<input id="camera-url" value="${escape(cameraForm.url)}" placeholder="rtsp:// 或 http://"></label><button id="save-camera" ${settingsBusy ? 'disabled' : ''}>保存摄像头</button><div class="settings-list">${settings.cameras.map(camera => `<div><span>${escape(camera.name)} · ${escape(camera.url)} <small>offline / 未验证</small></span><button class="secondary" data-remove-camera="${escape(camera.id)}">移除</button></div>`).join('') || '<p class="empty-note">尚无摄像头配置</p>'}</div></article><article class="panel"><div class="panel-head"><h2>GeoTIFF 地形导入</h2><span class="badge">${imageryFiles.length ? '已解码可预览' : '支持 GeoTIFF'}</span></div><label class="upload-zone" for="geotiff-upload"><b>选择 .tif / .tiff 文件</b><small>导入后校验栅格、坐标参考并生成地图预览</small><input id="geotiff-upload" type="file" accept=".tif,.tiff,image/tiff"></label><div class="settings-list">${imageryFiles.map(item => `<div><span>${escape(item.filename)} <small>${(item.size_bytes / 1024 / 1024).toFixed(2)} MB · ${escape(item.uploaded_at)}</small></span><button class="secondary" data-select-imagery="${escape(item.id)}">${selectedImageryId === item.id ? '已选用于地图' : '用于真实模式地图'}</button></div>`).join('') || '<p class="empty-note">暂无已导入文件</p>'}</div></article><article class="panel"><div class="panel-head"><h2>巡护路线预设</h2><span class="badge">${routePresets.length} 条已保存</span></div><label>路线名称<input id="route-name" value="${escape(routeName)}" placeholder="如北坡巡护"></label><label>航点 JSON（longitude / latitude 数组）<textarea id="route-json" rows="5">${escape(routeJson)}</textarea></label><button id="save-route" ${settingsBusy ? 'disabled' : ''}>新增路线</button><div class="settings-list">${routePresets.map(route => `<div><span>${escape(route.name)} <small>${route.waypoints.length} 个航点</small></span><button class="secondary" data-delete-route="${escape(route.id)}">删除</button></div>`).join('') || '<p class="empty-note">暂无路线预设</p>'}</div></article><article class="panel"><div class="panel-head"><h2>天气地区</h2><span class="badge ${weatherResult?.status === 'available' ? '' : 'amber'}">${weatherResult ? (weatherResult.status === 'available' ? `来源：${escape(weatherResult.source)}` : '实时天气不可用') : '尚未查询'}</span></div><label>地区<select id="weather-location">${weatherLocations.map(item => `<option value="${escape(item.code)}" ${settings.weather_location === item.code ? 'selected' : ''}>${escape(item.name)}</option>`).join('')}</select></label><button id="save-weather" ${settingsBusy ? 'disabled' : ''}>保存地区并查询天气</button><p class="panel-note">${weatherResult?.status === 'unavailable' ? '天气 API 当前不可用；未使用快照数据冒充实时天气。' : weatherResult?.status === 'available' ? `实时天气已取得，来源 ${escape(weatherResult.source)}` : '保存后调用设置天气 API 获取实时数据。'}</p></article><article class="panel"><div class="panel-head"><h2>消防资源数量</h2><span class="badge">保存后同步至大屏</span></div><div class="settings-fields">${(['vehicles','personnel','equipment'] as const).map((key, index) => `<label>${['消防车辆','现场人员','消防装备'][index]}<input type="number" min="0" id="resource-${key}" value="${resourceForm[key]}"></label>`).join('')}</div><button id="save-resources" ${settingsBusy ? 'disabled' : ''}>保存资源数量</button></article></section></main>`
    bindSettings()
    return
  }
  app.innerHTML = `<main class="console">
    <header class="topbar"><a class="brand" href="#"><span class="brand-icon">林</span><span><b>林域·巡护指挥中心</b><small>FOREST INTELLIGENCE COMMAND</small></span></a><div class="heading"><span>生态巡护 / 空地协同态势</span><strong>森林资源巡护指挥大屏</strong></div><div class="top-status"><i class="signal ${health?.status === 'ok' ? 'online' : ''}"></i><span>${health?.status === 'ok' ? '服务已连接' : '服务状态未知'}</span><b>飞控未接入</b><label class="demo-switch"><input id="demo-mode" type="checkbox" ${demoMode ? 'checked' : ''}><span>模拟演示模式</span></label><button id="open-settings" class="secondary">设置</button></div></header>
    <section class="toolbar"><div class="area-title"><span class="eyebrow">区域态势</span><strong>${escape(sectors.find(s => s.id === selectedSector)?.name || selectedSector || '待选择样区')}</strong></div><label>监测样区<select id="sector">${sectorsMarkup()}</select></label><label>数据来源<select id="source"><option value="online_preferred" ${mode === 'online_preferred' ? 'selected' : ''}>联网优先刷新</option><option value="snapshot_only" ${mode === 'snapshot_only' ? 'selected' : ''}>样区快照</option></select></label><button id="refresh" ${loading ? 'disabled' : ''}>${loading ? '正在刷新…' : '↻ 联网刷新'}</button><span class="source-state ${ingest?.teaching_example || ingest?.data_freshness === 'historical' || ingest?.data_freshness === 'stale' ? 'warning' : ''}">${escape(dataMode)} · ${escape(ingest?.data_freshness || '数据待载入')}</span></section>
    ${error ? `<div class="notice error" role="status">${escape(error)}</div>` : ''}
    <nav class="workspace-nav" aria-label="功能工作区">${([['sensing', '感知', '多源数据与区域态势'], ['flight', '飞行', '无人机仿真与航线覆盖'], ['fire', '火情', '本地核验与火情评估'], ['command', '指挥审计', '人工决策与 SHA256 审计']] as [Workspace, string, string][]).map(([key, label, description]) => `<button type="button" class="workspace-tab ${workspace === key ? 'active' : ''}" data-workspace="${key}" aria-current="${workspace === key ? 'page' : 'false'}"><b>${label}</b><small>${description}</small></button>`).join('')}</nav>
    <section class="dashboard workspace-${workspace}">
      <article class="panel uav-panel"><div class="panel-head"><div><small>01 / AIRCRAFT</small><h2>无人机状态</h2></div><span class="badge ${simulatedUav ? 'amber' : 'muted-badge'}">${demoMode ? (simulatedUav ? '模拟飞行' : '演示待命') : '设备未连接/未验证'}</span></div><div class="uav-emblem">${escape(demoMode && simulatedUav ? simulatedUav.id : 'UAV')} <span>${demoMode && simulatedUav ? 'SIM' : '—'}</span></div><div class="stat-list"><div><span>飞行状态</span><b>${escape(demoMode ? (flightActive ? (controlMode === '自动' ? '自动巡航（仿真）' : '手动巡航（仿真）') : (simulatedUav?.status || '待命（仿真）')) : '真实模式已选；设备未连接/未验证；未启用真实控制')}</b></div><div><span>当前航线</span><b id="telemetry-route">${escape(flightRoutes[selectedRoute]?.name || '路线 1 · 林缘环线')}</b></div><div><span>相对高度</span><b id="telemetry-agl">${!demoMode ? '未验证' : hasDem ? `${escape(flightTelemetry.agl)} m` : telemetryItem?.agl_m == null ? '暂无' : `${escape(telemetryItem.agl_m)} m`}</b></div><div><span>地速</span><b id="telemetry-speed">${demoMode && hasDem ? `${escape(flightTelemetry.speed)} m/s` : '暂无'}</b></div><div><span>模拟位置</span><b id="telemetry-position">${demoMode && hasDem ? `${(flightTelemetry.xRatio * 100).toFixed(1)}%, ${(flightTelemetry.zRatio * 100).toFixed(1)}%` : '暂无'}</b></div><div><span>电池电量</span><b>${demoMode && simulatedUav ? `${escape(simulatedUav.battery_pct)}% · ${escape(simulatedUav.battery_wh)} Wh` : '暂无'}</b></div><div><span>预计续航 / 链路</span><b>${demoMode && simulatedUav ? `${escape(simulatedUav.estimated_endurance_min)} min · ${escape(simulatedUav.link_quality_pct)}%` : '暂无'}</b></div></div><p class="panel-note">${escape(demoMode ? (simulatedUav ? '仿真遥测：本地位置、高度和速度会随操控实时更新；未发送真实飞行指令。' : '地形仿真仅限演示模式。') : '真实模式已选；设备未连接/未验证；未启用真实控制。')}</p></article>
      <article class="panel camera-panel"><div class="panel-head"><div><small>02 / LIVE VIEW</small><h2>实时摄像头</h2></div><span class="badge">视频流未接入</span></div><div class="camera-view"><span class="camera-cross">＋</span><b>暂无视频信号</b><small>等待接入摄像头 / 视频流</small><div class="camera-corner top-left"></div><div class="camera-corner top-right"></div><div class="camera-corner bottom-left"></div><div class="camera-corner bottom-right"></div></div><div class="camera-footer"><span>通道：未接入</span><span>画面：无</span></div></article>
      <article class="panel anomaly-panel"><div class="panel-head"><div><small>03 / REVIEW</small><h2>异常画面核验</h2></div><span class="badge">人工核验</span></div><label class="upload-zone" for="image-upload"><span class="upload-icon">＋</span><b>选择本地图片进行预览</b><small>文件仅在当前浏览器预览，不上传服务器</small><input id="image-upload" type="file" accept="image/*"></label>${imgUrl ? `<div class="preview"><img src="${imgUrl}" alt="本地待核验图片"><span>${escape(imageName)}</span></div><div class="review-actions"><button data-review="confirmed">确认异常</button><button class="secondary" data-review="excluded">排除异常</button></div>${review ? `<p class="review-result">本地标记：${escape(review)}（未保存至服务器）</p>` : ''}` : '<p class="empty-note">暂无待核验画面</p>'}</article>
      <article class="panel map-panel"><div class="panel-head map-head"><div><small>04 / GEOSPATIAL SITUATION</small><h2>林区三维巡护态势</h2></div><div class="map-tags"><span class="badge amber">${hasImagery ? '真实模式 · 遥感影像' : escape(dataMode)}</span><span class="badge">${hasImagery ? escape(selectedImagery?.filename) : simulatedTerrain ? `${escape(simulatedTerrain.label)} · 4 km × 4 km` : '视野约 4 km × 4 km · 以实际数据范围为准'}</span></div></div><div class="map-frame" id="terrain" aria-label="${hasImagery ? '已导入遥感影像地图' : simulatedTerrain ? '模拟林区地形态势图，不代表已核验的真实地形' : '基于样区高程数据的三维地形态势图'}">${hasImagery ? `<img class="imagery-layer" src="${escape(selectedImageryUrl)}" alt="遥感影像：${escape(selectedImagery?.filename)}">` : ''}<canvas id="overlay"></canvas>${!hasDem && !hasImagery ? `<div class="map-empty"><strong>${ingest?.terrain_mode === 'simulated' ? '模拟地形数据未生成' : ingest ? '暂无可用 DEM 地形' : '等待样区数据'}</strong><span>${ingest?.terrain_mode === 'simulated' ? '请刷新样区以重新载入模拟网格。' : ingest ? '当前来源未提供有效高程网格，地图保持空态。' : '选择样区并联网刷新以读取可用快照。'}</span></div>` : hasImagery ? `<div class="imagery-caption">遥感影像 · ${escape(selectedImagery?.filename)} · ${selectedImagery?.bounds.west.toFixed(4)}, ${selectedImagery?.bounds.south.toFixed(4)} 至 ${selectedImagery?.bounds.east.toFixed(4)}, ${selectedImagery?.bounds.north.toFixed(4)}</div>` : ''}${simulatedTerrain ? `<div class="simulation-overlay"><b>${escape(simulatedTerrain.label)}</b><span>网格 ${escape(simulatedTerrain.grid_spacing_m)} m · 海拔 ${escape(simulatedTerrain.elevation_min_m)}–${escape(simulatedTerrain.elevation_max_m)} m · 起伏 ${escape(simulatedTerrain.relief_m)} m</span><small>模拟数据 / 非真实测绘成果</small></div>` : ''}<div class="map-hud"><span>样区：${escape(sectors.find(s => s.id === selectedSector)?.name || selectedSector)}</span><span>高度网格：${escape(simulatedTerrain?.grid_spacing_m ?? ingest?.dem?.resolution_m ?? ingest?.dem?.grid_spacing_m ?? ingest?.terrain?.grid_spacing_m ?? '未知')} m ${simulatedTerrain ? '(模拟)' : ''}</span>${demoMode ? '<span>点地图添加演练火点</span>' : ''}<span id="flight-map-status">${demoMode ? (flightActive ? `${controlMode}巡航 · 仿真` : '待命 · 仿真') : '真实模式已选；设备未连接/未验证；未启用真实控制'}</span>${demoMode ? `<span id="flight-map-telemetry">${escape(flightRoutes[selectedRoute]?.name || '路线 1 · 林缘环线')} · AGL ${agl} m · ${telemetryState.speed.toFixed(1)} m/s</span>` : ''}<span>左键拖动旋转 · 滚轮缩放 · Shift+拖动平移</span></div><div class="map-legend"><span><i class="legend-fire"></i>样区火点</span><span><i class="legend-route"></i>已规划航线</span><span><i class="legend-water"></i>水系</span>${workspace === 'flight' ? `<span><i class="legend-risk" style="background:${riskLayerEnabled ? 'linear-gradient(90deg,#4baa69,#d99038,#ff4f3e)' : '#52645a'}"></i>风险强度 ${riskLayerEnabled ? '已显示' : '已隐藏'}</span>` : ''}<span><i class="legend-sim"></i>演练火点</span></div>${simulationFire ? '<div class="sim-banner">演练火点 · 本地模拟，不代表真实火情 <button id="clear-fire" class="mini-clear">清除</button></div>' : ''}</div><p class="source-line">${sourceLine}${simulatedTerrain ? ' · 地形为本系统模拟生成，非真实 DEM' : ''}</p><div class="map-controls"><button id="plan-route" ${!ingest || loading ? 'disabled' : ''}>规划巡护路线</button>${workspace === 'flight' ? `<label class="flight-planner-select">巡检任务<select id="mission-mode"><option value="wildfire" ${missionMode === 'wildfire' ? 'selected' : ''}>火情巡检</option><option value="forest_health" ${missionMode === 'forest_health' ? 'selected' : ''}>森林健康</option></select></label><label class="flight-planner-select">规划算法<select id="planner"><option value="uniform_single" ${plannerSelection === 'uniform_single' ? 'selected' : ''}>均匀覆盖</option><option value="risk_weighted_multi" ${plannerSelection === 'risk_weighted_multi' ? 'selected' : ''}>风险加权</option></select></label><label class="flight-planner-select">无人机数量<select id="planner-uav-count">${[1, 2, 3, 4].map(count => `<option value="${count}" ${plannerUavCount === count ? 'selected' : ''}>${count} 架</option>`).join('')}</select></label><button id="risk-layer-toggle" class="secondary" aria-pressed="${riskLayerEnabled}">风险图层：${riskLayerEnabled ? '开启' : '关闭'}</button><button id="compare-patrol" type="button" class="secondary" ${!ingest?.snapshot_id || loading ? 'disabled' : ''}>同快照 A/B 对比</button>` : ''}<span>${workspace === 'flight' ? patrol ? `风险覆盖 ${coverage == null ? '暂无' : `${(Number(coverage) * 100).toFixed(1)}%`} · 几何覆盖 ${geometricCoverage == null ? '暂无' : `${(Number(geometricCoverage) * 100).toFixed(1)}%`} · 未覆盖高风险热点 ${uncoveredHighRiskCount} 个` : '暂无路线规划结果' : patrol ? `后端规划返回 · 覆盖率 ${coverage == null ? '暂无' : `${(Number(coverage) * 100).toFixed(1)}%`}` : '暂无路线规划结果'}</span><span>${firePoints ? `样区记录火点 ${firePoints} 处（来源数据）` : '样区未提供火点记录'}</span></div>${workspace === 'flight' ? comparisonMarkup : ''}</article>
      <article class="panel coverage-panel"><div class="panel-head"><div><small>05 / COVERAGE</small><h2>林区巡航覆盖</h2></div><span class="badge amber" id="coverage-mode">${demoMode ? '仿真实时' : '真实模式 · 未启用'}</span></div>${demoMode ? `<div class="coverage-visual"><div class="coverage-icon">⌖</div><b id="coverage-rate">${(flightTelemetry.coverageRate * 100).toFixed(1)}%</b><span>仿真已覆盖</span></div><div class="coverage-progress"><div id="coverage-progress-bar" style="width:${(flightTelemetry.coverageRate * 100).toFixed(1)}%"></div></div><div class="stat-list"><div><span>已覆盖面积</span><b id="coverage-area">${flightTelemetry.coveredAreaKm2.toFixed(2)} km²</b></div><div><span>累计飞行里程</span><b id="coverage-distance">${flightTelemetry.distanceKm.toFixed(2)} km</b></div><div><span>后端规划覆盖率</span><b>${coverage == null ? '暂无' : `${(Number(coverage) * 100).toFixed(1)}%`}</b></div><div><span>LOS 通过 / 遮挡</span><b>${patrol?.metrics?.los_pass_rate == null ? '暂无' : `${(Number(patrol.metrics.los_pass_rate) * 100).toFixed(1)}% / ${patrol.metrics?.los_occluded_links ?? 0}`}</b></div><div><span>能耗 / 返航储备</span><b>${patrol?.metrics?.total_energy_wh == null ? '规划后显示' : `${Number(patrol.metrics.total_energy_wh).toFixed(1)} / ${Number(patrol.metrics?.min_remaining_wh ?? 0).toFixed(1)} Wh`}</b></div><div><span>中继建议</span><b>${escape(patrol?.relay?.status || '等待规划')}</b></div></div><p class="panel-note">规划与链路/能耗结果均为仿真。中继仅建议，不发设备命令。</p>` : '<p class="panel-note">真实模式已选；设备未连接/未验证；未启用真实控制。</p>'}</article>
      <article class="panel control-panel ${demoMode ? '' : 'real-mode'}">${demoMode ? `<div class="panel-head"><div><small>06 / FLIGHT CONTROLS</small><h2>飞行任务控制</h2></div><span class="badge amber">演示界面</span></div><div class="mode-toggle"><button data-mode="自动" class="${controlMode === '自动' ? 'selected' : ''}">自动</button><button data-mode="手动" class="${controlMode === '手动' ? 'selected' : ''}">手动</button></div><label class="range-label">目标 AGL <b>${agl} m</b><input id="agl" type="range" min="40" max="180" value="${agl}"></label><label class="range-label">巡航速度 <b id="speed-label">${flightSpeed} m/s</b><input id="flight-speed" type="range" min="5" max="80" step="1" value="${flightSpeed}"></label><label class="flight-route-label">预设航线<select id="flight-route">${flightRoutes.map((route, index) => `<option value="${index}" ${selectedRoute === index ? 'selected' : ''}>${escape(route.name)}</option>`).join('')}</select></label>${controlMode === '手动' ? '<p class="panel-note wasd-hint">键盘控制：W 前进 · S 后退 · A 左移 · D 右移</p>' : ''}<label class="relay-toggle"><input id="relay-enabled" type="checkbox" ${relayEnabled ? 'checked' : ''}> 中继启用（仿真评估）</label><div class="control-buttons"><button id="flight-toggle" ${hasDem && (flightActive || !gustGuard) ? '' : 'disabled'}>${flightActive ? '停止巡航' : gustGuard ? '阵风超限或不可用 · 停飞' : controlMode === '自动' ? '开始自动巡航' : '开始手动巡航'}</button><button id="plan-route-secondary" ${!ingest || loading ? 'disabled' : ''}>开始规划</button><button id="return-home" class="secondary">返航（演示）</button></div><p class="panel-note">规划→链路评估→中继建议；仅仿真建议，不发送设备命令。</p>${patrol ? `<div class="flight-assessment"><div><span>LOS 通过率</span><b>${patrol.metrics?.los_pass_rate == null ? '暂无' : `${(Number(patrol.metrics.los_pass_rate) * 100).toFixed(1)}%`}</b></div><div><span>遮挡链路</span><b>${patrol.metrics?.los_occluded_links ?? '暂无'}</b></div><div><span>能耗 / 最低返航储备</span><b>${patrol.metrics?.total_energy_wh == null ? '暂无' : `${Number(patrol.metrics.total_energy_wh).toFixed(1)} Wh`} / ${patrol.metrics?.min_remaining_wh == null ? '暂无' : `${Number(patrol.metrics.min_remaining_wh).toFixed(1)} Wh`}</b></div><div><span>中继状态</span><b>${escape(relay?.status || (relayEnabled ? '暂无结果' : '未启用'))}${relay?.position_xyz ? ` · 候选位置 ${relay.position_xyz.map((value: number) => Number(value).toFixed(1)).join(', ')}` : ''}</b></div><small>${relay?.warning ? escape(relay.warning) : relay?.relay_available ? '检测到候选中继位置；此为仿真建议，不发设备命令。' : '规划后评估链路并提供中继建议；不发设备命令。'}</small></div>${streamMarkup}` : ''}` : '<div class="panel-head"><h2>真实模式已选</h2><span class="badge muted-badge">未启用真实控制</span></div><p class="panel-note">设备未连接/未验证；演示控制已停用，真实硬件不会收到命令。</p>'}</article>
      <article class="panel resource-panel"><div class="panel-head"><div><small>07 / RESPONSE RESOURCES</small><h2>消防资源调度</h2></div><span class="badge muted-badge">配置数量 · 非实时库存</span></div><div class="resource-grid"><div><i>车</i><b>消防车辆</b><strong>${settings.resources.vehicles}</strong></div><div><i>人</i><b>现场人员</b><strong>${settings.resources.personnel}</strong></div><div><i>具</i><b>消防装备</b><strong>${settings.resources.equipment}</strong></div></div><div class="resource-empty">设置保存的资源数量，不代表实时位置或可用状态。</div></article>
      <article class="panel weather-panel"><div class="panel-head"><div><small>08 / WEATHER</small><h2>林区气象 · ${escape(weatherLocations.find(item => item.code === settings.weather_location)?.name || settings.weather_location)}</h2></div><span class="badge ${weatherResult ? (weatherResult.status === 'available' ? '' : 'amber') : weather?.source_mode === 'online' ? '' : 'amber'}">${weatherResult ? (weatherResult.status === 'available' ? `实时 · ${escape(weatherResult.source)}` : '实时天气不可用') : weather ? '样区快照 / 历史' : '暂无气象数据'}</span></div><div class="weather-grid"><div><span>气温</span><b>${weather?.temperature_c == null ? '暂无' : `${escape(weather.temperature_c)}°C`}</b></div><div><span>湿度</span><b>${weather?.relative_humidity_pct == null ? '暂无' : `${escape(weather.relative_humidity_pct)}%`}</b></div><div><span>风速</span><b>${weather?.wind_speed_mps == null ? '暂无' : `${escape(weather.wind_speed_mps)} m/s`}</b></div><div><span>阵风</span><b>${weather?.gust_mps == null ? '暂无' : `${escape(weather.gust_mps)} m/s`}</b></div></div>${gustGuard ? '<div class="notice error gust-stop" role="alert">安全护栏：快照阵风超过 12 m/s，或阵风数据不可用，禁止启动飞行任务。本工作区只做规划仿真，不发真实飞控命令。</div>' : weather?.gust_mps != null ? '<p class="panel-note">当前样区快照阵风未超过 12 m/s；任务规划仍由后端校验。</p>' : '<p class="panel-note warning-text">阵风数据暂无，无法判定 12 m/s 停飞护栏。</p>'}<p class="source-line">来源：${escape(weatherResult?.source || weather?.source || weather?.source_mode || (weatherResult ? 'API 不可用' : '暂无'))} · 更新时间：${escape(weather?.observed_at || weather?.updated_at || timestamp || '暂无')}</p></article>
      <article class="panel drill-panel"><div class="panel-head"><div><small>09 / EXERCISE MODE</small><h2>演练火源设置</h2></div><span class="badge amber">演练</span></div><p class="drill-copy">在地图点击位置添加或移动演练火点。仅本地显示，不会创建真实事件或触发调度。</p><div class="drill-state"><i></i><span>${simulationFire ? `演练点 ${simulationFire[0].toFixed(5)}, ${simulationFire[1].toFixed(5)}` : '未设置演练火源'}</span></div><button id="clear-fire-secondary" class="secondary" ${simulationFire ? '' : 'disabled'}>清除演练火源</button></article>
      <article class="panel fire-assessment-panel"><div class="panel-head"><div><small>10 / FIRE ASSESSMENT</small><h2>火情参数化评估</h2></div><span class="badge amber">教学模拟</span></div><p class="panel-note">基于当前样区快照；火点位置可在地图上点选。ΔT 为目标地表温度减背景温度，分诊同时参考烟羽指标；FWI 与蔓延仅为教学近似，不代表真实预测。</p>${fireError ? `<div class="notice error" role="status">${escape(fireError)}</div>` : ''}<div class="assessment-context"><span>样区：${escape(sectors.find(item => item.id === selectedSector)?.name || selectedSector)}</span><span>快照：${escape(ingest?.snapshot_id || '尚未载入')}</span><span>评估位置：${bounds ? `${(assessmentLocation?.[0] ?? (Number(bounds.west) + Number(bounds.east)) / 2).toFixed(5)}, ${(assessmentLocation?.[1] ?? (Number(bounds.south) + Number(bounds.north)) / 2).toFixed(5)}` : '暂无边界'}</span><span>简化 FWI ${ingest?.fwi_level ?? '暂无'} / FIRMS 热点 ${firePoints} 处</span></div><p class="panel-note">点击地图选择火点；红色范围为 30 分钟教学近似。温升 ΔT 由目标地表温度减同区域背景温度估算，需与烟羽置信度联合判读。</p><div class="assessment-fields"><label>目标地表温度 (°C)<input id="fire-surface-temp" type="number" step="0.1" value="${surfaceTemperature}"></label><label>背景温度 (°C)<input id="fire-background-temp" type="number" step="0.1" value="${backgroundTemperature}"></label><label>烟雾置信度 (0–1)<input id="fire-smoke-conf" type="number" min="0" max="1" step="0.01" value="0.82"></label><small>风速、风向及坡度由后端根据样区快照计算。</small><small>本次输入温升 ΔT：<b id="fire-delta-preview">${(surfaceTemperature - backgroundTemperature).toFixed(1)} °C</b></small></div><button id="assess-fire" ${!ingest || fireBusy ? 'disabled' : ''}>${fireBusy ? '正在评估…' : '生成火情评估'}</button>${assessmentMarkup}${explanationMarkup}</article>
      <article class="panel command-panel"><div class="panel-head"><div><small>11 / HUMAN COMMAND & AUDIT</small><h2>人工审批与 SHA256 审计</h2></div><span class="badge muted-badge">演示流程 · 未认证身份</span></div><p class="panel-note">仅登记教学模拟审批决策，不会实际出动或调度资源。指挥员姓名为手动填写，不代表已认证身份；系统当前未认证真实身份。</p>${commandError ? `<div class="notice error" role="status">${escape(commandError)}</div>` : ''}${dispatchResult ? `<div class="dispatch-result" role="status"><b>处置状态：${escape(dispatchResult.state)} · 仅登记决策，非实际出动</b><span>事件：${escape(dispatchResult.incident_id)}</span><span>审计摘要 SHA256：</span><code>${escape(dispatchResult.sha256_digest)}</code>${dispatchResult.identity_note ? `<small>${escape(dispatchResult.identity_note)}</small>` : ''}</div>` : ''}${fireAssessment ? `<div class="incident-command"><b>待处置事件：${escape(fireAssessment.incident_id)}</b>${fireAssessment.routing.distance_m == null ? '' : ` · 路线 ${Number(fireAssessment.routing.distance_m).toFixed(0)} m`}${fireAssessment.routing.eta_min == null ? '' : ` · ETA ${Number(fireAssessment.routing.eta_min).toFixed(1)} 分钟`}${fireAssessment.routing.status === 'SAFE_ROUTE_FOUND' ? `<div class="dispatch-route-summary"><b>可选安全路线</b><span>${fireAssessment.routing.distance_m == null ? '距离暂无' : `${Number(fireAssessment.routing.distance_m).toFixed(0)} m`} · ETA ${fireAssessment.routing.eta_min == null ? '暂无' : `${Number(fireAssessment.routing.eta_min).toFixed(1)} 分钟`}</span><span>水源：${escape(fireAssessment.routing.water_point?.properties?.name || fireAssessment.routing.water_point?.properties?.waterway || (fireAssessment.routing.water_point ? '已返回水源点' : '未提供'))}</span></div><div class="dispatch-resources"><b>拟投入方案（不超过配置上限）</b>${(['vehicles','personnel','equipment'] as const).map((key, index) => `<label>${['车辆','人员','装备'][index]}（配置 ${settings.resources[key]}）<input type="number" min="0" max="${settings.resources[key]}" step="1" data-dispatch-resource="${key}" value="${dispatchResources[key]}" ${dispatchResult || commandBusy ? 'disabled' : ''}></label>`).join('')}<small>仅记录拟投入数量，不代表实时可用库存或实际出动。</small></div>` : ''}<label>指挥员姓名<input id="commander-name" value="${escape(commanderName)}" placeholder="请输入姓名（未认证）"></label><label>处置理由<input id="commander-reason" value="${escape(commanderReason)}" placeholder="审批或拒绝理由"></label><div class="command-actions"><button id="dispatch-approve" ${commandBusy || dispatchResult || fireAssessment.routing.status !== 'SAFE_ROUTE_FOUND' || !fireAssessment.routing.route_id || !fireAssessment.routing.confirmation_token || dispatchResources.vehicles < 1 || dispatchResources.personnel < 1 || dispatchResources.equipment < 1 ? 'disabled' : ''}>${commandBusy ? '提交中…' : '人工批准（教学）'}</button><button id="dispatch-reject" class="secondary" ${commandBusy || dispatchResult ? 'disabled' : ''}>拒绝 / 不调度</button></div>${fireAssessment.routing.status !== 'SAFE_ROUTE_FOUND' ? '<p class="panel-note warning-text">未找到安全路线：批准已禁用；拒绝只记录决策，不触发调度。</p>' : ''}</div>` : '<p class="empty-note">先在火情工作区完成评估，才可对事件进行人工审批或拒绝。</p>'}<form id="audit-lookup-form" class="audit-lookup"><label>按事件 ID 查询审计<input id="audit-lookup-id" value="${escape(auditLookup)}" placeholder="粘贴已恢复或手动取得的事件 ID"></label><button type="submit" class="secondary">查询并校验</button></form>${auditMarkup}</article>
    </section>
    <footer><span>数据边界：快照可能为教学/历史数据；真实视频、飞控遥测与资源库未接入。</span><span>服务版本：${escape(health?.version || '未知')} · 地形/气象均标注实际来源</span></footer>
  </main>`
  const map = document.querySelector<HTMLDivElement>('#terrain')
  const mapRenderId = terrainRenderId
  if (map && hasDem && demoMode) {
    requestAnimationFrame(async () => {
      if (mapRenderId !== terrainRenderId || !map.isConnected) return
      try {
        const { mountDemTerrain } = await import('./demTerrain')
        if (mapRenderId !== terrainRenderId || !map.isConnected) return
        flightController = mountDemTerrain(map, { dem_values: demValues, dem_bounds: bounds, teaching_example: Boolean(ingest?.teaching_example) }, flightRoutes)
      } catch {
        flightController = null
      }
      if (!flightController) {
        flightController = canvasTerrainController(map, { dem_values: demValues, dem_bounds: bounds }, flightRoutes)
        const notice = document.createElement('div')
        notice.className = 'map-fallback-note'
        notice.textContent = '3D 地形不可用（WebGL 初始化失败），已回退到 2D 态势图。'
        map.append(notice)
      }
      if (mapRenderId !== terrainRenderId || !map.isConnected) {
        flightController?.dispose()
        flightController = null
        return
      }
      flightController?.setState(flightControlState())
      telemetryState = flightController?.getTelemetry() || telemetryState
      if (flightController && !telemetryTimer) telemetryTimer = window.setInterval(updateTelemetry, 150)
    })
  }
    const canvas = document.querySelector<HTMLCanvasElement>('#overlay')
  if (canvas) {
    canvas.style.position = 'absolute'
    canvas.style.inset = '0'
    canvas.style.pointerEvents = 'none'
  const routeOverlay = (patrol?.routes || []).map((route: any) => {
    if (!Array.isArray(route?.waypoints) || !bounds) return route
    const latitude = (Number(bounds.south) + Number(bounds.north)) / 2 * Math.PI / 180
    const width = (Number(bounds.east) - Number(bounds.west)) * 111320 * Math.cos(latitude)
    const depth = (Number(bounds.north) - Number(bounds.south)) * 110540
    if (!(width > 0 && depth > 0)) return route
    return { ...route, waypoints: route.waypoints.filter((point: unknown) => Array.isArray(point) && point.length >= 3 && Number.isFinite(point[0]) && Number.isFinite(point[1])).map((point: number[]) => [Number(bounds.west) + point[0] / width * (Number(bounds.east) - Number(bounds.west)), Number(bounds.north) - point[1] / depth * (Number(bounds.north) - Number(bounds.south))]) }
  })
  const assessPoint = fireAssessment?.triage.inputs?.location || assessmentLocation
  const fireOverlays = {
    spread: assessmentSpread?.['30']?.geometry ? { geometry: assessmentSpread['30'].geometry } : null,
    routes: assessmentRouting?.route?.geometry ? [{ geometry: assessmentRouting.route.geometry }] : [],
    waterPoint: assessmentRouting?.water_point?.location ? { geometry: { type: 'Point', coordinates: assessmentRouting.water_point.location } } : null,
    selection: assessPoint && bounds ? { x: (assessPoint[0] - Number(bounds.west)) / (Number(bounds.east) - Number(bounds.west)), y: 1 - (assessPoint[1] - Number(bounds.south)) / (Number(bounds.north) - Number(bounds.south)) } : undefined,
  }
  drawTerrain(canvas, hasImagery ? (workspace === 'flight' ? { risk_grid: ingest?.risk_grid } : {}) : ingest || {}, { ...fireOverlays, routes: [...(fireOverlays.routes || []), ...(demoMode && !hasImagery ? routeOverlay : [])], layers: { route: true, signals: !hasImagery || Boolean(fireAssessment), risk: workspace === 'flight' && riskLayerEnabled, roads: !simulatedTerrain && !hasImagery }, geographicBounds: bounds }, true)
    if (assessPoint && bounds) {
      const ctx = canvas.getContext('2d')
      if (ctx) {
        const x = (assessPoint[0] - Number(bounds.west)) / (Number(bounds.east) - Number(bounds.west)) * canvas.clientWidth
        const y = (1 - (assessPoint[1] - Number(bounds.south)) / (Number(bounds.north) - Number(bounds.south))) * canvas.clientHeight
        ctx.beginPath(); ctx.arc(x, y, 7, 0, Math.PI * 2); ctx.fillStyle = '#ff594f'; ctx.fill(); ctx.strokeStyle = '#fff1c9'; ctx.lineWidth = 2; ctx.stroke()
      }
    }
    if (simulationFire && bounds) {
      const ctx = canvas.getContext('2d')
      if (ctx) {
        const x = (simulationFire[0] - bounds.west) / (bounds.east - bounds.west) * canvas.clientWidth
        const y = (1 - (simulationFire[1] - bounds.south) / (bounds.north - bounds.south)) * canvas.clientHeight
        ctx.beginPath(); ctx.arc(x, y, 8, 0, Math.PI * 2); ctx.fillStyle = '#ffb04a'; ctx.fill(); ctx.strokeStyle = '#fff1c9'; ctx.lineWidth = 2; ctx.stroke()
      }
    }
  }
  bind()
}

function updateTelemetry(): void {
  if (!flightController) return
  telemetryState = flightController.getTelemetry()
  const routeValue = document.querySelector<HTMLElement>('#telemetry-route')
  if (routeValue) routeValue.textContent = routeLabel()
  const aglValue = document.querySelector<HTMLElement>('#telemetry-agl')
  const speedValue = document.querySelector<HTMLElement>('#telemetry-speed')
  const positionValue = document.querySelector<HTMLElement>('#telemetry-position')
  if (aglValue) aglValue.textContent = `${telemetryState.agl.toFixed(0)} m`
  if (speedValue) speedValue.textContent = `${telemetryState.speed.toFixed(1)} m/s`
  if (positionValue) positionValue.textContent = `${(telemetryState.xRatio * 100).toFixed(1)}%, ${(telemetryState.zRatio * 100).toFixed(1)}%`
  const mapStatus = document.querySelector<HTMLElement>('#flight-map-status')
  if (mapStatus) mapStatus.textContent = settings.mode === 'demo' ? `${flightActive ? `${controlMode}巡航` : '待命'} · 仿真` : '真实模式已选；设备未连接/未验证；未启用真实控制'
  const mapTelemetry = document.querySelector<HTMLElement>('#flight-map-telemetry')
  if (mapTelemetry) mapTelemetry.textContent = `${flightRoutes[selectedRoute]?.name || '路线 1 · 林缘环线'} · AGL ${telemetryState.agl.toFixed(0)} m · ${telemetryState.speed.toFixed(1)} m/s`
  const coverageRate = document.querySelector<HTMLElement>('#coverage-rate')
  const coverageBar = document.querySelector<HTMLElement>('#coverage-progress-bar')
  const coverageArea = document.querySelector<HTMLElement>('#coverage-area')
  const coverageDistance = document.querySelector<HTMLElement>('#coverage-distance')
  if (coverageRate) coverageRate.textContent = `${(telemetryState.coverageRate * 100).toFixed(1)}%`
  if (coverageBar) coverageBar.style.width = `${(telemetryState.coverageRate * 100).toFixed(1)}%`
  if (coverageArea) coverageArea.textContent = `${telemetryState.coveredAreaKm2.toFixed(2)} km²`
  if (coverageDistance) coverageDistance.textContent = `${telemetryState.distanceKm.toFixed(2)} km`
  const speedControl = document.querySelector<HTMLInputElement>('#flight-speed')
  if (speedControl && document.activeElement !== speedControl && Number(speedControl.value) !== flightSpeed) speedControl.value = String(flightSpeed)
  const speedLabel = document.querySelector<HTMLElement>('#speed-label')
  if (speedLabel) speedLabel.textContent = `${flightSpeed} m/s`
}

function sendFlightState(): void {
  flightController?.setState(flightControlState())
}

function bind(): void {
  document.querySelector<HTMLInputElement>('#demo-mode')?.addEventListener('change', async event => {
    const nextMode = (event.currentTarget as HTMLInputElement).checked ? 'demo' : 'real'
    flightActive = false
    pressedKeys.clear()
    sendFlightState()
    try {
      settings = await patchSettings({ mode: nextMode })
      settingsNotice = nextMode === 'real' ? '真实模式已选；设备未连接/未验证；未启用真实控制。' : '模拟演示模式已启用。'
      render()
    } catch (cause) { error = cause instanceof Error ? cause.message : '模式保存失败'; render() }
  })
  document.querySelector<HTMLButtonElement>('#open-settings')?.addEventListener('click', () => { settingsView = true; settingsError = ''; settingsNotice = ''; render() })
  document.querySelectorAll<HTMLButtonElement>('[data-workspace]').forEach(button => button.addEventListener('click', () => {
    const nextWorkspace = button.dataset.workspace as Workspace
    if (nextWorkspace !== workspace) { workspace = nextWorkspace; render() }
  }))
  document.querySelector<HTMLSelectElement>('#sector')?.addEventListener('change', event => { selectedSector = (event.currentTarget as HTMLSelectElement).value; ingest = null; patrol = null; patrolComparison = null; stopStream?.(); stopStream = null; streamEvents = []; streamState = { status: 'disconnected', lastSequence: 0 }; simulationFire = null; assessmentLocation = null; fireAssessment = null; dispatchResult = null; dispatchAudit = null; render() })
  document.querySelector<HTMLSelectElement>('#source')?.addEventListener('change', event => { mode = (event.currentTarget as HTMLSelectElement).value as typeof mode; render() })
  document.querySelector<HTMLButtonElement>('#refresh')?.addEventListener('click', () => void refresh())
  document.querySelector<HTMLButtonElement>('#plan-route')?.addEventListener('click', () => void plan())
  document.querySelector<HTMLButtonElement>('#compare-patrol')?.addEventListener('click', () => void runPatrolComparison())
  document.querySelector<HTMLButtonElement>('#plan-route-secondary')?.addEventListener('click', () => void plan())
  document.querySelector<HTMLSelectElement>('#planner')?.addEventListener('change', event => { plannerSelection = (event.currentTarget as HTMLSelectElement).value as Planner })
  document.querySelector<HTMLSelectElement>('#mission-mode')?.addEventListener('change', event => { missionMode = (event.currentTarget as HTMLSelectElement).value as MissionMode })
  document.querySelector<HTMLSelectElement>('#planner-uav-count')?.addEventListener('change', event => {
    plannerUavCount = Math.max(1, Math.min(4, Math.trunc(Number((event.currentTarget as HTMLSelectElement).value) || 1)))
  })
  document.querySelector<HTMLButtonElement>('#risk-layer-toggle')?.addEventListener('click', () => { riskLayerEnabled = !riskLayerEnabled; render() })
  document.querySelector<HTMLInputElement>('#relay-enabled')?.addEventListener('change', event => { relayEnabled = (event.currentTarget as HTMLInputElement).checked })
  document.querySelector<HTMLInputElement>('#agl')?.addEventListener('input', event => { agl = Number((event.currentTarget as HTMLInputElement).value); const label = document.querySelector('.range-label b'); if (label) label.textContent = `${agl} m`; sendFlightState(); updateTelemetry() })
  document.querySelector<HTMLInputElement>('#flight-speed')?.addEventListener('input', event => {
    flightSpeed = Number((event.currentTarget as HTMLInputElement).value)
    const label = document.querySelector<HTMLElement>('#speed-label')
    if (label) label.textContent = `${flightSpeed} m/s`
    sendFlightState()
    updateTelemetry()
  })
  document.querySelector<HTMLSelectElement>('#flight-route')?.addEventListener('change', event => {
    selectedRoute = Number((event.currentTarget as HTMLSelectElement).value)
    sendFlightState()
    updateTelemetry()
  })
  document.querySelector<HTMLButtonElement>('#flight-toggle')?.addEventListener('click', () => {
    if (settings.mode !== 'demo' || (!flightActive && windGustStop())) return
    flightActive = !flightActive
    if (flightActive && controlMode === '自动') telemetryState = { ...telemetryState, xRatio: -0.36, zRatio: -0.28, progress: 0 }
    pressedKeys.clear()
    sendFlightState()
    const button = document.querySelector<HTMLButtonElement>('#flight-toggle')
    if (button) button.textContent = flightActive ? '停止巡航' : controlMode === '自动' ? '开始自动巡航' : '开始手动巡航'
    const status = document.querySelector('.uav-panel .stat-list > div:first-child b')
    if (status) status.textContent = flightActive ? `${controlMode}巡航（仿真）` : '待命（仿真）'
    updateTelemetry()
  })
  document.querySelectorAll<HTMLButtonElement>('[data-mode]').forEach(button => button.addEventListener('click', () => {
    if (settings.mode !== 'demo') return
    controlMode = button.dataset.mode as typeof controlMode
    flightActive = false
    pressedKeys.clear()
    sendFlightState()
    document.querySelectorAll<HTMLButtonElement>('[data-mode]').forEach(item => item.classList.toggle('selected', item === button))
    const hint = document.querySelector('.wasd-hint')
    if (controlMode === '手动' && !hint) document.querySelector('.flight-route-label')?.insertAdjacentHTML('afterend', '<p class="panel-note wasd-hint">键盘控制：W 前进 · S 后退 · A 左移 · D 右移</p>')
    if (controlMode === '自动') hint?.remove()
    const toggle = document.querySelector<HTMLButtonElement>('#flight-toggle')
    if (toggle) toggle.textContent = '开始' + (controlMode === '自动' ? '自动' : '手动') + '巡航'
    const status = document.querySelector('.uav-panel .stat-list > div:first-child b')
    if (status) status.textContent = '待命（仿真）'
    updateTelemetry()
  }))
  document.querySelector<HTMLButtonElement>('#return-home')?.addEventListener('click', () => {
    if (settings.mode !== 'demo') return
    flightActive = false
    pressedKeys.clear()
    telemetryState = { ...telemetryState, xRatio: -0.36, zRatio: -0.28, speed: 0 }
    sendFlightState()
    updateTelemetry()
  })
  document.querySelector<HTMLDivElement>('#terrain')?.addEventListener('click', event => {
    const target = event.currentTarget as HTMLDivElement
    if (target.dataset.terrainDragged) { delete target.dataset.terrainDragged; return }
    const clicked = event.target as HTMLElement
    if (clicked.closest('.map-hud, .map-legend, .simulation-overlay, .sim-banner')) return
    if (clicked.classList.contains('dem-terrain-canvas') && !(event as MouseEvent).ctrlKey && workspace !== 'fire') return
    if (!ingest || !target.clientWidth || !target.clientHeight) return
    const bounds = ingest.dem_bounds || ingest.dem?.bounds || ingest.bbox || ingest.terrain?.bbox || ingest.sector?.bbox
    if (!bounds || ![bounds.west, bounds.east, bounds.south, bounds.north].every((n: unknown) => Number.isFinite(Number(n)))) return
    const rect = target.getBoundingClientRect()
    const x = (event.clientX - rect.left) / rect.width
    const y = (event.clientY - rect.top) / rect.height
    if (workspace === 'fire') {
      assessmentLocation = [Number(bounds.west) + x * (Number(bounds.east) - Number(bounds.west)), Number(bounds.north) - y * (Number(bounds.north) - Number(bounds.south))]
      fireAssessment = null; dispatchResult = null; dispatchAudit = null; render(); return
    }
    if (settings.mode !== 'demo') return
    simulationFire = [Number(bounds.west) + x * (Number(bounds.east) - Number(bounds.west)), Number(bounds.north) - y * (Number(bounds.north) - Number(bounds.south))]
    render()
  })
  document.querySelector<HTMLButtonElement>('#clear-fire')?.addEventListener('click', event => { event.stopPropagation(); simulationFire = null; render() })
  document.querySelector<HTMLButtonElement>('#clear-fire-secondary')?.addEventListener('click', () => { simulationFire = null; render() })
  document.querySelector<HTMLInputElement>('#image-upload')?.addEventListener('change', event => {
    const file = (event.currentTarget as HTMLInputElement).files?.[0]
    if (!file) return
    if (imgUrl) URL.revokeObjectURL(imgUrl)
    imgUrl = URL.createObjectURL(file); imageName = file.name; review = ''; render()
  })
  document.querySelectorAll<HTMLButtonElement>('[data-review]').forEach(button => button.addEventListener('click', () => { review = button.dataset.review === 'confirmed' ? '人工确认异常' : '人工排除异常'; render() }))
  const fireValue = (id: string, fallback: number) => Number(document.querySelector<HTMLInputElement>(id)?.value ?? fallback)
  document.querySelector<HTMLInputElement>('#fire-surface-temp')?.addEventListener('input', event => {
    surfaceTemperature = Number((event.currentTarget as HTMLInputElement).value)
    const delta = document.querySelector<HTMLElement>('#fire-delta-preview')
    if (delta) delta.textContent = `${(surfaceTemperature - backgroundTemperature).toFixed(1)} °C`
  })
  document.querySelector<HTMLInputElement>('#fire-background-temp')?.addEventListener('input', event => {
    backgroundTemperature = Number((event.currentTarget as HTMLInputElement).value)
    const delta = document.querySelector<HTMLElement>('#fire-delta-preview')
    if (delta) delta.textContent = `${(surfaceTemperature - backgroundTemperature).toFixed(1)} °C`
  })
  document.querySelector<HTMLButtonElement>('#assess-fire')?.addEventListener('click', () => void runFireAssessment({
    delta_t_c: fireValue('#fire-surface-temp', surfaceTemperature) - fireValue('#fire-background-temp', backgroundTemperature), smoke_conf: fireValue('#fire-smoke-conf', 0.82),
  }))
  document.querySelector<HTMLInputElement>('#commander-name')?.addEventListener('input', event => { commanderName = (event.currentTarget as HTMLInputElement).value })
  document.querySelector<HTMLInputElement>('#commander-reason')?.addEventListener('input', event => { commanderReason = (event.currentTarget as HTMLInputElement).value })
  document.querySelectorAll<HTMLInputElement>('[data-dispatch-resource]').forEach(input => input.addEventListener('input', event => {
    const target = event.currentTarget as HTMLInputElement
    const key = target.dataset.dispatchResource as keyof typeof dispatchResources
    const maximum = settings.resources[key]
    const requested = Number(target.value)
    dispatchResources[key] = Number.isFinite(requested) ? Math.min(maximum, Math.max(0, Math.trunc(requested))) : 0
    if (target.value !== '' && Number(target.value) !== dispatchResources[key]) target.value = String(dispatchResources[key])
  }))
  document.querySelector<HTMLButtonElement>('#dispatch-approve')?.addEventListener('click', () => void submitDispatch('approve'))
  document.querySelector<HTMLButtonElement>('#dispatch-reject')?.addEventListener('click', () => void submitDispatch('reject'))
  document.querySelector<HTMLInputElement>('#audit-lookup-id')?.addEventListener('input', event => { auditLookup = (event.currentTarget as HTMLInputElement).value })
  document.querySelector<HTMLFormElement>('#audit-lookup-form')?.addEventListener('submit', event => { event.preventDefault(); void lookupAudit(auditLookup) })
  document.querySelector<HTMLButtonElement>('#audit-export')?.addEventListener('click', () => void exportAudit(dispatchAudit?.incident_id || auditLookup))
}

async function runFireAssessment(values: { delta_t_c: number; smoke_conf: number }): Promise<void> {
  const bounds = ingest?.dem_bounds || ingest?.dem?.bounds || ingest?.bbox || ingest?.terrain?.bbox || ingest?.sector?.bbox
  if (!ingest || !bounds || !ingest.snapshot_id) { fireError = '请先载入包含边界和快照编号的样区数据。'; render(); return }
  fireBusy = true; fireError = ''; dispatchResult = null; dispatchAudit = null; render()
  try {
    fireAssessment = await assessIncident({ sector_id: selectedSector, snapshot_id: ingest.snapshot_id, ...values, location: assessmentLocation || simulationFire || [(Number(bounds.west) + Number(bounds.east)) / 2, (Number(bounds.south) + Number(bounds.north)) / 2] })
    dispatchResources = { vehicles: 0, personnel: 0, equipment: 0 }
    auditLookup = fireAssessment.incident_id
    agentExplanation = null
    void loadAgentExplanation(fireAssessment)
    commanderName = ''; commanderReason = ''
    workspace = 'fire'
  } catch (cause) { fireError = cause instanceof Error ? cause.message : '火情评估失败' }
  finally { fireBusy = false; render() }
}

async function submitDispatch(action: 'approve' | 'reject'): Promise<void> {
  if (!fireAssessment) return
  if (!commanderName.trim()) { commandError = '请填写指挥员姓名；该姓名为手动输入，系统不验证身份。'; render(); return }
  if (!commanderReason.trim()) { commandError = '请填写非空处置理由。'; render(); return }
  const safeRoute = fireAssessment.routing.status === 'SAFE_ROUTE_FOUND' && Boolean(fireAssessment.routing.route_id && fireAssessment.routing.confirmation_token)
  if (action === 'approve' && !safeRoute) return
  commandBusy = true; commandError = ''; render()
  try {
    dispatchResult = await hitlDispatch({
      incident_id: fireAssessment.incident_id,
      action,
      route_id: safeRoute ? fireAssessment.routing.route_id! : undefined,
      confirmation_token: safeRoute ? fireAssessment.routing.confirmation_token! : undefined,
      manual_confirmed: true,
      commander_name: commanderName.trim(),
      reason: `${commanderReason.trim()}；拟投入资源（${action === 'approve' ? '登记方案' : '拒绝不投入'}）：车辆 ${dispatchResources.vehicles}/${settings.resources.vehicles}，人员 ${dispatchResources.personnel}/${settings.resources.personnel}，装备 ${dispatchResources.equipment}/${settings.resources.equipment}。仅登记决策，非实际出动。`,
    })
    auditLookup = dispatchResult.incident_id
    dispatchAudit = await fetchAudit(dispatchResult.incident_id)
  } catch (cause) { commandError = cause instanceof Error ? cause.message : '处置提交或审计查询失败' }
  finally { commandBusy = false; render() }
}

async function loadAgentExplanation(assessment: FireAssessment): Promise<void> {
  let result: NonNullable<typeof agentExplanation>
  try {
    result = await fetchAgentExplanation(assessment.incident_id, assessment.sector_id, assessment.snapshot_id)
  } catch (cause) {
    result = { error: cause instanceof Error ? cause.message : '解释请求失败' }
  }
  if (fireAssessment !== assessment) return
  agentExplanation = result
  render()
}

async function exportAudit(id: string): Promise<void> {
  const incidentId = id.trim()
  if (!incidentId) { commandError = '请先查询或生成事件审计记录。'; render(); return }
  commandBusy = true; commandError = ''; render()
  try {
    const response = await fetchAuditExport(incidentId, 'html')
    const html = await response.text()
    const exportWindow = window.open('', '_blank')
    if (!exportWindow) throw new Error('浏览器阻止了审计导出窗口，请允许弹出窗口后重试。')
    exportWindow.document.open()
    exportWindow.document.write(html)
    exportWindow.document.close()
  } catch (cause) { commandError = cause instanceof Error ? cause.message : '审计导出失败' }
  finally { commandBusy = false; render() }
}

async function lookupAudit(id: string): Promise<void> {
  const incidentId = id.trim()
  if (!incidentId) { commandError = '请输入事件 ID。'; render(); return }
  commandBusy = true; commandError = ''; render()
  try { dispatchAudit = await fetchAudit(incidentId); auditLookup = incidentId }
  catch (cause) { dispatchAudit = null; commandError = cause instanceof Error ? cause.message : '审计查询失败' }
  finally { commandBusy = false; render() }
}

function bindSettings(): void {
  document.querySelector<HTMLButtonElement>('#back-dashboard')?.addEventListener('click', () => { settingsView = false; settingsError = ''; render() })
  const value = (id: string) => document.querySelector<HTMLInputElement>(id)?.value || ''
  const run = async (action: () => Promise<void>) => {
    settingsBusy = true; settingsError = ''; settingsNotice = ''; render()
    try { await action() } catch (cause) { settingsError = cause instanceof Error ? cause.message : '设置保存失败' }
    finally { settingsBusy = false; render() }
  }
  document.querySelector<HTMLSelectElement>('#drone-protocol')?.addEventListener('change', event => { droneForm.protocol = (event.currentTarget as HTMLSelectElement).value })
  document.querySelector<HTMLInputElement>('#drone-address')?.addEventListener('input', event => { droneForm.address = (event.currentTarget as HTMLInputElement).value })
  document.querySelector<HTMLInputElement>('#drone-port')?.addEventListener('input', event => { droneForm.port = (event.currentTarget as HTMLInputElement).value })
  document.querySelector<HTMLInputElement>('#drone-baud')?.addEventListener('input', event => { droneForm.baud_rate = (event.currentTarget as HTMLInputElement).value })
  document.querySelector<HTMLButtonElement>('#save-drone')?.addEventListener('click', () => void run(async () => {
    const drone: NonNullable<Parameters<typeof patchSettings>[0]['drone']> = {}
    if (droneForm.protocol) drone.protocol = droneForm.protocol
    if (droneForm.address) drone.address = droneForm.address
    if (droneForm.port) drone.port = Number(droneForm.port)
    if (droneForm.baud_rate) drone.baud_rate = Number(droneForm.baud_rate)
    settings = await patchSettings({ drone })
    settingsNotice = '无人机参数已保存；设备仍未连接/未验证。'
  }))
  document.querySelector<HTMLInputElement>('#camera-name')?.addEventListener('input', event => { cameraForm.name = (event.currentTarget as HTMLInputElement).value })
  document.querySelector<HTMLInputElement>('#camera-url')?.addEventListener('input', event => { cameraForm.url = (event.currentTarget as HTMLInputElement).value })
  document.querySelector<HTMLButtonElement>('#save-camera')?.addEventListener('click', () => void run(async () => {
    if (!cameraForm.name.trim() || !cameraForm.url.trim()) throw new Error('请填写摄像头名称和地址')
    const camera = { id: crypto.randomUUID(), name: cameraForm.name.trim(), url: cameraForm.url.trim() }
    await patchSettings({ cameras: [...settings.cameras.map(({ id, name, url }) => ({ id, name, url })), camera] })
    settings.cameras = [...settings.cameras, { ...camera, connection_status: 'offline', verified: false }]
    cameraForm = { name: '', url: '' }; settingsNotice = '摄像头地址已保存，状态仍为 offline。'
  }))
  document.querySelectorAll<HTMLButtonElement>('[data-remove-camera]').forEach(button => button.addEventListener('click', () => void run(async () => {
    const id = button.dataset.removeCamera
    await patchSettings({ cameras: settings.cameras.filter(camera => camera.id !== id).map(({ id, name, url }) => ({ id, name, url })) })
    settings.cameras = settings.cameras.filter(camera => camera.id !== id)
  })))
  document.querySelectorAll<HTMLButtonElement>('[data-select-imagery]').forEach(button => button.addEventListener('click', () => {
    selectedImageryId = button.dataset.selectImagery || ''
    settingsNotice = '地图影像已选定；切换到真实模式即可查看。'
    render()
  }))
  document.querySelector<HTMLInputElement>('#geotiff-upload')?.addEventListener('change', event => {
    const file = (event.currentTarget as HTMLInputElement).files?.[0]
    if (!file) return
    void run(async () => { const uploaded = await uploadImagery(file); imageryFiles = (await fetchImagery()).imagery; selectedImageryId = uploaded.id; settingsNotice = 'GeoTIFF 已解码并登记，可在真实模式地图中查看。' })
  })
  document.querySelector<HTMLInputElement>('#route-name')?.addEventListener('input', event => { routeName = (event.currentTarget as HTMLInputElement).value })
  document.querySelector<HTMLTextAreaElement>('#route-json')?.addEventListener('input', event => { routeJson = (event.currentTarget as HTMLTextAreaElement).value })
  document.querySelector<HTMLButtonElement>('#save-route')?.addEventListener('click', () => void run(async () => {
    let waypoints: RoutePreset['waypoints']
    try { waypoints = JSON.parse(routeJson) } catch { throw new Error('航点 JSON 格式无效') }
    if (!routeName.trim() || !Array.isArray(waypoints) || waypoints.length < 2 || !waypoints.every(point => Number.isFinite(point?.longitude) && Number.isFinite(point?.latitude))) throw new Error('请提供名称及至少两个有效经纬度航点')
    await createRoutePreset({ name: routeName.trim(), waypoints })
    routePresets = (await fetchRoutePresets()).routes; routeName = ''; settingsNotice = '路线预设已保存。'
  }))
  document.querySelectorAll<HTMLButtonElement>('[data-delete-route]').forEach(button => button.addEventListener('click', () => void run(async () => {
    await deleteRoutePreset(button.dataset.deleteRoute || ''); routePresets = (await fetchRoutePresets()).routes; settingsNotice = '路线预设已删除。'
  })))
  document.querySelector<HTMLButtonElement>('#save-weather')?.addEventListener('click', () => {
    const location = document.querySelector<HTMLSelectElement>('#weather-location')?.value || settings.weather_location
    void run(async () => {
      settings = await patchSettings({ weather_location: location })
      weatherResult = await fetchWeather(location)
      settingsNotice = weatherResult.status === 'available' ? '天气地区已保存并获取实时天气。' : '地区已保存，但天气 API 暂不可用。'
    })
  })
  ;(['vehicles', 'personnel', 'equipment'] as const).forEach(key => document.querySelector<HTMLInputElement>(`#resource-${key}`)?.addEventListener('input', event => { resourceForm[key] = Math.max(0, Number((event.currentTarget as HTMLInputElement).value) || 0) }))
  document.querySelector<HTMLButtonElement>('#save-resources')?.addEventListener('click', () => void run(async () => {
    settings = await patchSettings({ resources: resourceForm }); settingsNotice = '资源数量已保存。'
  }))
}

async function loadSettingsData(): Promise<void> {
  try {
    const [saved, routes, locations, imagery] = await Promise.all([fetchSettings(), fetchRoutePresets(), fetchWeatherLocations(), fetchImagery()])
    imageryFiles = imagery.imagery
    if (!imageryFiles.some(item => item.id === selectedImageryId)) selectedImageryId = imageryFiles[0]?.id || ''
    settings = saved; routePresets = routes.routes; weatherLocations = locations.locations; imageryFiles = imagery.imagery
    droneForm = { protocol: saved.drone.protocol || '', address: saved.drone.address || '', port: saved.drone.port == null ? '' : String(saved.drone.port), baud_rate: saved.drone.baud_rate == null ? '' : String(saved.drone.baud_rate) }
    resourceForm = { ...saved.resources }
    render()
    weatherResult = await fetchWeather(saved.weather_location)
    render()
  } catch (cause) {
    error = cause instanceof Error ? cause.message : '系统设置载入失败'
    render()
  }
}

async function refresh(): Promise<void> {
  patrolComparison = null
  loading = true; error = ''; render()
  try {
    const [healthResult, sectorResult, imageryResult] = await Promise.all([fetchHealth(), fetchSectors(), fetchImagery()])
    health = healthResult
    sectors = sectorResult.sectors
    imageryFiles = imageryResult.imagery
    if (!imageryFiles.some(item => item.id === selectedImageryId)) selectedImageryId = imageryFiles[0]?.id || ''
    const selected = sectors.find(item => item.id === selectedSector && item.available) || sectors.find(item => item.available)
    if (!selected) throw new Error('暂无可用样区快照')
    selectedSector = selected.id
    ingest = await ingestSector({ sector_id: selected.id, snapshot_id: selected.snapshot_id || undefined, mode })
    patrol = null
  } catch (cause) {
    error = cause instanceof Error ? cause.message : '样区数据刷新失败'
    if (!ingest) ingest = null
  } finally { loading = false; render() }
}

async function runPatrolComparison(): Promise<void> {
  const snapshot = ingest
  if (!snapshot?.snapshot_id || loading) return
  const input = { sector_id: selectedSector, snapshot_id: snapshot.snapshot_id, agl_m: agl, uav_count: plannerUavCount }
  patrolComparison = null
  loading = true; error = ''; render()
  try {
    const result = await comparePatrol(input)
    if (ingest === snapshot) patrolComparison = { input, result }
  } catch (cause) {
    if (ingest === snapshot) error = cause instanceof Error ? cause.message : 'A/B 对比失败'
  } finally { loading = false; render() }
}

async function plan(plannerOverride?: Planner): Promise<void> {
  if (!ingest) return
  loading = true; error = ''; render()
  try {
    const planner = plannerOverride || plannerSelection || 'uniform_single'
    stopStream?.()
    stopStream = null
    streamEvents = []
    streamState = { status: 'disconnected', lastSequence: 0 }
    patrol = await planPatrol({ sector_id: selectedSector, snapshot_id: ingest.snapshot_id, agl_m: agl, uav_count: plannerUavCount, mission_mode: missionMode, enable_relay: relayEnabled, planner, flight_mode: 'terrain_following' })
    if (patrol?.mission_id) {
      stopStream = startTeachingStream(event => { streamEvents = [...streamEvents, event].slice(-20); render() }, state => { streamState = state; render() }, `/api/v1/sim/stream/${encodeURIComponent(patrol.mission_id)}`)
    }
  } catch (cause) { error = cause instanceof Error ? cause.message : '路线规划失败' }
  finally { loading = false; render() }
}

render()
void loadSettingsData()
void refresh()
