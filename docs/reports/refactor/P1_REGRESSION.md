# P1 迁移与回归报告（P1-05 ~ P1-07）

> 生成：2026-11-22。环境：Windows 10 / Python 3.11.4。本文只记录本轮实测到的
> 结果与命令；未执行项单列在 §6。

## 1. 结论

| 目标 | 结果 | 证据 |
|---|---|---|
| 单块原子发布 | 通过：一次事务内完成基线复核 + attempt + 投影 + 有效指针 | @tests/test_publish_atomic.py@ |
| 取消已确认后不发布 | 通过：事务内比对 @cancel_seq@，返回 stale 且零写入 | 同上 |
| 迟到结果不覆盖人工 | 通过：@manual_revision@ 基线 + 事务内再查 @speaker_source='manual'@ | 同上 |
| low_confidence 安全投影 | 通过：不建角色、不写关系/记忆；归属留空 | 同上 |
| 重分析失败仍可读旧结果 | 通过：不再「先清后算」，清派生行搬进发布事务 | @tests/test_publish_entrypoints.py@ |
| 只有一套发布入口 | 通过：源码扫描断言除仓储层外无人直写段级归属 | 同上 |

## 2. 发布事务的固定顺序（storage/publishing.py）

```text
BEGIN IMMEDIATE
  复核基线：任务状态 / cancel_seq / manual_revision / 当前修订与切块计划
  → 写阶段记录（processing_history，失败也留痕）
  → 追加 attempt（候选原文 + 结论）
  → 校验未通过：提交 attempt，返回 validation_failed，不动有效指针
  → 清本块派生行（scenes / scene_characters / narrative_states）
  → 写投影（归属 / 场景 / analysis_results 追加 / 叙事状态）
  → 有效结果指针指向本 attempt
COMMIT
```

任何一步抛异常 → 整体回滚并向上抛；不存在「写了一半」。

## 3. 读取语义的两处调整

1. @analysis_results@ 不再「先清后写」，改为**按版本追加**；读取统一取最新一条
   （@get_analysis_result@ 加 @ORDER BY id DESC LIMIT 1@）。这样版本对比
   （@test_compare_versions_diff@）重新成立，也满足「历史 attempt 保留」。
2. 校验失败的候选不再写 @analysis_results@：只留 attempt + 阶段记录。旧的
   「failed 也写一行」会让 failed 结果混进有效投影。

## 4. 任务与取消（P1-05 回顾）

- 状态机在库里：queued → running → completed / partial / failed；
  cancelling → cancelled；进程异常后的非终态标 interrupted。
- 取消只写 cancelling + 递增 cancel_seq，线程真正退出才落 cancelled 并释放槽。
- 事件带 jobId；@state@ 保持旧语义，完整生命周期在 @phase@。

## 5. 本轮顺带修掉的缺陷

| 缺陷 | 影响 | 修法 |
|---|---|---|
| 共享 Database 上 @close()@ 关掉别的线程正在事务中的连接 | 文件锁不释放，后续写入永久 @database is locked@；服务端测试 35 s | @close()@ 只关当前线程，跨线程清理走 @close_all()@ |
| @get_analysis_result@ 无排序 | 追加历史后读到任意一条 | 取最新（@ORDER BY id DESC@） |
| 取消是控制面写入却会因锁直接 500 | 用户点取消拿到错误 | 对短暂 @locked@ 做有限重试 |

## 6. 未执行项

| 项 | 原因 | 门槛 |
|---|---|---|
| 真实 LLM 上的 P1 联动（云端超时、取消 race） | 需要真实凭据与外网 | 有 key 时跑一轮全量 + 中途取消，核对 attempts 与 effective 指针 |
| 真实用户库的 P1 升级 | 属真实数据，迁移脚本默认不碰 | 迁移前用 @backup_db.py@ 留回执，再在副本上演练 |
| 前端「取消中」交互 | 目前只透传 @phase@ / @cancelling@ 字段 | P4-01 页面联调时补齐按钮态 |

## 7. 复现命令

```powershell
cd D:\Github\xMOD-AAE
.venv\Scripts\python.exe -m pytest -q tests\test_publish_atomic.py tests\test_publish_entrypoints.py
.venv\Scripts\python.exe -m pytest -q                       # 全量
```
