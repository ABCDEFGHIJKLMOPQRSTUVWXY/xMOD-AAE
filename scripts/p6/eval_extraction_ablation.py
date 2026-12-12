# -*- coding: utf-8 -*-
"""P6-03：高级知识抽取（facts / events / relationship_updates）逐项消融。

确定性桩模型跑同一本样本，逐配置测量：
- 提示词成本：系统提示词长度（禁用项只追加指令，不重排 schema）；
- 知识产出：写入 memory_items 的 fact/event 条数与 relationships 行数；
- 去向：后续块的提示词里实际注入了多少条「事实 / 事件 / 关系」；
- 计划身份：关掉任一抽取项必须得到新的计划指纹。

真实模型的效果对照不在本脚本里做（需要满足契约的模型），见报告的「未验证项」。

用法（仓库根，不联网）::

    .venv\Scripts\python.exe scripts\p6\eval_extraction_ablation.py --json docs/reports/refactor/P6_03_EXTRACTION_ABLATION.json
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
import tempfile
import time
import uuid

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
SRC = os.path.join(REPO_ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

_SEGMENT_LINE_RE = re.compile("【对话(\\d+)】→ segment_id: (\\S+)")
_MARK_RE = re.compile("【对话(\\d+)】(.*?)【/对话】", re.S)


def _between(text: str, start: str, end: str | None) -> str:
    begin = text.index(start) + len(start)
    if end is None:
        return text[begin:]
    finish = text.find(end, begin)
    return text[begin:] if finish == -1 else text[begin:finish]

_PAYLOAD_EXTRA = {
    "relationship_updates": [
        {
            "character_a": "张三",
            "character_b": "李四",
            "relationship_type": "师徒",
            "status": "相处",
        }
    ],
    "events": ["事件：渡口在入夜后封闭"],
    "facts": ["事实：陈伯本名陈五"],
}

CONFIGS = [
    ("all_on", {}),
    ("no_facts", {"extract_facts": "off"}),
    ("no_events", {"extract_events": "off"}),
    ("no_relationships", {"extract_relationships": "off"}),
    ("all_off", {
        "extract_facts": "off",
        "extract_events": "off",
        "extract_relationships": "off",
    }),
]


from tests.fixtures.test_novel_a import GROUND_TRUTH as _GROUND_TRUTH  # noqa: E402

_GT_BY_TEXT = {g.text: g for g in _GROUND_TRUTH}


class _Stub:
    """确定性桩：对每条对白回「未知」（低置信但结构合法），并固定带三块知识。"""

    def __init__(self) -> None:
        self.system_prompt = ""
        self.user_chars: list[int] = []
        self.calls = 0

    def __enter__(self):
        import character_engine.llm_analyzer as mod

        self._original_post = mod.httpx.post
        self._original_probe = mod.LLMAnalyzer.probe_ollama
        stub = self

        def fake_post(url, json=None, headers=None, timeout=None):
            stub.calls += 1
            messages = json["messages"]
            system = ""
            user = ""
            for message in messages:
                if message["role"] == "system":
                    system = message["content"]
                elif message["role"] == "user" and "【当前分析块】" in message["content"]:
                    user = message["content"]
            if system:
                stub.system_prompt = system
            stub.user_chars.append(len(user))
            mapping: list[tuple[int, str]] = []
            for line in _between(user, "【对白清单】", None).splitlines():
                hit = _SEGMENT_LINE_RE.match(line.strip())
                if hit:
                    mapping.append((int(hit.group(1)), hit.group(2)))
            marked = _between(user, "【当前分析块】", "【后文】")
            marked_by_number = {
                int(hit.group(1)): hit.group(2) for hit in _MARK_RE.finditer(marked)
            }
            dialogues = []
            for number, seg_id in mapping:
                text = marked_by_number.get(number, "")
                gt = _GT_BY_TEXT.get(text)
                if gt is None:
                    dialogues.append(
                        {
                            "segment_id": seg_id,
                            "speaker_name": "未知",
                            "speaker_id": "",
                            "confidence": 0.1,
                            "tone": "",
                        }
                    )
                else:
                    dialogues.append(
                        {
                            "segment_id": seg_id,
                            "speaker_name": gt.speaker,
                            "speaker_id": "char_" + str(gt.character_id),
                            "confidence": 0.95,
                            "tone": "平静",
                        }
                    )
            payload = {
                "block_summary": "消融块",
                "scenes": [{"summary": "s", "location": "渡口", "time_context": "夜"}],
                "dialogues": dialogues,
                "new_characters": [],
                "character_updates": [],
                **_PAYLOAD_EXTRA,
            }
            data = {"message": {"content": json_module.dumps(payload, ensure_ascii=False)}}

            class Resp:
                def raise_for_status(self):
                    pass

                def json(self):
                    return data

            return Resp()

        mod.httpx.post = fake_post
        mod.LLMAnalyzer.probe_ollama = lambda self: True
        return stub

    def __exit__(self, *exc):
        import character_engine.llm_analyzer as mod

        mod.httpx.post = self._original_post
        mod.LLMAnalyzer.probe_ollama = self._original_probe
        return False


import json as json_module  # noqa: E402  (桩里用到)


def _run(tmp_path: str, settings: dict) -> dict:
    from character_engine.character_store import CharacterStore
    from services.analysis_service import AnalysisService
    from storage.repository import AnalysisRepository
    from tests.fixtures.test_novel_a import FULL_TEXT

    db = os.path.join(tmp_path, "ablation.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    book_id = str(uuid.uuid4())
    novel = os.path.join(tmp_path, "novel.txt")
    with open(novel, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(FULL_TEXT)
    store.add_book(book_id, "消融样本", novel)
    service = AnalysisService.build(
        store,
        repo,
        {"llm_mode": "ollama", **settings},
        chunk_target_size=600,
        chunk_min_size=300,
        chunk_max_size=1200,
    )
    with _Stub() as stub:
        started = time.perf_counter()
        service.analyze_book(book_id)
        elapsed = time.perf_counter() - started

    items = repo.get_memory_items(book_id, limit=10000)
    result = {
        "settings": settings,
        "system_prompt_chars": len(stub.system_prompt),
        "schema_fields": sorted(_schema_fields(stub.system_prompt)),
        "user_prompt_chars_median": sorted(stub.user_chars)[len(stub.user_chars) // 2]
        if stub.user_chars
        else 0,
        "llm_calls": stub.calls,
        "facts": sum(1 for row in items if row["item_type"] == "fact"),
        "events": sum(1 for row in items if row["item_type"] == "event"),
        "relationships": len(repo.get_relationships(book_id)),
        "plan_id": (repo.get_book_identity(book_id) or {}).get("current_chunk_plan_id"),
        "elapsed_sec": round(elapsed, 3),
    }
    # 知识去向：后续块提示词里实际注入了多少条（抓第 2 次的 user 内容）
    injection = _injection_counts(service, book_id)
    result.update(injection)
    repo.close()
    store.close()
    return result


def _schema_fields(prompt: str) -> set[str]:
    fields = set()
    for key in ("facts", "events", "relationship_updates"):
        if '"' + key + '"' in prompt:
            fields.add(key)
    return fields


def _injection_counts(service, book_id: str) -> dict:
    """离开 LLM 也能测的去向：把最后的 MemorySnapshot 行按前缀归类。"""
    from analysis_pipeline.memory_manager import MemoryManager
    from analysis_pipeline.models import NarrativeState
    from analysis_pipeline.retrieval import RetrievalScope
    from storage.repository import AnalysisRepository

    repo = AnalysisRepository(service.repo.db_path)
    try:
        identity = repo.get_book_identity(book_id) or {}
        chunks = service.pipeline.build_chunks(book_id)
        target = chunks[-1]
        manager = MemoryManager(repo, book_id)
        # 与真实分析同构：叙事状态 + 活跃角色都按目标块前方读，否则关系行永远
        # 注入不进来（关系只注入「涉及活跃角色」的条目）。
        state = service._load_narrative_state_before(book_id, target)
        active_characters = service._load_active_characters(book_id, state)
        snapshot = manager.retrieve(
            target,
            state,
            active_characters,
            RetrievalScope(
                book_id,
                identity.get("current_revision_id") or "",
                identity.get("current_chunk_plan_id") or "",
                target.chapter_index,
                target.sequence,
            ),
        )
        lines = snapshot.retrieved_memory
        return {
            "injected_fact_lines": sum(1 for line in lines if line.startswith("事实：")),
            "injected_event_lines": sum(1 for line in lines if line.startswith("事件：")),
            "injected_relationship_lines": sum(
                1 for line in lines if line.startswith("关系：")
            ),
            "injected_lines_total": len(lines),
        }
    finally:
        repo.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="P6-03 抽取消融")
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    os.environ["XMOD_AAE_DATA_DIR"] = tempfile.mkdtemp(prefix="xmod-p6-03-")
    results = {}
    for name, settings in CONFIGS:
        with tempfile.TemporaryDirectory(prefix="p6-03-") as tmp:
            results[name] = _run(tmp, dict(settings))

    baseline = results["all_on"]
    table = {}
    for name, data in results.items():
        table[name] = {
            "prompt_chars": data["system_prompt_chars"],
            "prompt_chars_delta": data["system_prompt_chars"] - baseline["system_prompt_chars"],
            "facts": data["facts"],
            "events": data["events"],
            "relationships": data["relationships"],
            "injected_fact_lines": data["injected_fact_lines"],
            "injected_event_lines": data["injected_event_lines"],
            "injected_relationship_lines": data["injected_relationship_lines"],
            "plan_changed": data["plan_id"] != baseline["plan_id"],
            "elapsed_sec": data["elapsed_sec"],
        }
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "llm": "确定性桩（scripts/p6/eval_extraction_ablation.py::_Stub）",
        "sample": "tests/fixtures/test_novel_a.py::FULL_TEXT（3 章）",
        "raw": results,
        "table": table,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        target = args.json if os.path.isabs(args.json) else os.path.join(REPO_ROOT, args.json)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print("[written] " + target, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
