import { existsSync, mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, devices } from '@playwright/test'

const frontendDir = path.dirname(fileURLToPath(import.meta.url))
const runtimeDir = path.resolve(frontendDir, '../runtime')
const distDir = path.resolve(frontendDir, 'dist')
const venvPython = path.join(runtimeDir, '.venv', 'bin', 'python')
const python =
  process.env.NEXUS_E2E_PYTHON ||
  (existsSync(venvPython) ? venvPython : process.platform === 'win32' ? 'python' : 'python3')
const port = Number(process.env.NEXUS_E2E_PORT || 8799)
const baseURL = `http://127.0.0.1:${port}`
const dataRoot = mkdtempSync(path.join(tmpdir(), 'nexus-e2e-'))

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.spec.ts',
  outputDir: './test-results',
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['line'], ['html', { open: 'never' }]] : [['list']],
  timeout: 30_000,
  expect: { timeout: 10_000 },
  use: {
    baseURL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: `"${python}" -m uvicorn app.main:app --host 127.0.0.1 --port ${port}`,
    cwd: runtimeDir,
    url: `${baseURL}/api/v1/health`,
    reuseExistingServer: false,
    timeout: 120_000,
    env: {
      ...(process.env as Record<string, string>),
      NEXUS_DATA_DIR: path.join(dataRoot, 'data'),
      NEXUS_WORKSPACE_ROOT: path.join(dataRoot, 'projects'),
      NEXUS_FRONTEND_DIST: distDir,
    },
  },
})
