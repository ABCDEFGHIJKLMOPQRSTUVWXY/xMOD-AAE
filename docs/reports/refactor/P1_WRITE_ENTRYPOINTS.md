# P1-01 存储写入口清单

> 生成：2026-11-22。范围：@src/@ 下所有写 SQL。核对命令：
> @grep -rn "INSERT INTO|UPDATE |DELETE FROM" src --include=*.py@

## 0. 结论

- 写 SQL **只出现在两个模块**：@src/storage/repository.py@（24 个方法）、
  @src/character_engine/character_store.py@（8 个方法）。@src/storage/migrations.py@ 只有 DDL。
- 本轮（P1-01）之后，**所有**写方法都走同一个提交入口 @self._commit(conn)@：
  没有打开 @transaction()@ 时立即提交（旧行为），打开后交给最外层事务统一提交。
- 所有写失败都抛 @RepositoryWriteError@，查询失败抛 @RepositoryQueryError@；
  不再有「打印一行然后返回空列表」。

## 1. 基础设施（本轮新增）

| 文件 | 作用 |
|---|---|
| @src/storage/connection.py@ | @configure()@ 统一 pragma（WAL / foreign_keys / busy_timeout）；@Database@ 按线程分配连接；@get_database(path)@ 按库文件共享；@TransactionalStorage@ 提供 @transaction()@ / @_commit()@ / @_rollback()@ |
| @src/storage/errors.py@ | @StorageError@ / @RepositoryQueryError@ / @RepositoryWriteError@ |

事务语义：连接工作在 @isolation_level=None@（自动提交），@transaction()@ 内部执行
@BEGIN IMMEDIATE@，嵌套用 @SAVEPOINT@。事务深度记在共享 @Database@ 的线程本地存储上，
所以同一个 @store.db@ 上的 CharacterStore 与 AnalysisRepository 处在同一事务里。

## 2. AnalysisRepository 写入口

| 方法 | 写入表 | 事务参与 | 失败 |
|---|---|---|---|
| @sync_book_structure@ | chapters / segments / scenes / scene_characters | 是 | RepositoryWriteError |
| @update_segment_attribution@ | segments | 是 | RepositoryWriteError |
| @get_or_create_character@ | characters | 是 | RepositoryWriteError |
| @update_character@ | characters | 是 | RepositoryWriteError |
| @add_alias@ | character_aliases | 是 | RepositoryWriteError |
| @save_scene@ | scenes | 是 | RepositoryWriteError |
| @replace_scene_characters@ | scene_characters | 是 | RepositoryWriteError |
| @link_scene_characters@ | scene_characters | 是 | RepositoryWriteError |
| @clear_scene_characters_for_range@ | scene_characters | 是 | RepositoryWriteError |
| @save_narrative_state@ | narrative_states | 是 | RepositoryWriteError |
| @save_analysis_result@ | analysis_results | 是 | RepositoryWriteError |
| @clear_analysis_result@ | analysis_results | 是 | RepositoryWriteError |
| @clear_processing_history@ | processing_history | 是 | RepositoryWriteError |
| @clear_narrative_state@ | narrative_states | 是 | RepositoryWriteError |
| @clear_segment_attribution_for_range@ | segments | 是 | RepositoryWriteError |
| @clear_scenes_for_range@ | scenes | 是 | RepositoryWriteError |
| @start_stage@ | processing_history | 是 | RepositoryWriteError（原为返回 -1） |
| @finish_stage@ | processing_history | 是 | RepositoryWriteError |
| @upsert_character_state@ | character_states | 是 | RepositoryWriteError |
| @save_relationship@ | relationships | 是 | RepositoryWriteError |
| @upsert_memory_item@ | memory_items | 是 | RepositoryWriteError |
| @create_analysis_version@ | analysis_versions | 是 | RepositoryWriteError |
| @set_version_status@ | analysis_versions | 是 | RepositoryWriteError |
| @set_book_current_version@ | books | 是 | RepositoryWriteError |

## 3. CharacterStore 写入口

| 方法 | 写入表 | 事务参与 | 失败 |
|---|---|---|---|
| @save_characters@ | characters | 是 | RepositoryWriteError |
| @upsert_character_profile@ | characters | 是 | RepositoryWriteError |
| @update_character_voice@ | characters | 是 | RepositoryWriteError |
| @save_voice_map@ | voice_map | 是 | RepositoryWriteError |
| @set_setting@ | settings（密钥走 keyring/secrets.json） | 是 | RepositoryWriteError |
| @add_book@ | books | 是 | RepositoryWriteError |
| @delete_book@ | books / characters / voice_map（级联） | 是 | RepositoryWriteError |
| @update_position@ | books | 是 | RepositoryWriteError |

## 4. 遗留提交点（临时，不是终态）

以下行为**在 P1-01 之后仍然存在**，都属于「过渡包装」，由 P1-06 / P1-07 收敛：

1. 没有事务包裹时，每个写方法自行提交——300+ 处调用点因此仍然拿到旧语义。
2. @scripts/repair_attribution.py@ 等脚本直接调用仓储方法，不走事务。
3. @analysis_jobs.py@ 在后台线程里逐块调用写方法，一次分析会产生多次独立提交
   （P1-06 要改成「一块一个事务」）。
4. DDL（@init_db@、@migrate@、@_ensure_column@）不进事务：SQLite 的 DDL 与
   @executescript@ 会隐式提交，迁移脚本必须保持幂等（已有 P0-04 的中断演练覆盖）。

## 5. 与后续任务的接口

| 任务 | 需要在这个清单上做的改动 |
|---|---|
| P1-02 | 新增 @text_revisions@ / @analysis_attempts@ / @effective_chunk_results@ / @analysis_jobs@ 表与其写方法；旧行登记 legacy 修订 |
| P1-06 | 把 @save_analysis_result@ + @update_segment_attribution@ + @save_narrative_state@ + @upsert_character_state@ + @save_relationship@ + @set_book_current_version@ 合成一个 @publish_chunk()@，整块只开一个事务 |
| P1-07 | 删除 @clear_analysis_result@ 先行清理路径与旧的「分析中写入」调用，旧入口全部改调发布服务 |

## 6. 「网络请求不占写事务」的现状

- LLM / TTS 调用点（`analysis_pipeline/pipeline.py`、`analyzer.py`、`tts_engine/*`）
  都在 `transaction()` 之外；写库由各仓储方法自己的 `@atomic` 事务包裹，事务区间里
  只有 SQL。
- 目前**没有**自动化断言来固定这一点。P1-06 在发布接口上补一条：事务区间的时间戳
  必须包不住任何外部调用（用替身记录调用时刻与 `in_transaction()` 状态）。
