import { test, expect } from '@playwright/test'

test.describe('reference workflow', () => {
  test('overview template → new task preserves goal and validates empty submit', async ({ page }) => {
    await page.goto('/workspace?reference=1&fixture=overview')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 30_000 })

    await page.getByRole('button', { name: '实现一个新功能，并补齐接口与回归测试' }).click()
    await expect(page.locator('#overview-goal')).toHaveValue(/实现一个新功能/)

    await page.getByRole('button', { name: '创建任务' }).click()
    await expect(page).toHaveURL(/\/tasks\/new/)
    await expect(page.locator('[data-page-id="02-new-task"]')).toBeVisible()
    await expect(page.locator('#new-task-goal')).toHaveValue(/实现一个新功能/)

    const existing = await page.locator('#new-task-goal').inputValue()
    await page.getByRole('button', { name: '定位并修复问题，说明复现步骤与验收标准' }).click()
    await expect(page.locator('#new-task-goal')).toHaveValue(new RegExp(`${existing.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}；定位并修复问题`))

    await page.locator('#new-task-goal').fill('')
    await page.getByRole('button', { name: /创建并/ }).click({ force: true })
    await expect(page.getByRole('alert')).toContainText(/请填写任务目标|任务目标/)
  })

  test('settings sections only show their own content', async ({ page }) => {
    await page.goto('/settings/connection?reference=1&fixture=settings')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 30_000 })
    await expect(page.getByRole('heading', { name: '服务连接' })).toBeVisible()
    await expect(page.getByRole('heading', { name: '外观与交互' })).toHaveCount(0)

    await page.getByRole('button', { name: '外观与交互' }).click()
    await expect(page.getByRole('heading', { name: '外观与交互' })).toBeVisible()
    await expect(page.getByRole('heading', { name: '服务连接' })).toHaveCount(0)

    await page.getByRole('button', { name: '通知' }).click()
    await expect(page.getByRole('heading', { name: '通知' })).toBeVisible()
    await expect(page.getByRole('heading', { name: '外观与交互' })).toHaveCount(0)
  })

  test('command palette searches tasks and jumps with the keyboard', async ({ page }) => {
    await page.goto('/workspace?reference=1&fixture=overview')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 30_000 })

    await page.getByRole('button', { name: '搜索任务或执行命令' }).click()
    const search = page.getByRole('combobox', { name: '搜索任务、页面或设置' })
    await expect(search).toBeVisible()
    await expect(page.getByRole('listbox', { name: '命令与任务搜索结果' })).toBeVisible()

    await search.fill('订单')
    const option = page.getByRole('option').filter({ hasText: '订单' }).first()
    await expect(option).toBeVisible({ timeout: 15_000 })
    await expect(option).toHaveAttribute('aria-selected', 'true')
    await search.press('ArrowDown')
    await search.press('ArrowUp')
    await search.press('Enter')
    await expect(page).toHaveURL(/\/tasks\//)
    await expect(page.getByRole('dialog', { name: /搜索与命令/ })).toHaveCount(0)
  })

  test('mobile width has no horizontal overflow', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/workspace?reference=1&fixture=overview')
    await expect(page.locator('html')).toHaveAttribute('data-visual-ready', 'true', { timeout: 30_000 })
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
    expect(overflow).toBe(false)
  })
})
