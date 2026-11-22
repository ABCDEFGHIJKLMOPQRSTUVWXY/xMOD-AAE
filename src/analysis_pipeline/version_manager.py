# -*- coding: utf-8 -*-
"""Analysis Version（参考文档 §26）。

每次全量（重）分析 = 新建版本，记录 model/prompt_version/analyzer_version/
created_at/status，并关联 books.current_analysis_version_id；
所有 analysis_results 关联 version_id，可跨版本比较结果（调试 Prompt）。
"""
from __future__ import annotations

import json

from analysis_pipeline.analyzer import ANALYZER_VERSION, PROMPT_VERSION
from storage.repository import AnalysisRepository


class VersionManager:
    def __init__(self, repo: AnalysisRepository, book_id: str):
        self.repo = repo
        self.book_id = book_id

    def create(
        self,
        model_name: str = "",
        prompt_version: str = PROMPT_VERSION,
        analyzer_version: str = ANALYZER_VERSION,
        version_name: str = "",
    ) -> int:
        """创建新版本并设为当前版本，返回 version_id。"""
        if not version_name:
            count = len(self.repo.get_analysis_versions(self.book_id))
            version_name = f"分析 v{count + 1}"
        version_id = self.repo.create_analysis_version(
            self.book_id,
            version_name,
            model_name=model_name,
            prompt_version=prompt_version,
            analyzer_version=analyzer_version,
        )
        self.repo.set_book_current_version(self.book_id, version_id)
        return version_id

    def finish(self, version_id: int, status: str = "done"):
        self.repo.set_version_status(version_id, status)

    def get_current(self) -> dict | None:
        return self.repo.get_book_current_version(self.book_id)

    def list_versions(self) -> list[dict]:
        return self.repo.get_analysis_versions(self.book_id)

    # ── 跨版本比较（供 Prompt 调试）───────────────────────────────
    def compare(self, version_a: int, version_b: int) -> dict:
        """按 chunk 比较两个版本的说话人归属差异。

        Returns:
            {chunk_id: {segment_id: (speaker_a, speaker_b)}}，仅含变化项。
        """
        def dialogues_by_chunk(version_id: int) -> dict[str, dict]:
            result: dict[str, dict] = {}
            rows = self.repo.get_analysis_results_by_version(
                self.book_id, version_id
            )
            for row in rows:
                try:
                    payload = json.loads(row["result_json"] or "{}")
                except json.JSONDecodeError:
                    payload = {}
                dialogues = {
                    d.get("segment_id", ""): d.get("speaker_name", "")
                    for d in payload.get("dialogues", []) or []
                    if d.get("segment_id")
                }
                result[row["chunk_id"]] = dialogues
            return result

        by_a = dialogues_by_chunk(version_a)
        by_b = dialogues_by_chunk(version_b)
        diff: dict[str, dict] = {}
        for chunk_id, dialogues_a in by_a.items():
            dialogues_b = by_b.get(chunk_id)
            if dialogues_b is None:
                continue
            changed = {
                seg: (name_a, dialogues_b.get(seg, ""))
                for seg, name_a in dialogues_a.items()
                if seg in dialogues_b and name_a != dialogues_b[seg]
            }
            if changed:
                diff[chunk_id] = changed
        return diff
