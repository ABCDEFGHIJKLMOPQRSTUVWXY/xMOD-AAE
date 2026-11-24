# 浏览器回归（Playwright）

P4-01 引入、P4-08 执行的验收路径；只用真实服务与真实浏览器，不用单测代替。

## 前置

1. 安装浏览器：`npx playwright install chromium`；
2. 启动隔离验收服务（假 TTS 写可播放 WAV，假 LLM 可取消/可推进）：

```powershell
.\.venv\Scripts\python.exe scripts/p4/acceptance_server.py --port 8767 --token p4accept --fake-tts --fake-llm-delay 0.3
```

## 运行

```powershell
cd web
$env:PW_BASE_URL = "http://127.0.0.1:8767"
$env:PW_TOKEN = "p4accept"
npm run test:e2e
```

- `smoke.spec.ts`：书架→阅读→播放/暂停→切章（P4-01 的冒烟骨架）。
- `acceptance.spec.ts`：P4-08 的 E01/E03/E05/E07/E08 场景（见 `docs/reports/refactor/P4_WEB_ACCEPTANCE.md`）。

未设置 `PW_BASE_URL` 或缺少浏览器内核时，用例整组 skip，报告里记为「未执行」。
真实 Edge/MiMo/云端与真实 LLM 单独冒烟，不混入本套件。
