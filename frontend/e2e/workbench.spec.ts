import { test, expect } from '@playwright/test'

const health = { status: 'ok', service: 'sylvaeye', version: '1', database: 'ok', online_sources: 'not_configured', request_id: 'req-1', algorithm_version: 'test-v1' }
const sector = { id: 'forest-demo', name: '教学林区', captured_at: '2026-12-11T00:00:00Z', snapshot_id: 'snap-demo', available: true, teaching_example: true, verified_source: false, status: 'available' }
const settings = { mode: 'demo', drone: { address: null, port: null, baud_rate: null, protocol: null, connection_status: 'not_connected', verified: false }, cameras: [], weather_location: 'beijing', resources: { vehicles: 0, personnel: 0, equipment: 0 } }

async function mockApi(page, missingDem = false) {
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/health')) return route.fulfill({ json: health })
    if (route.request().method() === 'GET' && url.pathname.endsWith('/forest-health/anomalies')) {
      return route.fulfill({ json: {
        anomalies: [], comparison: null, sector_id: sector.id, snapshot_id: sector.snapshot_id,
        request_id: 'mock-anomalies', identity_note: '未认证模拟身份',
      } })
    }
    if (url.pathname.endsWith('/sectors/ingest')) {
      if (missingDem) return route.fulfill({ json: {sector, snapshot_id:'snap-demo', teaching_example:true, terrain:{}} })
      const source = await route.fetch({postData:{sector_id:'liangshan-teaching',mode:'snapshot_only'}})
      expect(source.status()).toBe(200)
      const snapshot = await source.json()
      expect(snapshot.dem_values.length).toBeGreaterThan(1)
      return route.fulfill({json:{...snapshot,sector,snapshot_id:'snap-demo'}})
    }
    if (url.pathname.endsWith('/sectors')) return route.fulfill({ json: { sectors: [sector] } })
    if (url.pathname.endsWith('/settings/routes')) return route.fulfill({ json: { routes: [] } })
    if (url.pathname.endsWith('/settings/weather/locations')) return route.fulfill({ json: { locations: [{ code: 'beijing', name: '北京', latitude: 39.9, longitude: 116.4 }] } })
    if (url.pathname.endsWith('/settings/weather')) return route.fulfill({ json: { location: { code: 'beijing', name: '北京', latitude: 39.9, longitude: 116.4 }, status: 'unavailable', source: 'test', weather: null } })
    if (url.pathname.endsWith('/settings/imagery')) return route.fulfill({ json: { imagery: [] } })
    if (url.pathname.endsWith('/settings')) return route.fulfill({ json: settings })
    if (url.pathname.endsWith('/patrol/plan')) return route.fulfill({ json: { routes: [], metrics: {}, relay: null } })
    return route.fulfill({ status: 200, json: {} })
  })
}

test('dashboard loads a real API teaching snapshot and clearly labels its simulation', async ({ page }) => {
  test.info().annotations.push({ type: 'evidence', description: 'real-api' })
  const ingestResponse = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/v1/sectors/ingest' && response.request().method() === 'POST',
  )
  await page.goto('/?sector=liangshan-teaching')
  const response = await ingestResponse
  expect(response.status()).toBe(200)
  expect(await response.json()).toMatchObject({ snapshot_id: 'liangshan_teaching_v1', teaching_example: true })
  await expect(page.getByText('服务已连接')).toBeVisible()
  await expect(page.locator('#sector')).toHaveValue('liangshan-teaching')
  for (const id of ['tianmushan', 'daxinganling']) {
    await expect(page.locator(`#sector option[value="${id}"]`)).toBeDisabled()
  }
  await expect(page.locator('.map-panel .source-line')).toContainText('liangshan_teaching_v1')
  await expect(page.locator('.map-panel .source-line')).toContainText(/教学数据|模拟模式/)
  await expect(page.locator('#terrain canvas').first()).toBeVisible()
})

test('flight workspace sends the selected mission mode and planner to the API', async ({ page }) => {
  let planPayload: Record<string, unknown> | null = null
  await mockApi(page)
  await page.route('**/api/v1/patrol/plan', async route => {
    planPayload = route.request().postDataJSON()
    return route.fulfill({ json: { routes: [], metrics: {}, relay: null } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: /飞行/ }).click()
  await expect(page.locator('#mission-mode')).toBeVisible()
  await page.locator('#mission-mode').selectOption('forest_health')
  await page.locator('#planner').selectOption('risk_weighted_multi')
  await page.getByRole('button', { name: '规划巡护路线' }).click()
  await expect.poll(() => planPayload).not.toBeNull()
  expect(planPayload).toMatchObject({ mission_mode: 'forest_health', planner: 'risk_weighted_multi', sector_id: 'forest-demo', snapshot_id: 'snap-demo' })
})

test('flight workspace compares plans on the same teaching snapshot without starting a mission', async ({ page }) => {
  const missionRequests: string[] = []
  page.on('request', request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/patrol/plan' || path.startsWith('/api/v1/sim/stream/')) missionRequests.push(path)
  })
  await page.goto('/?sector=liangshan-teaching')
  await page.getByRole('button', { name: /飞行/ }).click()
  const compare = page.getByRole('button', { name: '同快照 A/B 对比' })
  await expect(compare).toBeEnabled()
  await page.locator('#planner-uav-count').selectOption('2')
  const responsePromise = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/patrol/ab-compare')
  await compare.click()
  const response = await responsePromise
  expect(response.status()).toBe(200)
  expect(response.request().postDataJSON()).toEqual({ sector_id: 'liangshan-teaching', snapshot_id: 'liangshan_teaching_v1', agl_m: 100, uav_count: 2 })
  const body = await response.json()
  const result = page.locator('#patrol-comparison')
  await expect(result).toContainText('教学仿真')
  await expect(result).toContainText(body.snapshot_id)
  await expect(result).toContainText('A · 均匀覆盖（1 架）')
  await expect(result).toContainText('B · 风险加权（2 架）')
  await expect(result).toContainText(`${body.proposed.total_energy_wh.toFixed(2)} Wh`)
  await expect(page.getByText('暂无路线规划结果')).toBeVisible()
  await page.locator('#refresh').click()
  await expect(result).toHaveCount(0)
  expect(missionRequests).toEqual([])
})

test('workspaces and the terrain map remain available at phone width', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mockApi(page)
  await page.goto('/')
  await expect(page.getByRole('navigation', { name: '功能工作区' })).toBeVisible()
  await expect(page.locator('#terrain')).toBeVisible()
  await expect(page.locator('#region')).toHaveText('教学林区')
  await expect(page.locator('#terrain canvas')).toBeVisible()
  await expect(page.getByRole('button', { name: /指挥审计/ })).toBeVisible()
  await page.getByRole('button', { name: /感知/ }).click()
  await expect(page.locator('.dashboard')).toHaveClass(/workspace-sensing/)
})

test('a missing terrain grid keeps planning disabled', async ({page}) => {
  await mockApi(page,true)
  await page.goto('/')
  await expect(page.locator('#region')).toHaveText('样区不可用')
  await page.locator('#tab1').click()
  await expect(page.locator('#plan')).toBeDisabled()
})
