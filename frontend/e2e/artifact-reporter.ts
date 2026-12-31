import type { Reporter, TestCase, TestResult } from '@playwright/test/reporter'
import fs from 'node:fs/promises'
import path from 'node:path'

class ArtifactReporter implements Reporter {
  async onTestEnd(test: TestCase, result: TestResult) {
    if (result.status !== 'passed') return
    const screenshot = result.attachments.find(item => item.name === 'screenshot' && item.path)
    if (!screenshot?.path) return
    const folder = path.resolve('test-results', 'passed-screenshots')
    await fs.mkdir(folder, { recursive: true })
    const safeName = test.title.replace(/[^\p{L}\p{N}-]+/gu, '-').replace(/^-|-$/g, '').slice(0, 100)
    await fs.copyFile(screenshot.path, path.join(folder, `${safeName}.png`))
  }
}

export default ArtifactReporter
