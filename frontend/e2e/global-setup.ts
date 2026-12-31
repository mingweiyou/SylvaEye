import { request } from '@playwright/test'

export default async function globalSetup() {
  const baseURL = process.env.API_PROXY_TARGET || process.env.API_BASE_URL || 'http://127.0.0.1:8000'
  const api = await request.newContext({ baseURL })
  const health = await api.get('/api/v1/health')
  if (health.status() !== 200) throw new Error(`live probe health expected 200, got ${health.status()}`)
  const ingest = await api.post('/api/v1/sectors/ingest', { data: {} })
  if (ingest.status() !== 422) throw new Error(`live probe validation expected 422, got ${ingest.status()}`)
  const catalog = await api.get('/api/v1/patrol/plan')
  const rows = await catalog.json()
  if (catalog.status() !== 200 || !Array.isArray(rows) || !rows.length ||
      !rows.every(s=>s.available && s.verified_source && s.snapshot_id)) throw new Error('public plan catalog failed')
  const plan = await api.post('/api/v1/patrol/plan', { data: {} })
  if (plan.status() !== 422 || (await plan.json()).error.code !== 'VALIDATION_ERROR') throw new Error('patrol validation failed')
  const report = {
    public_plan_count: rows.length, public_plan_status: catalog.status(),
    empty_plan_status: plan.status(),
    checked_at: new Date().toISOString(),
    base_url: baseURL,
    health_status: health.status(),
    health: await health.json(),
    empty_ingest_status: ingest.status(),
    empty_ingest: await ingest.json(),
  }
  await import('node:fs/promises').then(fs => fs.mkdir('test-results', { recursive: true }))
  await import('node:fs/promises').then(fs => fs.writeFile('test-results/live-probe.json', JSON.stringify(report, null, 2)))
  await api.dispose()
  console.log(`live-probe PASS: GET /api/v1/health ${health.status()} · POST /api/v1/sectors/ingest {} ${ingest.status()} · test-results/live-probe.json`)
}
