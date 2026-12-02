import { test, expect } from '@playwright/test'

test.describe('shared shell geometry', () => {
  test('2048 header and rails match contract anchors', async ({ page }) => {
    await page.setViewportSize({ width: 2048, height: 1152 })
    await page.goto('/workspace?reference=1&fixture=overview')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 45_000 })

    const metrics = await page.evaluate(() => {
      const header = document.querySelector('.af-header')!.getBoundingClientRect()
      const search = document.querySelector('.af-search')!.getBoundingClientRect()
      const management = document.querySelector('.af-management-sidebar')!.getBoundingClientRect()
      return {
        headerHeight: Math.round(header.height),
        searchX: Math.round(search.left),
        managementWidth: Math.round(management.width),
      }
    })

    expect(Math.abs(metrics.headerHeight - 72)).toBeLessThanOrEqual(1)
    expect(Math.abs(metrics.managementWidth - 296)).toBeLessThanOrEqual(2)
    expect(metrics.searchX).toBeGreaterThan(1000)
    expect(metrics.searchX).toBeLessThan(1300)
  })

  test('1440 keeps primary nav on one line', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/workspace?reference=1&fixture=overview')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 45_000 })
    const nav = page.locator('.af-nav')
    await expect(nav).toBeVisible()
    const box = await nav.boundingBox()
    expect(box).toBeTruthy()
    expect(box!.height).toBeLessThanOrEqual(56)
  })

  test('1024 can switch the execution work surface', async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 768 })
    await page.goto('/tasks/demo-order-export?reference=1&fixture=executing')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 45_000 })
    await page.getByRole('button', { name: '执行与产物' }).click()
    await expect(page.locator('.af-workbench')).toBeVisible()
    await page.getByRole('button', { name: '对话与计划' }).click()
    await expect(page.locator('.af-conversation')).toBeVisible()
  })

  test('390 keeps navigation and create action reachable', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/workspace?reference=1&fixture=overview')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 45_000 })

    const headerHeight = await page.locator('.af-header').evaluate(el => Math.round(el.getBoundingClientRect().height))
    expect(Math.abs(headerHeight - 56)).toBeLessThanOrEqual(1)

    await page.getByRole('button', { name: '打开导航菜单' }).click()
    await expect(page.getByRole('dialog')).toBeVisible()
    await page.getByRole('button', { name: '关闭弹窗' }).click()

    await expect(page.getByRole('button', { name: '创建任务' })).toBeVisible()
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
    expect(overflow).toBe(false)
  })
})
