import { test, expect } from '@playwright/test'

test.describe('Project, workspace, and preview workflow', () => {
  test('creates a project, authors and saves a file, and previews it in a script-free blob iframe', async ({ page }) => {
    const projectName = `E2E Project ${Date.now()}`

    await page.goto('/projects')
    await page.getByRole('button', { name: 'New project' }).click()
    await page.getByLabel('Project name').fill(projectName)
    await page.getByRole('button', { name: 'Create project' }).click()

    const card = page.getByRole('link', { name: new RegExp(projectName) })
    await expect(card).toBeVisible()
    const href = await card.getAttribute('href')
    expect(href).toMatch(/^\/projects\/[0-9a-f-]+$/)
    const projectId = href!.split('/').pop()!

    await card.click()
    await expect(page).toHaveURL(new RegExp(`/projects/${projectId}$`))
    await expect(page.getByRole('heading', { level: 1, name: projectName })).toBeVisible()
    await page.getByRole('link', { name: 'Open full code workspace' }).click()
    await expect(page).toHaveURL(new RegExp('/workspace\\?project=' + projectId + '

    await page.goto(`/workspace?project=${projectId}`)
    await expect(page.getByRole('heading', { level: 1, name: 'Code Workspace' })).toBeVisible()

    await page.getByRole('button', { name: 'New file' }).click()
    const dialog = page.getByRole('dialog', { name: 'New file' })
    await dialog.getByLabel('Relative path').fill('src/hello.html')
    await dialog.getByLabel('Initial content').fill('<!doctype html><html><body><h1>E2E preview heading</h1><p>first draft</p></body></html>')
    await dialog.getByRole('button', { name: 'Create file' }).click()
    await expect(page.getByText(/Created src\/hello\.html/)).toBeVisible()

    const editor = page.getByLabel('Edit src/hello.html')
    await expect(editor).toBeVisible()
    await editor.fill('<!doctype html><html><body><h1>E2E preview heading</h1><p>saved from browser</p></body></html>')
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(page.getByText('Saved locally. The file hash was checked before writing.')).toBeVisible()

    await page.getByRole('button', { name: 'Preview', exact: true }).click()
    const frame = page.locator('iframe[title="File preview"]')
    await expect(frame).toBeVisible()
    await expect(frame).toHaveAttribute('sandbox', '')
    await expect(frame).toHaveAttribute('src', /^blob:/)
    const preview = page.frameLocator('iframe[title="File preview"]')
    await expect(preview.getByRole('heading', { name: 'E2E preview heading' })).toBeVisible()
    await expect(preview.getByText('saved from browser')).toBeVisible()
  })
})
))

    await page.goto(`/workspace?project=${projectId}`)
    await expect(page.getByRole('heading', { level: 1, name: 'Code Workspace' })).toBeVisible()

    await page.getByRole('button', { name: 'New file' }).click()
    const dialog = page.getByRole('dialog', { name: 'New file' })
    await dialog.getByLabel('Relative path').fill('src/hello.html')
    await dialog.getByLabel('Initial content').fill('<!doctype html><html><body><h1>E2E preview heading</h1><p>first draft</p></body></html>')
    await dialog.getByRole('button', { name: 'Create file' }).click()
    await expect(page.getByText(/Created src\/hello\.html/)).toBeVisible()

    const editor = page.getByLabel('Edit src/hello.html')
    await expect(editor).toBeVisible()
    await editor.fill('<!doctype html><html><body><h1>E2E preview heading</h1><p>saved from browser</p></body></html>')
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(page.getByText('Saved locally. The file hash was checked before writing.')).toBeVisible()

    await page.getByRole('button', { name: 'Preview', exact: true }).click()
    const frame = page.locator('iframe[title="File preview"]')
    await expect(frame).toBeVisible()
    await expect(frame).toHaveAttribute('sandbox', '')
    await expect(frame).toHaveAttribute('src', /^blob:/)
    const preview = page.frameLocator('iframe[title="File preview"]')
    await expect(preview.getByRole('heading', { name: 'E2E preview heading' })).toBeVisible()
    await expect(preview.getByText('saved from browser')).toBeVisible()
  })
})
