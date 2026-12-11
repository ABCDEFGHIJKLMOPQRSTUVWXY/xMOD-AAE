# -*- coding: utf-8 -*-
"""M5 验收：Character Resolution（候选实体、称呼匹配、代词、canonical、
unresolved 阈值、alias 冲突）。

case5：李耀 / 李师兄 / 师兄 / 少年 → 同一 char_id。
"""
import pytest

from analysis_pipeline.models import NewCharacter
from analysis_pipeline.resolution import (
    CharacterResolver,
    ResolutionContext,
    extract_candidates,
    find_alias_conflicts,
    is_full_name,
    select_canonical,
)
from character_engine.character_store import CharacterStore
from storage.repository import AnalysisRepository


@pytest.fixture
def env(tmp_path):
    db = str(tmp_path / "r5.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    store.add_book("b1", "书", "/tmp/b.txt")
    resolver = CharacterResolver(repo, "b1")
    yield repo, resolver
    repo.close()
    store.close()


def _setup_case5(repo):
    cid = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    repo.add_alias(cid, "李师兄", alias_type="称呼", confidence=0.9, source="gt")
    repo.add_alias(cid, "少年", alias_type="外貌", confidence=0.8, source="gt")
    return cid


# ── case5：李耀 / 李师兄 / 师兄 / 少年 → 同一 char ─────────────────
def test_case5_all_aliases_same_character(env):
    repo, resolver = env
    cid = _setup_case5(repo)

    r1, c1 = resolver.resolve("李师兄", confidence=0.9)
    r2, c2 = resolver.resolve("少年", confidence=0.9)
    r3, c3 = resolver.resolve("师兄", confidence=0.9)
    r4, c4 = resolver.resolve("李耀", confidence=0.9)
    assert r1 == r2 == r3 == r4 == cid
    assert c1 == c2 == c3 == c4 == "李耀"


def test_title_match_uses_recent_context(env):
    """称呼匹配歧义时，最近上下文人物优先。"""
    repo, resolver = env
    li = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    zhang = repo.get_or_create_character("b1", "张三", canonical_name="张三")
    repo.add_alias(li, "李师兄", confidence=0.9)
    repo.add_alias(zhang, "张师兄", confidence=0.9)
    ctx = ResolutionContext(recent_speakers=["张三", "李四"])
    cid, _ = resolver.resolve("师兄", confidence=0.9, context=ctx)
    assert cid == zhang, "最近说话人是张三 → 师兄应解析为张师兄"


def test_exact_alias_collision_uses_context_and_rejects_ties(env):
    repo, resolver = env
    li = repo.get_or_create_character("b1", "李耀")
    zhang = repo.get_or_create_character("b1", "张三")
    repo.add_alias(li, "小师兄", confidence=0.9)
    repo.add_alias(zhang, "小师兄", confidence=0.8)

    assert resolver.resolve("小师兄") == (None, "")
    context = ResolutionContext(recent_speakers=["李耀", "张三"])
    assert resolver.resolve("小师兄", context=context) == (zhang, "张三")


# ── 无依据不建角色 / unresolved 阈值 ───────────────────────────────
def test_no_basis_no_character_creation(env):
    repo, resolver = env
    cid, _ = resolver.resolve("少年", confidence=0.9)
    assert cid is None
    assert repo.list_characters("b1") == []
    # 空串/代词
    for bad in ("", "他", "未知"):
        assert resolver.resolve(bad)[0] is None


def test_low_confidence_not_created(env):
    repo, resolver = env
    cid, _ = resolver.resolve("神秘人", confidence=0.4)
    assert cid is None, "低于创建阈值不应新建角色"
    assert repo.list_characters("b1") == []


def test_full_name_with_threshold_created(env):
    repo, resolver = env
    cid, canonical = resolver.resolve("铁柱", confidence=0.9)
    assert cid is not None and canonical == "铁柱"
    assert repo.get_character(cid)["canonical_name"] == "铁柱"


def test_title_name_never_created(env):
    repo, resolver = env
    assert resolver.resolve("小相公", confidence=0.99)[0] is None
    assert resolver.resolve("李师兄", confidence=0.99)[0] is None
    assert repo.list_characters("b1") == []


# ── 代词：结合上下文解析，不注册永久 alias ─────────────────────────
def test_pronoun_resolves_via_recent_context(env):
    repo, resolver = env
    zhang = repo.get_or_create_character("b1", "张三", canonical_name="张三")
    lisi = repo.get_or_create_character("b1", "李四", canonical_name="李四")
    # recent_speakers 旧 → 新；代词取最近说话人
    ctx = ResolutionContext(recent_speakers=["张三", "李四"])
    cid, _ = resolver.resolve("他", confidence=0.6, context=ctx)
    assert cid == lisi

    ctx2 = ResolutionContext(recent_speakers=["李四", "张三"])
    cid2, _ = resolver.resolve("她", context=ctx2)
    assert cid2 == zhang
    # 不注册为永久 alias
    assert repo.get_alias("b1", "他") is None
    assert repo.get_alias("b1", "她") is None


def test_pronoun_without_context_unresolved(env):
    repo, resolver = env
    assert resolver.resolve("他", confidence=0.6)[0] is None


# ── canonical 选择与提升 ───────────────────────────────────────────
def test_select_canonical():
    assert select_canonical(["少年", "李耀", "李师兄"]) == "李耀"
    assert select_canonical(["李师兄", "少年"]) == "李师兄"
    assert select_canonical(["李耀"]) == "李耀"
    assert select_canonical(["", "李耀"]) == "李耀"


def test_canonical_promotion(env):
    repo, resolver = env
    cid = repo.get_or_create_character("b1", "少年", canonical_name="少年")
    repo.add_alias(cid, "李耀", confidence=0.9)
    r, canonical = resolver.resolve("李耀", confidence=0.9)
    assert r == cid
    assert canonical == "李耀"
    assert repo.get_character(cid)["canonical_name"] == "李耀"


def test_canonical_not_downgraded(env):
    repo, resolver = env
    cid = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    r, canonical = resolver.resolve("李耀", confidence=0.9)
    assert r == cid and canonical == "李耀"


# ── alias 冲突检测 ────────────────────────────────────────────────
def test_alias_conflict_detection(env):
    repo, resolver = env
    a = repo.get_or_create_character("b1", "张三", canonical_name="张三")
    b = repo.get_or_create_character("b1", "张四", canonical_name="张四")
    repo.add_alias(a, "小张", confidence=0.8)
    repo.add_alias(b, "小张", confidence=0.8)
    conflicts = find_alias_conflicts(repo, "b1")
    assert len(conflicts) == 1
    assert conflicts[0]["alias"] == "小张"
    assert conflicts[0]["owners"] == 2


# ── 候选实体提取 ──────────────────────────────────────────────────
def test_extract_candidates_colon_and_verb():
    text = '张三说：“我们走吧。”李四：“好。”王五笑道：“哈哈。”'
    cands = extract_candidates(text)
    names = [c["name"] for c in cands]
    assert "张三" in names and "李四" in names and "王五" in names
    by_name = {c["name"]: c for c in cands}
    assert by_name["张三"]["confidence"] >= 0.85
    assert by_name["李四"]["confidence"] == 0.9  # 冒号前缀最可靠


def test_extract_candidates_titles():
    text = "师兄，你来了。师父在后面等着呢。"
    cands = extract_candidates(text)
    titles = {c["name"]: c for c in cands if c["alias_type"] == "title"}
    assert "师兄" in titles and "师父" in titles
    assert titles["师兄"]["confidence"] < 0.8


def test_extract_candidates_noise_filtered():
    cands = extract_candidates("他们走了，我们留下。")
    names = [c["name"] for c in cands]
    assert "他们" not in names and "我们" not in names


def test_is_full_name():
    assert is_full_name("李耀")
    assert is_full_name("玄真长老")
    assert is_full_name("铁柱")
    assert not is_full_name("少年")
    assert not is_full_name("师兄")
    assert not is_full_name("李师兄")
    assert not is_full_name("他")
    assert not is_full_name("未知")
    assert not is_full_name("师父")
