import { defineConfig, devices } from '@playwright/test'

// 真实浏览器冒烟（P4-01 引入，P4-08 执行）：三条主路径 播放/暂停/切章。
//
// 不在 Web 单测里冒充浏览器验证：需要真实 FastAPI 服务 + token。
//   PW_BASE_URL=http://127.0.0.1:8765 PW_TOKEN=... npm run test:e2e
// 未提供地址或未安装浏览器时，用例自行 skip 并报告「未执行」。
export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  fullyParallel: false,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: process.env.PW_BASE_URL ?? 'http://127.0.0.1:8765',
    trace: 'retain-on-failure',
    launchOptions: {
      // 验收用确定性起播：真实浏览器里仍走完整 Audio/ACK 链路。
      args: ['--autoplay-policy=no-user-gesture-required'],
    },
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
})
