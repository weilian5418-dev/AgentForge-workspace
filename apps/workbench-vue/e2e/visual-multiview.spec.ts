import { test, expect } from '@playwright/test'
import { mkdir } from 'node:fs/promises'

/**
 * Responsive evidence captures (not design-PNG overlays).
 * Run: VISUAL_RUN_ID=repair-... CI=1 pnpm exec playwright test e2e/visual-multiview.spec.ts
 */
const runId = process.env.VISUAL_RUN_ID ?? `repair-${new Date().toISOString().slice(0, 10)}`

const viewports = [
  { name: '1440', width: 1440, height: 900 },
  { name: '1280', width: 1280, height: 800 },
  { name: '1024', width: 1024, height: 768 },
  { name: '390', width: 390, height: 844 },
] as const

const samplePages = [
  ['01-overview', '/workspace', 'overview'],
  ['02-new-task', '/tasks/new', 'newTask'],
  ['03-execution', '/tasks/demo-order-export', 'executing'],
  ['04-delivery-review', '/tasks/demo-order-export/delivery', 'deliveryReady'],
  ['06-inbox', '/inbox', 'approvalPending'],
  ['12-settings-system', '/settings/connection', 'settings'],
] as const

for (const viewport of viewports) {
  for (const [id, route, fixture] of samplePages) {
    test(`${viewport.name}/${id}`, async ({ page }) => {
      await page.setViewportSize({ width: viewport.width, height: viewport.height })
      await page.goto(`${route}?reference=1&fixture=${fixture}`)
      await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 45_000 })
      expect(await page.locator('html').getAttribute('data-visual-error')).toBeNull()
      const dir = `visual/${runId}/current/${viewport.name}`
      await mkdir(dir, { recursive: true })
      await page.screenshot({
        path: `${dir}/${id}.png`,
        animations: 'disabled',
        caret: 'hide',
        fullPage: false,
      })
    })
  }
}
