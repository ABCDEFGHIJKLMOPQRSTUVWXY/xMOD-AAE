# 浏览器冒烟（Playwright）

属于 P4-01 引入、P4-08 执行的验收路径；只用真实服务与真实浏览器，不用单测代替。

## 前置

1. 后端可访问（默认 `http://127.0.0.1:8765`），并提供一次性 token；
2. 安装浏览器：`npx playwright install chromium`。

## 运行

```powershell
cd web
$env:PW_BASE_URL = "http://127.0.0.1:8765"
$env:PW_TOKEN = "<启动时打印的一次性 token>"
npm run test:e2e
```

未设置 `PW_BASE_URL` 或缺少浏览器内核时，用例整组 skip，报告里记为「未执行」。
