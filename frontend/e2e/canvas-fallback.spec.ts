import { test, expect } from '@playwright/test'

test('terrain falls back to Canvas 2D when WebGL is unavailable', async ({ page }) => {
  test.info().annotations.push({ type: 'evidence', description: 'forced-webgl-unavailable' })
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext
    HTMLCanvasElement.prototype.getContext = function (type: string, ...args: unknown[]) {
      if (type === 'webgl' || type === 'webgl2' || type === 'experimental-webgl') return null
      return original.apply(this, [type, ...args] as [never, never])
    }
  })
  await page.route('**/api/v1/sectors/ingest', async route => {
    const response = await route.fetch()
    const payload = await response.json()
    payload.dem_values = [[1000, 1010], [1020, 1030]]
    payload.terrain_mode = 'real'
    await route.fulfill({ response, json: payload })
  })
  const ingestResponse = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/v1/sectors/ingest' && response.request().method() === 'POST',
  )
  await page.goto('/')
  expect((await ingestResponse).status()).toBe(200)
  await expect(page.locator('.terrain-canvas-fallback')).toBeVisible()
  await expect(page.locator('.terrain-canvas-fallback')).toHaveAttribute('aria-label', /Canvas 2D/)
  await expect(page.locator('#terrain .map-fallback-note')).toContainText('已回退到 2D 态势图')
})
