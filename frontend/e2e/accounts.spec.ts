import { test, expect } from '@playwright/test'

test.describe('Local accounts and roles', () => {
  test('creates, updates, disables and deletes a local account through Settings', async ({ page }) => {
    const username = `e2e_user_${Date.now()}`

    await page.goto('/settings')
    const accounts = page
      .locator('section.panel')
      .filter({ has: page.getByRole('heading', { name: 'Accounts & roles', exact: true }) })

    await expect(accounts).toBeVisible()
    await expect(
      accounts.getByText(/current session: local-user \(local, role admin\)/),
    ).toBeVisible()
    await expect(accounts.getByText('No accounts yet. Create the first one below.')).toBeVisible()

    await accounts.getByLabel('New username').fill(username)
    await accounts.getByLabel('Display name').fill('E2E Editor')
    await accounts.getByLabel('New password').fill('e2e-password-123')
    await accounts.getByLabel('New role').selectOption('editor')
    await accounts.getByRole('button', { name: 'Create user' }).click()
    await expect(accounts.getByText(`Created ${username} (editor).`)).toBeVisible()
    await expect(accounts.getByLabel(`Role for ${username}`)).toHaveValue('editor')

    await accounts.getByLabel(`Role for ${username}`).selectOption('viewer')
    await expect(accounts.getByText(`Role for ${username} is now viewer.`)).toBeVisible()

    await accounts.getByRole('button', { name: `Disable ${username}` }).click()
    await expect(
      accounts.getByText(`${username} is now disabled (sessions revoked).`),
    ).toBeVisible()
    await expect(accounts.getByRole('button', { name: `Enable ${username}` })).toBeVisible()

    await accounts.getByRole('button', { name: `Delete ${username}` }).click()
    await expect(accounts.getByText(`Deleted ${username}.`)).toBeVisible()
    await expect(accounts.getByLabel(`Role for ${username}`)).toHaveCount(0)
  })
})
