# -*- coding: utf-8 -*-
"""测试小说 A 固定性校验（M0 验收）。

保证 fixture 的 ground truth 与实际正文严格对应：
每一条 GroundTruthDialogue 都能在正文指定段落中通过
dialogue.extract_spans 重新提取出来，防止索引漂移。
"""
import re

import pytest

from tests.fixtures import test_novel_a as fixture
from text_processor.dialogue import extract_spans


def _para(chapter_title: str, para_index: int) -> str:
    chapters = {c.title: c for c in fixture.CHAPTERS}
    assert chapter_title in chapters, f"章节不存在: {chapter_title}"
    paras = chapters[chapter_title].paragraphs
    assert 0 <= para_index < len(paras), (
        f"para_index 越界: {chapter_title}#{para_index} (共 {len(paras)})"
    )
    return paras[para_index]


def test_novel_structure():
    assert len(fixture.CHAPTERS) == 100
    assert fixture.CHAPTERS[0].title == "第一章 归乡"
    assert fixture.CHAPTERS[-1].title == "第一百章 故人"
    assert fixture.FULL_TEXT.startswith("第一章 归乡")
    assert fixture.FULL_TEXT.endswith("酒还温着。”")


def test_all_ground_truth_dialogues_extractable():
    for gt in fixture.GROUND_TRUTH:
        para = _para(gt.chapter, gt.para_index)
        dialogue_segs = [s for s in extract_spans(para) if s.is_dialogue]
        assert gt.span_index < len(dialogue_segs), (
            f"span_index 越界: {gt.chapter}#{gt.para_index}#{gt.span_index} "
            f"para={para!r} segs={[s.text for s in dialogue_segs]}"
        )
        assert dialogue_segs[gt.span_index].text == gt.text, (
            f"对白文本不匹配: {gt.chapter}#{gt.para_index}#{gt.span_index}\n"
            f"GT: {gt.text!r}\n实际: {dialogue_segs[gt.span_index].text!r}"
        )


def test_all_entities_mention_in_paragraph():
    for ent in fixture.ENTITIES:
        para = _para(ent.chapter, ent.para_index)
        assert ent.mention in para, (
            f"实体提及缺失: {ent.chapter}#{ent.para_index} {ent.mention!r} "
            f"para={para!r}"
        )


def test_all_character_ids_known():
    for gt in fixture.GROUND_TRUTH:
        assert gt.character_id in fixture.CHARACTERS, (
            f"未知 character_id: {gt.character_id}"
        )
        assert fixture.CHARACTERS[gt.character_id] == gt.speaker, (
            f"speaker 与注册表不一致: {gt.character_id} -> "
            f"{fixture.CHARACTERS[gt.character_id]} vs {gt.speaker}"
        )


def test_alias_table_consistent_with_entities():
    for ent in fixture.ENTITIES:
        if ent.mention in ("他", "她", "它"):
            continue
        assert fixture.ALIASES.get(ent.mention) == ent.character_id, (
            f"ALIASES 与 ENTITIES 不一致: {ent.mention!r}"
        )


def test_pronoun_not_registered_as_permanent_alias():
    for pronoun in ("他", "她", "它"):
        assert pronoun not in fixture.ALIASES


def test_scene_ranges_cover_paragraphs():
    for scene in fixture.SCENES:
        paras = _chapter_paras(scene.chapter)
        assert 0 <= scene.start_para <= scene.end_para < len(paras)


def _chapter_paras(chapter_title: str) -> list[str]:
    chapters = {c.title: c for c in fixture.CHAPTERS}
    return chapters[chapter_title].paragraphs


def test_cases_covered():
    for case_id in ("case1", "case2", "case3", "case4", "case5", "case6", "case7"):
        assert fixture.CASE_DIALOGUES.get(case_id), f"case 缺少对话 ground truth: {case_id}"
    assert fixture.CASE_SCENES.get("case6"), "case6 缺少场景 ground truth"
    assert fixture.CASE_ENTITIES.get("case5"), "case5 缺少实体 ground truth"


def test_case4_cross_chapter():
    """case4 的两句话必须落在不同章节（天然跨 Chunk 边界）。"""
    lines = [gt for gt in fixture.CASE_DIALOGUES["case4"]]
    chapters = {gt.chapter for gt in lines}
    assert len(chapters) >= 2
