# -*- coding: utf-8 -*-
"""分析质量指标计算器（参考文档 §30）。

纯函数：输入 (预测, ground truth) 结构，输出 [0, 1] 区间指标。
预测/ground truth 记录既可以是对应 dataclass（Duck-typed），
也可以是等键字典，由 _norm() 统一归一化。

匹配键为 (chapter, para_index, span_index)，与 tests/fixtures/test_novel_a.py
的 GroundTruthDialogue 保持一致。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

UNKNOWN_SPEAKERS = {"", "未知", "unknown", "none", "narrator"}
UNKNOWN_CHARACTERS = {"", "未知", "unknown", "none", "unresolved"}


@dataclass
class DialoguePrediction:
    chapter: str
    para_index: int
    span_index: int
    text: str = ""
    speaker: str | None = None
    character_id: str | None = None
    scene: str | None = None
    confidence: float = 0.0
    validation_passed: bool = True


def _key(rec: Any) -> tuple[str, int, int]:
    return (str(rec.chapter), int(rec.para_index), int(rec.span_index))


def _norm(record: Any) -> DialoguePrediction:
    if isinstance(record, DialoguePrediction):
        return record
    if isinstance(record, dict):
        return DialoguePrediction(
            chapter=str(record.get("chapter", "")),
            para_index=int(record.get("para_index", -1)),
            span_index=int(record.get("span_index", -1)),
            text=str(record.get("text", "")),
            speaker=record.get("speaker"),
            character_id=record.get("character_id"),
            scene=record.get("scene"),
            confidence=float(record.get("confidence", 0.0)),
            validation_passed=bool(record.get("validation_passed", True)),
        )
    raise TypeError(f"unsupported prediction record: {type(record)!r}")


def _is_unknown_speaker(speaker: Any) -> bool:
    return speaker is None or str(speaker).strip().lower() in UNKNOWN_SPEAKERS


def _is_unknown_character(character_id: Any) -> bool:
    return (
        character_id is None
        or str(character_id).strip().lower() in UNKNOWN_CHARACTERS
    )


def match_predictions(
    predictions: Iterable[Any],
    ground_truth: Iterable[Any],
) -> dict[tuple[str, int, int], tuple[DialoguePrediction, Any]]:
    """按 (chapter, para_index, span_index) 匹配预测与 ground truth。"""
    gt_by_key = {_key(gt): gt for gt in ground_truth}
    matched: dict[tuple[str, int, int], tuple[DialoguePrediction, Any]] = {}
    for pred in predictions:
        pred = _norm(pred)
        key = _key(pred)
        if key in gt_by_key:
            matched[key] = (pred, gt_by_key[key])
    return matched


def speaker_accuracy(predictions: Iterable[Any], ground_truth: Iterable[Any]) -> float:
    """正确 Speaker / 总测试 Dialogue（未知说话人计为错误）。"""
    matched = match_predictions(predictions, ground_truth)
    if not matched:
        return 0.0
    correct = sum(
        1
        for pred, gt in matched.values()
        if not _is_unknown_speaker(pred.speaker)
        and str(pred.speaker).strip() == str(gt.speaker).strip()
    )
    return correct / len(matched)


def character_resolution_accuracy(
    predictions: Iterable[Any], ground_truth: Iterable[Any]
) -> float:
    """正确 Character ID / 总测试 Dialogue。"""
    matched = match_predictions(predictions, ground_truth)
    if not matched:
        return 0.0
    correct = sum(
        1
        for pred, gt in matched.values()
        if not _is_unknown_character(pred.character_id)
        and str(pred.character_id).strip() == str(gt.character_id).strip()
    )
    return correct / len(matched)


def dialogue_coverage(predictions: Iterable[Any], ground_truth: Iterable[Any]) -> float:
    """被预测覆盖的 ground truth 对白占比（Recall）。"""
    gt_list = list(ground_truth)
    if not gt_list:
        return 0.0
    matched = match_predictions(predictions, gt_list)
    return len(matched) / len(gt_list)


def unknown_speaker_rate(predictions: Iterable[Any]) -> float:
    """无法识别 Speaker 的预测占比。"""
    preds = [_norm(p) for p in predictions]
    if not preds:
        return 0.0
    return sum(1 for p in preds if _is_unknown_speaker(p.speaker)) / len(preds)


def unknown_character_rate(predictions: Iterable[Any]) -> float:
    """无法解析 character_id（unresolved）的预测占比。"""
    preds = [_norm(p) for p in predictions]
    if not preds:
        return 0.0
    return sum(1 for p in preds if _is_unknown_character(p.character_id)) / len(preds)


def scene_accuracy(predictions: Iterable[Any], ground_truth: Iterable[Any]) -> float:
    """场景归属正确的对白占比。"""
    matched = match_predictions(predictions, ground_truth)
    if not matched:
        return 0.0
    correct = sum(
        1
        for pred, gt in matched.values()
        if pred.scene is not None and str(pred.scene).strip() == str(gt.scene).strip()
    )
    return correct / len(matched)


def validation_failure_rate(predictions: Iterable[Any]) -> float:
    """未通过 Validation 的预测占比。"""
    preds = [_norm(p) for p in predictions]
    if not preds:
        return 0.0
    return sum(1 for p in preds if not p.validation_passed) / len(preds)


def entity_resolution_accuracy(
    predictions: Iterable[Any], entity_ground_truth: Iterable[Any]
) -> float:
    """实体引用解析准确率：正确 Character ID / 总实体引用。"""

    def entity_key(rec: Any) -> tuple[str, int, str]:
        mention = getattr(rec, "mention", None)
        if mention is None:
            mention = getattr(rec, "text", "")
        return (str(rec.chapter), int(rec.para_index), str(mention))

    gt_by_key = {entity_key(gt): gt for gt in entity_ground_truth}
    if not gt_by_key:
        return 0.0
    correct = 0
    for pred in predictions:
        pred = _norm(pred)
        gt = gt_by_key.get(entity_key(pred))
        if gt is None:
            continue
        if not _is_unknown_character(pred.character_id) and (
            str(pred.character_id).strip() == str(gt.character_id).strip()
        ):
            correct += 1
    return correct / len(gt_by_key)


def compute_metrics(
    predictions: Iterable[Any], ground_truth: Iterable[Any]
) -> dict[str, float]:
    """计算全套指标（§30 七项 + 计数辅助）。"""
    gt_list = list(ground_truth)
    pred_list = list(predictions)
    matched = match_predictions(pred_list, gt_list)
    return {
        "speaker_accuracy": speaker_accuracy(pred_list, gt_list),
        "character_resolution_accuracy": character_resolution_accuracy(
            pred_list, gt_list
        ),
        "dialogue_coverage": dialogue_coverage(pred_list, gt_list),
        "unknown_speaker_rate": unknown_speaker_rate(pred_list),
        "unknown_character_rate": unknown_character_rate(pred_list),
        "scene_accuracy": scene_accuracy(pred_list, gt_list),
        "validation_failure_rate": validation_failure_rate(pred_list),
        "total_ground_truth": float(len(gt_list)),
        "matched_dialogues": float(len(matched)),
        "total_predictions": float(len(pred_list)),
    }
