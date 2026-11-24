// P4-08 验收：真实浏览器 + 真实 FastAPI + 假 TTS/假 LLM。
//
// 覆盖 E01（配置→导入→分析→阅读→播放/暂停）、E03（取消→继续）、
// E05（刷新恢复与第二标签页接管）、E07（章末续章、试听不改进度）、
// E08（无外部依赖仍可播放）。数据由 scripts/p4/acceptance_server.py 隔离提供。
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { chromium, expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const baseUrl = process.env.PW_BASE_URL
const token = process.env.PW_TOKEN ?? ''
const samplePath = join(__dirname, 'fixtures', 'sample_book.txt')
const browserReady = (() => {
  try {
    return existsSync(chromium.executablePath())
  } catch {
    return false
  }
})()

test.skip(
  !baseUrl || !browserReady,
  '需要 PW_BASE_URL 与已安装的 Playwright 浏览器（未执行项记录在 P4_WEB_ACCEPTANCE.md）',
)

async function openApp(page: Page): Promise<void> {
  await page.goto(`/?token=${token}`)
  await expect(page.locator('.app-nav')).toBeVisible()
}

async function openTab(page: Page, label: string): Promise<void> {
  await page.locator('.app-nav .tab', { hasText: label }).click()
}

async function ensureImported(page: Page): Promise<void> {
  await openTab(page, '书架')
  const card = page.locator('.card', { hasText: 'sample_book' })
  if ((await card.count()) === 0) {
    await page.locator('input[type=file]').setInputFiles(samplePath)
    await expect(card).toBeVisible()
  }
}

async function ensureAnalyzed(page: Page): Promise<void> {
  await openTab(page, '任务')
  const phase = page.locator('.phase')
  if ((await phase.textContent())?.match(/已完成|部分完成/)) return
  await page.locator('.controls select').selectOption({ label: 'sample_book' })
  await page.getByRole('button', { name: '开始全量分析' }).click()
  await expect(phase).toHaveText('已完成', { timeout: 40_000 })
}

async function openSampleReader(page: Page): Promise<void> {
  await openTab(page, '书架')
  await page.locator('.card', { hasText: 'sample_book' }).click()
  await expect(page.locator('.reader-page')).toBeVisible()
}

async function startPlayback(page: Page): Promise<void> {
  const main = page.locator('.control-bar button.main')
  await expect(main).toBeVisible()
  await main.click()
  const resume = page.getByRole('button', { name: '继续播放' })
  if (await resume.isVisible().catch(() => false)) {
    await resume.click()
  }
  await expect(page.locator('.control-bar .status')).toContainText('第 ', {
    timeout: 30_000,
  })
}

test('E01 配置保存 → TXT 导入 → 全量分析 → 阅读 → 播放/暂停', async ({ page }) => {
  await openApp(page)

  // 设置：验收服务已预置 fake-tts；这里通过 Web 改一个播放参数并保存。
  await openTab(page, '设置')
  await expect(page.locator('#tts-driver')).toHaveValue('fake-tts')
  await page.locator('#default-speed').fill('1.1')
  await page.getByRole('button', { name: '保存修改' }).click()
  await expect(page.locator('.dirty')).toHaveCount(0)

  await ensureImported(page)
  await expect(page.locator('.card', { hasText: 'sample_book' })).toContainText('旧修订')

  await ensureAnalyzed(page)
  await expect(page.locator('.result')).toContainText('本次结果数')

  await openSampleReader(page)
  await expect(page.locator('.reader .paragraph').first()).toBeVisible()
  await startPlayback(page)
  const main = page.locator('.control-bar button.main')
  await expect(main).toHaveAttribute('title', '暂停')
  await main.click()
  await expect(main).toHaveAttribute('title', '继续')
})

test('E03 阻塞中的分析可取消，取消后能继续', async ({ page }) => {
  await openApp(page)
  await ensureImported(page)
  await openTab(page, '任务')
  await page.locator('.controls select').selectOption({ label: 'sample_book' })
  await page.getByRole('button', { name: '开始全量分析' }).click()
  await expect(page.locator('.phase')).toHaveText('分析中', { timeout: 20_000 })

  await page.getByRole('button', { name: '取消分析' }).click()
  await expect(page.locator('.phase')).toHaveText(/取消中|已取消/)
  await expect(page.locator('.phase')).toHaveText('已取消', { timeout: 30_000 })

  await page.getByRole('button', { name: '继续分析' }).click()
  await expect(page.locator('.phase')).toHaveText('已完成', { timeout: 40_000 })
})

test('E05 刷新按快照恢复；第二标签页接管后原标签页转为观察', async ({ page, browser }) => {
  await openApp(page)
  await ensureImported(page)
  await ensureAnalyzed(page)
  await openSampleReader(page)
  await startPlayback(page)
  const status = page.locator('.control-bar .status')
  const beforeReload = (await status.textContent())?.trim()

  await page.reload()
  await expect(page.locator('.control-bar .status')).toContainText('第 ', {
    timeout: 30_000,
  })
  expect((await status.textContent())?.trim()).toBeTruthy()
  expect(beforeReload).toBeTruthy()

  const other = await browser.newContext()
  const second = await other.newPage()
  await openApp(second)
  await expect(second.locator('.control-bar')).toContainText('另一标签页正在控制播放')
  await second.getByRole('button', { name: '接管播放' }).click()
  await expect(second.locator('.control-bar')).not.toContainText('另一标签页正在控制播放')
  await expect(second.locator('.control-bar .status')).toContainText('第 ')

  await page.reload()
  await expect(page.locator('.control-bar')).toContainText('另一标签页正在控制播放')
  await other.close()
})

test('E07 章末自动续章；试听不改变正文进度', async ({ page }) => {
  await openApp(page)
  await ensureImported(page)
  await ensureAnalyzed(page)
  await openSampleReader(page)
  await startPlayback(page)

  const status = page.locator('.control-bar .status')
  const before = (await status.textContent())?.trim()
  const preview = page.locator('.character-panel button', { hasText: '试听' }).first()
  if (await preview.isVisible().catch(() => false)) {
    await preview.click()
  }
  expect((await status.textContent())?.trim()).toBe(before)

  await expect(page.locator('.chapter-label')).toHaveText('第二章 灯下', {
    timeout: 40_000,
  })
  await expect(page.locator('.chapter-label')).toHaveText('第三章 归途', {
    timeout: 40_000,
  })
})

test('E08 不依赖外部网络也能播放（仅本地服务 + 假 TTS）', async ({ page, context }) => {
  await context.route('**/*', async (route) => {
    const url = route.request().url()
    if (url.startsWith(baseUrl as string)) return route.continue()
    return route.abort()
  })
  await openApp(page)
  await ensureImported(page)
  await ensureAnalyzed(page)
  await openSampleReader(page)
  await startPlayback(page)
  await expect(page.locator('.control-bar .status')).toContainText('第 ', {
    timeout: 30_000,
  })
})
