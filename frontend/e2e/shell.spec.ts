import { test, expect } from '@playwright/test'

test.describe('NEXUS IDE single-port runtime shell', () => {
  test('serves the SPA shell and reports a connected local runtime', async ({ page }) => {
    await page.goto('/')
    await expect(page.getByRole('link', { name: 'NEXUS IDE home' })).toBeVisible()
    await expect(page.getByRole('complementary', { name: 'Main navigation' })).toBeVisible()
    await expect(page.getByRole('heading', { level: 1, name: /Build something/ })).toBeVisible()
    await expect(page.getByText('CONNECTED', { exact: true })).toBeVisible()
  })

  test('navigates the sidebar and survives deep-link reloads', async ({ page }) => {
    await page.goto('/')

    await page.getByRole('link', { name: 'Marketplace', exact: true }).click()
    await expect(page).toHaveURL(/\/marketplace$/)
    await expect(page.getByRole('heading', { level: 1, name: 'Marketplace' })).toBeVisible()

    await page.getByRole('link', { name: 'Diff Files', exact: true }).click()
    await expect(page).toHaveURL(/\/diff$/)
    await expect(page.getByRole('heading', { level: 1, name: 'Diff Files' })).toBeVisible()

    await page.getByRole('link', { name: 'Settings', exact: true }).click()
    await expect(page).toHaveURL(/\/settings$/)
    await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()

    await page.reload()
    await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
    await expect(page).toHaveURL(/\/settings$/)
  })

  test('persists the selected theme across reloads', async ({ page }) => {
    await page.goto('/settings')
    await page.getByRole('button', { name: 'Dark theme' }).click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await page.reload()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  })
})
