# 测试说明（P0-02 起的隔离契约）

``powershell
cd D:\Github\xMOD-AAE
.\.venv\Scripts\python.exe -m pytest -q          # 全量
.\.venv\Scripts\python.exe -m pytest -q tests\test_p0_isolation.py
```

## 默认隔离（`tests/conftest.py` 的 autouse fixtures）

| 隔离项 | 做法 | 断言位置 |
|---|---|---|
| 数据目录 | `XMOD_AAE_DATA_DIR` 指向 `tmp_path/app-data`；`books/cache/store.db/secrets.json` 全部落在这里 | `test_app_data_dir_points_into_tmp` |
| 文件密钥 | `secret_store._secret_path` 指向 `tmp_path/secrets.json`，不写 `%APPDATA%/xMOD-AAE` | `test_secret_store_never_reaches_system_credential_store` |
| 系统凭据库 | `secret_store.keyring` 替换为内存 `FakeKeyring` | 同上 |
| 外网 | 非 loopback 的 `socket.connect`/`create_connection` 抛 `RuntimeError`，尝试目标被记录 | `test_external_network_is_blocked` |

产品侧注入点是 `src/config.py` 的 `DATA_DIR_ENV`（`XMOD_AAE_DATA_DIR`）：
设置后所有数据路径改到该根目录。手动隔离启动示例：

```powershell
$env:XMOD_AAE_DATA_DIR = "$env:TEMP\xmod-aae-try"
.\.venv\Scripts\python.exe -m src.server.run --no-browser --port 8765
```

## 确定性替身（`tests/fixtures/doubles.py`）

- `FakeLLM`：按队列返回固定文本，默认空分析 JSON；可注入 `delay`、`error`、`cancel_event`；`install(monkeypatch)` 替换 `LLMCharacterAnalyzer._call_llm`。
- `FakeTTSDriver`：写真实可播放 WAV（16 kHz 单声道 16-bit）；`fail_times`/`fail_forever` 模拟软失败，`raise_on_error` 模拟引擎异常，`cancel_event` 模拟取消。
- `FakeKeyring`：内存凭据库，记录 get/set/delete 调用。
- `wav_bytes()`：直接生成 WAV 字节，供需要内存音频的用例。

## 语料（`tests/fixtures/corpus.py`）

`GBK_SAFE`（GBK 可编码正文）、`SHORT_DIALOGUE`（短对白）、`REPEATED_SENTENCES`（重复句）、
`EMOJI_LINES`（emoji 与括号插入语）、`IDENTITY_REVEAL`（后文具名）、
`synthetic_novel()`（默认百万字分章样本，session 级 fixture `large_novel_text`）。

## 仍然需要真实凭据的部分

真实 LLM / Edge TTS / MiMo TTS 的冒烟不在默认套件内：默认套件禁止外网，缺凭据时
按「未执行」记录，不用替身结果冒充真实调用。
