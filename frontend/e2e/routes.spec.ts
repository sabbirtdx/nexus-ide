import { test, expect } from '@playwright/test'

const routes: Array<[string, string | RegExp]> = [
  ['', /Build something/],
  ['/search', 'Search Chats'],
  ['/history', 'Chat History'],
  ['/projects', 'Projects'],
  ['/agents', 'AI Agents'],
  ['/workflows', 'Workflows'],
  ['/workspace', 'Code Workspace'],
  ['/diff', 'Diff Files'],
  ['/terminal', 'Terminal'],
  ['/models', 'AI APIs & Models'],
  ['/connections', 'Connections'],
  ['/tools', 'Tools & MCP Servers'],
  ['/marketplace', 'Marketplace'],
  ['/router', 'Model Router'],
  ['/tasks', 'Task History'],
  ['/usage', 'Usage & Budget'],
  ['/memory', 'Memory & Knowledge'],
  ['/security', 'Security Center'],
  ['/settings', 'Settings'],
  ['/help', 'Help & Documentation'],
]

test.describe('Every top-level route renders against the real single-port runtime', () => {
  for (const [path, heading] of routes) {
    test(`${path || '/'} renders its page heading without runtime errors`, async ({ page }) => {
      const pageErrors: string[] = []
      page.on('pageerror', error => pageErrors.push(error.message))

      const response = await page.goto(path || '/')
      expect(response?.status()).toBe(200)

      await expect(page.getByRole('heading', { level: 1, name: heading }).first()).toBeVisible()
      await expect(page.getByRole('complementary', { name: 'Main navigation' })).toBeAttached()
      expect(pageErrors, pageErrors.join('\n')).toEqual([])
    })
  }
})
