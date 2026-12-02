import { test, expect } from '@playwright/test'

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
