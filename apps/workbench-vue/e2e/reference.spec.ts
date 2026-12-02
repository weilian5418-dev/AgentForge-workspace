import { test, expect } from '@playwright/test'
import { mkdir, writeFile } from 'node:fs/promises'
import { execSync } from 'node:child_process'

const pages = [
  ['01-overview', '/workspace', 'overview'],
  ['02-new-task', '/tasks/new', 'newTask'],
  ['03-execution', '/tasks/demo-order-export', 'executing'],
  ['04-delivery-review', '/tasks/demo-order-export/delivery', 'deliveryReady'],
  ['05-task-library', '/tasks', 'taskLibrary'],
  ['06-inbox', '/inbox', 'approvalPending'],
  ['07-executors', '/executors', 'executors'],
  ['08-harness-profile', '/executors/profiles/demo-frontend', 'profile'],
  ['09-knowledge-library', '/knowledge', 'knowledge'],
  ['10-knowledge-document', '/knowledge/demo-api-contract', 'document'],
  ['11-extensions', '/extensions', 'extensions'],
  ['12-settings-system', '/settings/connection', 'settings'],
] as const

const runId = process.env.VISUAL_RUN_ID ?? `repair-${new Date().toISOString().slice(0, 10)}`

async function writeEnvironment() {
  let commit = 'unknown'
  try { commit = execSync('git rev-parse --short HEAD', { encoding: 'utf8' }).trim() } catch { /* optional */ }
  await mkdir(`visual/${runId}`, { recursive: true })
  await writeFile(`visual/${runId}/environment.json`, JSON.stringify({
    runId,
    capturedAt: new Date().toISOString(),
    commit,
    viewport: { width: 2048, height: 1152, deviceScaleFactor: 1 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    colorScheme: 'light',
    reference: true,
  }, null, 2))
}

test.beforeAll(async () => {
  await writeEnvironment()
  await mkdir(`visual/${runId}/current/2048`, { recursive: true })
})

for (const [id, route, fixture] of pages) {
  test(id, async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', error => errors.push(error.message))
    await page.goto(`${route}?reference=1&fixture=${fixture}`)
    await page.evaluate(async () => { await document.fonts.ready })
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 45_000 })
    expect(await page.locator('html').getAttribute('data-visual-error'), 'visual subsystem must not report an error').toBeNull()
    await expect(page.locator(`[data-page-id="${id}"]`)).toBeVisible()
    const fontsLoaded = await page.evaluate(() =>
      document.fonts.check('18px "AF Sans"', '订单导出') &&
      document.fonts.check('18px "AF Latin"', 'AgentForge'),
    )
    expect(fontsLoaded).toBe(true)
    expect(errors).toEqual([])
    await mkdir('visual/current', { recursive: true })
    await page.screenshot({
      path: `visual/current/${id}.png`,
      animations: 'disabled',
      caret: 'hide',
      fullPage: false,
    })
    await page.screenshot({
      path: `visual/${runId}/current/${id}.png`,
      animations: 'disabled',
      caret: 'hide',
      fullPage: false,
    })
    await page.screenshot({
      path: `visual/${runId}/current/2048/${id}.png`,
      animations: 'disabled',
      caret: 'hide',
      fullPage: false,
    })
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
    expect(overflow).toBe(false)
  })
}

test('03-execution ready is stable across three captures', async ({ page }) => {
  const digests: string[] = []
  for (let i = 0; i < 3; i++) {
    await page.goto('/tasks/demo-order-export?reference=1&fixture=executing')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 45_000 })
    expect(await page.locator('html').getAttribute('data-visual-error')).toBeNull()
    const digest = await page.evaluate(() => {
      const graph = document.querySelector('[data-region="graph"]')?.getBoundingClientRect()
      const artifact = document.querySelector('[data-region="artifact"]')?.getBoundingClientRect()
      const selected = document.querySelector('.af-file-list [data-active="true"]')?.textContent?.trim() ?? ''
      return JSON.stringify({
        graph: graph && { w: Math.round(graph.width), h: Math.round(graph.height) },
        artifact: artifact && { w: Math.round(artifact.width), h: Math.round(artifact.height) },
        selected,
        zoom: document.querySelector('.af-flow-toolbar span')?.textContent?.trim() ?? '',
      })
    })
    digests.push(digest)
  }
  expect(digests[0]).toBe(digests[1])
  expect(digests[1]).toBe(digests[2])
})
