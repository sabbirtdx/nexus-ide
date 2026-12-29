import { test, expect } from '@playwright/test'

test.describe('Mobile layout', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('opens the navigation drawer, navigates, and closes it again', async ({ page }) => {
    await page.goto('/')
    const openButton = page.getByRole('button', { name: 'Open navigation' })
    await expect(openButton).toBeVisible()

    const nav = page.getByRole('complementary', { name: 'Main navigation' })
    await openButton.click()
    await expect(nav).toBeVisible()
    await expect(nav).toHaveClass(/drawer-open/)

    await nav.getByRole('link', { name: 'Marketplace', exact: true }).click()
    await expect(page).toHaveURL(/\/marketplace$/)
    await expect(page.getByRole('heading', { level: 1, name: 'Marketplace' })).toBeVisible()
    await expect(nav).not.toHaveClass(/drawer-open/)
    await expect(openButton).toBeVisible()

    await openButton.click()
    await expect(nav).toHaveClass(/drawer-open/)
    await nav.getByRole('button', { name: 'Close navigation' }).click()
    await expect(nav).not.toHaveClass(/drawer-open/)

    await page.getByRole('button', { name: 'Open navigation' }).click()
    await page.getByRole('button', { name: 'Close navigation' }).first().click()
    await expect(nav).not.toHaveClass(/drawer-open/)
  })
})
