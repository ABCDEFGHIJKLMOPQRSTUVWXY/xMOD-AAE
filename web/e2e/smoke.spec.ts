// 真实浏览器冒烟（P4-01 引入）：书架 → 阅读 → 播放/暂停 → 切章。
//
// 运行前置：
//   1. 后端与前端产物已就绪（默认 127.0.0.1:8765，token 由 PW_TOKEN 提供）；
//   2. 已安装 Playwright 浏览器（npx playwright install chromium）。
// 缺任一条时整组 skip（记录为「未执行」，不以单测冒充浏览器结果）。
import { existsSync } from 'node:fs'
import { chromium, expect, test } from '@playwright/test'

const baseUrl = process.env.PW_BASE_URL
const token = process.env.PW_TOKEN ?? ''
const browserReady = (() => {
  try {
    return existsSync(chromium.executablePath())
  } catch {
    return false
  }
})()

test.skip(
  !baseUrl || !browserReady,
  '需要 PW_BASE_URL 与已安装的 Playwright 浏览器；本轮记为未执行',
)

test('书架 → 阅读 → 播放/暂停 → 切章', async ({ page }) => {
  const url = new URL(baseUrl as string)
  if (token) url.searchParams.set('token', token)
  await page.goto(url.toString())

  // 书架：至少有一本书，点击进入阅读。
  const shelf = page.locator('.bookshelf')
  await expect(shelf).toBeVisible()
  const firstBook = page.locator('.bookshelf .card').first()
  await expect(firstBook).toBeVisible()
  await firstBook.click()

  // 阅读页：章节目录与正文可见。
  await expect(page.locator('.reader-page')).toBeVisible()
  await expect(page.locator('.reader .paragraph').first()).toBeVisible()

  // 播放：控制条出现播放/暂停状态变化（真实 Audio + 服务端 SSE）。
  const playButton = page.locator('.control-bar button.main')
  await playButton.click()
  await expect(page.locator('.control-bar .status')).not.toHaveText('就绪')

  // 暂停。
  await playButton.click()

  // 切章：单击章节并确认标题变化。
  const chapters = page.locator('.chapter-list li')
  if ((await chapters.count()) > 1) {
    const titleBefore = await page.locator('.reader .chapter-title').innerText()
    await chapters.nth(1).click()
    await expect(page.locator('.reader .chapter-title')).not.toHaveText(titleBefore)
  }
})
