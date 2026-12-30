import { defineConfig, devices } from '@playwright/test'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

/** The real app on a fresh demo database in a temporary folder. Nothing of the person running the tests is touched. */
const PORT = 8151, dir = process.env.E2E_DIR ??= mkdtempSync(join(tmpdir(), 'gmi-e2e-'))
export default defineConfig({
  testDir: 'e2e', workers: 1, timeout: 60_000, expect: { timeout: 15_000 }, forbidOnly: !!process.env.CI, reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: { baseURL: `http://127.0.0.1:${PORT}`, trace: 'retain-on-failure', launchOptions: process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {} },
  projects: [{ name: 'desktop', testIgnore: /plan\.spec/, use: { ...devices['Desktop Chrome'], viewport: { width: 1366, height: 768 } } }, { name: 'phone', testMatch: /(home|pages|public|tour)\.spec/, use: { ...devices['Pixel 7'], viewport: { width: 390, height: 844 } } },
    { name: 'planning', testMatch: /plan\.spec/, use: { ...devices['Desktop Chrome'], viewport: { width: 1366, height: 768 } } }],      // last, because it adds set-up and results that the others expect to be empty
  webServer: {
    command: `${process.env.PYTHON ?? 'python'} -m uvicorn app.main:app --port ${PORT}`, cwd: '../backend', url: `http://127.0.0.1:${PORT}/api/health/ready`, timeout: 120_000, reuseExistingServer: false,
    env: { ENVIRONMENT: 'development', DATABASE_URL: `sqlite:///${dir}/e2e.db`, UPLOAD_DIR: `${dir}/uploads`, BACKUP_DIR: `${dir}/backups`, BACKUP_KEEP: '0', AUTO_CREATE_TABLES: 'true', AUTO_SEED_DEMO: 'true', AUTOMATION_WORKER: 'true', LLM_PROVIDER: '', ADMIN_TOKEN: '', SMTP_HOST: '', STATIC_DIR: '../frontend/dist', LOG_LEVEL: 'WARNING' },
  },
})
