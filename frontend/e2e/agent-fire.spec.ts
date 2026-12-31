import { test, expect } from '@playwright/test'

const apiBase = process.env.API_BASE_URL || process.env.API_PROXY_TARGET || 'http://127.0.0.1:8000'

test('fire command returns a deterministic teaching explanation from the live API', async ({ request }) => {
  const response = await request.post(`${apiBase}/api/v1/agent/command`, {
    data: {
      text: '研判火情：温升 90°C，烟雾置信度 0.82，坐标 102.24,27.82，风速 4 m/s，风向 45 度，坡度 12 度',
      agent_mode: 'template',
      sector_id: 'liangshan_4km',
      snapshot_id: 'liangshan_4km_20261216',
    },
  })
  expect(response.status()).toBe(200)
  const result = await response.json()
  expect(result.tool_name).toBe('assess_incident')
  expect(result.tool_result.triage.verdict).toBe('CONFIRMED_WILDFIRE')
  expect(result.message).toContain('教学近似研判')
  expect(result.message).toContain('不是真实预测')
  expect(result.message).toContain('未批准或触发处置')
})

test('fire command asks for observed inputs instead of inventing them', async ({ request }) => {
  const response = await request.post(`${apiBase}/api/v1/agent/command`, {
    data: { text: '请研判凉山样区火情', agent_mode: 'template', sector_id: 'liangshan-teaching' },
  })
  expect(response.status()).toBe(200)
  const result = await response.json()
  expect(result.clarification_required).toBe(true)
  expect(result.tool_payload).toBeNull()
  expect(result.message).toContain('不会假定未观测数据')
})
