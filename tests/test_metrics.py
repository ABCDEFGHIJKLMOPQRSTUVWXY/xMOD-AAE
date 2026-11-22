# -*- coding: utf-8 -*-
"""tests/metrics.py 指标计算器单测（M0 验收）。"""
import pytest

from tests.metrics import (
    DialoguePrediction,
    character_resolution_accuracy,
    compute_metrics,
    dialogue_coverage,
    entity_resolution_accuracy,
    match_predictions,
    scene_accuracy,
    speaker_accuracy,
    unknown_character_rate,
    unknown_speaker_rate,
    validation_failure_rate,
)
from tests.fixtures.test_novel_a import (
    ENTITIES,
    GROUND_TRUTH,
    GroundTruthDialogue,
)


def _pred(**kwargs) -> DialoguePrediction:
    defaults = dict(
        chapter="第一章 归乡",
        para_index=2,
        span_index=0,
        text="你可算回来了。",
        speaker="张三",
        character_id="char_003",
        scene="村口",
        confidence=0.95,
        validation_passed=True,
    )
    defaults.update(kwargs)
    return DialoguePrediction(**defaults)


def _perfect_predictions():
    """从 ground truth 构造全对预测。"""
    return [
        DialoguePrediction(
            chapter=gt.chapter,
            para_index=gt.para_index,
            span_index=gt.span_index,
            text=gt.text,
            speaker=gt.speaker,
            character_id=gt.character_id,
            scene=gt.scene,
            confidence=0.95,
        )
        for gt in GROUND_TRUTH
    ]


def test_compute_metrics_keys():
    metrics = compute_metrics(_perfect_predictions(), GROUND_TRUTH)
    for key in (
        "speaker_accuracy",
        "character_resolution_accuracy",
        "dialogue_coverage",
        "unknown_speaker_rate",
        "unknown_character_rate",
        "scene_accuracy",
        "validation_failure_rate",
        "total_ground_truth",
        "matched_dialogues",
        "total_predictions",
    ):
        assert key in metrics
    assert metrics["total_ground_truth"] == len(GROUND_TRUTH)
    assert metrics["matched_dialogues"] == len(GROUND_TRUTH)


def test_perfect_predictions_all_one():
    metrics = compute_metrics(_perfect_predictions(), GROUND_TRUTH)
    assert metrics["speaker_accuracy"] == 1.0
    assert metrics["character_resolution_accuracy"] == 1.0
    assert metrics["dialogue_coverage"] == 1.0
    assert metrics["unknown_speaker_rate"] == 0.0
    assert metrics["unknown_character_rate"] == 0.0
    assert metrics["scene_accuracy"] == 1.0
    assert metrics["validation_failure_rate"] == 0.0


def test_speaker_accuracy_mixed():
    gts = [GROUND_TRUTH[0], GROUND_TRUTH[1]]
    preds = [
        _pred(para_index=1, speaker="张三", character_id="char_003", scene="村口"),
        _pred(para_index=2, speaker="李四", character_id="char_003", scene="村口"),
    ]
    assert speaker_accuracy(preds, gts) == 0.5
    # 说话人错但 character_id 对 → speaker 错、resolution 对
    assert character_resolution_accuracy(preds, gts) == 1.0


def test_unknown_speaker_rates():
    gt = GROUND_TRUTH[0]
    preds = [
        _pred(para_index=1, speaker=None, character_id=None, scene=None),
        _pred(para_index=2, speaker="未知", character_id="char_003", scene="村口"),
        _pred(para_index=3, speaker="张三", character_id="char_003", scene="村口"),
    ]
    assert speaker_accuracy(preds, [gt]) == 0.0
    assert unknown_speaker_rate(preds) == 2 / 3
    assert unknown_character_rate(preds) == 1 / 3
    # coverage 是 ground truth 的召回：唯一 GT 被预测命中 → 1.0
    assert dialogue_coverage(preds, [gt]) == 1.0


def test_validation_failure_rate():
    preds = [_pred(), _pred(para_index=3, validation_passed=False)]
    assert validation_failure_rate(preds) == 0.5


def test_scene_accuracy():
    gts = [GROUND_TRUTH[0], GROUND_TRUTH[1]]
    preds = [
        _pred(para_index=1, scene="村口"),
        _pred(para_index=2, scene="李家正堂"),
    ]
    assert scene_accuracy(preds, gts) == 0.5


def test_match_requires_all_key_fields():
    gts = [GROUND_TRUTH[0]]
    preds = [_pred(para_index=999)]
    assert match_predictions(preds, gts) == {}
    assert dialogue_coverage(preds, gts) == 0.0


def test_dict_predictions_supported():
    gts = [GROUND_TRUTH[0]]
    preds = [
        {
            "chapter": "第一章 归乡",
            "para_index": 1,
            "span_index": 0,
            "text": "是他回来了。",
            "speaker": "张三",
            "character_id": "char_003",
            "scene": "村口",
            "confidence": 0.9,
            "validation_passed": True,
        }
    ]
    assert speaker_accuracy(preds, gts) == 1.0
    assert unknown_speaker_rate(preds) == 0.0


def test_empty_inputs():
    metrics = compute_metrics([], GROUND_TRUTH)
    assert metrics["dialogue_coverage"] == 0.0
    assert metrics["speaker_accuracy"] == 0.0
    assert metrics["unknown_speaker_rate"] == 0.0
    empty = compute_metrics([], [])
    assert empty["speaker_accuracy"] == 0.0
    assert empty["validation_failure_rate"] == 0.0
    assert empty["total_ground_truth"] == 0.0


def test_entity_resolution_accuracy():
    preds = [
        DialoguePrediction(
            chapter=e.chapter,
            para_index=e.para_index,
            span_index=0,
            text=e.mention,
            character_id=e.character_id,
        )
        for e in ENTITIES
    ]
    assert entity_resolution_accuracy(preds, ENTITIES) == 1.0
    wrong = [
        DialoguePrediction(
            chapter=e.chapter,
            para_index=e.para_index,
            span_index=0,
            text=e.mention,
            character_id="char_999",
        )
        for e in ENTITIES[:2]
    ]
    assert entity_resolution_accuracy(wrong, ENTITIES) == 0.0


def test_unknown_character_variants():
    for value in (None, "", "unresolved", "未知"):
        pred = _pred(character_id=value)
        assert unknown_character_rate([pred]) == 1.0
    for value in (None, "", "未知", "narrator"):
        pred = _pred(speaker=value)
        assert unknown_speaker_rate([pred]) == 1.0


def test_gt_dataclass_from_other_module_matches():
    """与 fixture 不同模块的同值 dataclass 也应能匹配（Duck-typed）。"""

    class LocalGT:
        chapter = "第一章 归乡"
        para_index = 1
        span_index = 0
        text = "是他回来了。"
        speaker = "张三"
        character_id = "char_003"
        scene = "村口"

    preds = [_pred(para_index=1, text="是他回来了。")]
    assert speaker_accuracy(preds, [LocalGT()]) == 1.0
    assert character_resolution_accuracy(preds, [LocalGT()]) == 1.0


def test_unsupported_record_type_raises():
    with pytest.raises(TypeError):
        match_predictions(["not-a-record"], GROUND_TRUTH[:1])
