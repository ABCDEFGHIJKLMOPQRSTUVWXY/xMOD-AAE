# -*- coding: utf-8 -*-
"""Phase 3 端点测试：鉴权、书籍导入、章节、角色、设置（密钥遮蔽）、
音色、缓存、分析任务（可取消/完成回填）——TestClient + tmp store + 假分析服务。"""
import os
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from src.server.analysis_jobs import reset_manager
from src.server.app import create_app
from src.server.config import ServerConfig
from src.server.deps import reset_deps
from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store


# ── 假分析服务（避免真实 LLM/网络）──────────────────────────────
class _FakeAnalysisService:
    delay = 0.0
    n = 8

    def __init__(self, store, repo, settings=None):
        self._store = store
        self._repo = repo

    @classmethod
    def build(cls, store, repo, settings=None):
        return cls(store, repo, settings)

    def analyze_book(self, book_id, progress_cb=None, cancel_event=None, **kw):
        from character_engine.llm_analyzer import CharacterProfile

        for i in range(1, self.n + 1):
            if cancel_event is not None and cancel_event.is_set():
                break
            if progress_cb:
                progress_cb(i, self.n, f"正在分析 chunk {i}/{self.n}...")
            if self.delay:
                time.sleep(self.delay)
        return (
            [
                CharacterProfile(
                    name="测试角色", gender="男", age_group="青年",
                    role_type="主角",
                )
            ],
            [],
        )

    def reanalyze_range(self, book_id, segment_ids=None, progress_cb=None,
                        cancel_event=None, **kw):
        for i in range(1, self.n + 1):
            if cancel_event is not None and cancel_event.is_set():
                break
            if progress_cb:
                progress_cb(i, self.n, f"重分析 {i}/{self.n}...")
            if self.delay:
                time.sleep(self.delay)
        return ["c1"]

    def get_profiles(self, book_id):
        from character_engine.llm_analyzer import CharacterProfile

        return [CharacterProfile(name="测试角色", gender="男", age_group="青年", role_type="主角")]


@pytest.fixture
def env(tmp_path, monkeypatch):
    """tmp store/app/client；分析服务替换为假实现；禁用真实合成预载。"""
    ctx = seed_analyzed_store(os.path.join(str(tmp_path), "store.db"), str(tmp_path))

    import services.analysis_service as svc_mod

    monkeypatch.setattr(svc_mod, "AnalysisService", _FakeAnalysisService)
    # 导入目录随 XMOD_AAE_DATA_DIR 落在 tmp（conftest 的隔离 fixture），无需再 patch

    reset_deps()
    reset_manager()
    app = create_app(
        ServerConfig(port=0, token=""),
        db_path=ctx["db_path"],
        cache_dir=str(tmp_path / "cache"),
    )
    with TestClient(app) as client:
        from src.server.deps import get_deps

        session = get_deps().playback
        session._start_preload = lambda s, i: None
        yield client, ctx, get_deps()
    ctx["repo"].close()
    ctx["store"].close()
    reset_deps()
    reset_manager()


def _poll_status(client, want, timeout=8.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.get("/api/analysis/status").json()
        if last["state"] in want:
            return last
        time.sleep(0.05)
    raise AssertionError(f"analysis 状态未达到 {want}: {last}")


# ── 鉴权 ─────────────────────────────────────────────────────────
def test_auth_token_required(tmp_path):
    ctx = seed_analyzed_store(os.path.join(str(tmp_path), "auth.db"), str(tmp_path))
    reset_deps()
    app = create_app(
        ServerConfig(port=0, token="s3cret"),
        db_path=ctx["db_path"],
        cache_dir=str(tmp_path / "cache"),
    )
    try:
        with TestClient(app) as client:
            r = client.get("/api/settings")
            assert r.status_code == 401
            r = client.get("/api/settings", headers={"X-Auth-Token": "s3cret"})
            assert r.status_code == 200
    finally:
        ctx["repo"].close()
        ctx["store"].close()
        reset_deps()


# ── 设置：密钥遮蔽与写库路由 ─────────────────────────────────────
def test_settings_mask_and_secret_routing(env):
    client, ctx, deps = env
    r = client.put(
        "/api/settings",
        json={
            "settings": {
                "llm_mode": "cloud",
                "llm_endpoint": "https://api.example.com/v1/chat/completions",
                "mimo_api_key": "sk-mimo-123",
                "llm_api_key": "sk-llm-456",
                "default_speed": "1.5",
            }
        },
    )
    assert r.status_code == 200
    body = r.json()
    # P3-05：PUT 返回 patch 结果（applied/rejected/settings），不再是裸设置视图
    assert body["rejected"] == []
    assert set(body["applied"]) == {
        "llm_mode",
        "llm_endpoint",
        "mimo_api_key",
        "llm_api_key",
        "default_speed",
    }
    masked = body["settings"]
    assert masked["mimo_api_key"] == "" and masked["llm_api_key"] == ""
    assert masked["has_mimo_api_key"] is True
    assert masked["has_llm_api_key"] is True
    assert masked["default_speed"] == "1.5"
    assert masked["llm_endpoint"] == "https://api.example.com/v1/chat/completions"

    # 密钥不落 settings 表
    with sqlite3.connect(ctx["db_path"]) as conn:
        rows = conn.execute(
            "SELECT key FROM settings WHERE key IN ('mimo_api_key','llm_api_key')"
        ).fetchall()
    assert rows == []


def test_settings_clear_secret(env):
    client, _ctx, _deps = env
    client.put("/api/settings", json={"settings": {"mimo_api_key": "abc"}})
    assert client.get("/api/settings").json()["has_mimo_api_key"] is True

    client.put("/api/settings", json={"settings": {"mimo_api_key": ""}})
    body = client.get("/api/settings").json()
    assert body["has_mimo_api_key"] is False
    assert body["mimo_api_key"] == ""


# ── 书籍 ─────────────────────────────────────────────────────────
def test_books_list_and_detail(env):
    client, _ctx, _deps = env
    books = client.get("/api/books").json()
    assert any(b["id"] == BOOK_ID for b in books)
    detail = client.get(f"/api/books/{BOOK_ID}").json()
    assert detail["title"] == "测试小说A"
    assert client.get("/api/books/missing").status_code == 404


def test_position_persist_roundtrip(env):
    client, _ctx, _deps = env
    r = client.put(
        f"/api/books/{BOOK_ID}/position",
        json={"chapterIndex": 3, "chunkIndex": 7},
    )
    assert r.status_code == 200
    detail = client.get(f"/api/books/{BOOK_ID}").json()
    assert detail["chapterIndex"] == 3
    assert detail["chunkIndex"] == 7
    assert client.put(
        "/api/books/missing/position", json={"chapterIndex": 0, "chunkIndex": 0}
    ).status_code == 404


def test_delete_book_removes_file_and_record(env):
    """DELETE /api/books/{id}：删除书籍文件与记录；不存在 → 404。"""
    client, _ctx, deps = env
    row = deps.store.get_book(BOOK_ID)
    filepath = row["filepath"]
    assert os.path.exists(filepath)

    assert client.delete(f"/api/books/{BOOK_ID}").json()["ok"] is True
    assert deps.store.get_book(BOOK_ID) is None
    assert not os.path.exists(filepath), "书籍文件应被删除"
    assert client.delete(f"/api/books/{BOOK_ID}").status_code == 404


def test_import_crlf_and_gbk_txt(env, tmp_path):
    client, _ctx, _deps = env
    crlf_text = (
        "第一章 归乡\r\n\r\n"
        "“你好。”他说。\r\n\r\n"
        "李四点点头。\r\n"
    )
    r = client.post(
        "/api/books/import",
        files={"file": ("novel_crlf.txt", crlf_text.encode("utf-8"), "text/plain")},
    )
    assert r.status_code == 200
    imported_id = r.json()["id"]
    assert imported_id != BOOK_ID

    # GBK 编码
    gbk_title = "旧书"
    gbk_body = "张三说：“快走。”".encode("gbk")
    payload = (gbk_title + "\r\n\r\n").encode("gbk") + gbk_body
    r = client.post(
        "/api/books/import",
        files={"file": ("old_book.txt", payload, "text/plain")},
    )
    assert r.status_code == 200

    # 非 txt 拒绝
    r = client.post(
        "/api/books/import",
        files={"file": ("bad.pdf", b"%PDF-1.4", "application/pdf")},
    )
    assert r.status_code == 400

    # 导入的 CRLF 书可解析出章节
    chapters = client.get(f"/api/books/{imported_id}/chapters").json()
    assert chapters["totalChapters"] == 1


# ── 章节视图 ─────────────────────────────────────────────────────
def test_chapter_view_matches_golden(env):
    import json as _json

    client, _ctx, _deps = env
    with open(
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "fixtures", "golden", "chapter_views.json",
        ),
        encoding="utf-8",
    ) as f:
        golden = _json.load(f)
    view = client.get(f"/api/books/{BOOK_ID}/chapters/0").json()
    assert view == golden["chapter_0"]
    assert client.get(f"/api/books/{BOOK_ID}/chapters/999").status_code == 404


# ── 角色 ─────────────────────────────────────────────────────────
def test_characters_list_and_voice_update(env):
    client, _ctx, _deps = env
    chars = client.get(f"/api/books/{BOOK_ID}/characters").json()
    assert len(chars) == 6
    target = next(c for c in chars if c["name"] == "张三")

    r = client.put(
        f"/api/books/{BOOK_ID}/characters/{target['id']}/voice",
        json={"driver": "edge-tts", "voiceId": "zh-CN-XiaoyiNeural",
              "voiceParams": None},
    )
    assert r.status_code == 200
    assert r.json()["voice_id"] == "zh-CN-XiaoyiNeural"

    refresh = client.get(f"/api/books/{BOOK_ID}/characters").json()
    updated = next(c for c in refresh if c["id"] == target["id"])
    assert updated["voice_id"] == "zh-CN-XiaoyiNeural"

    # voice_map 同步（下次播放即生效）
    voice_map = client.get(f"/api/books/{BOOK_ID}/characters").json()
    assert any(c["voice_id"] == "zh-CN-XiaoyiNeural" for c in voice_map)


def _first_unattributed_dialogue(db_path, chapter_index):
    from storage.repository import AnalysisRepository

    repo = AnalysisRepository(db_path)
    try:
        ch = repo.get_chapter_by_index(BOOK_ID, chapter_index)
        for row in repo.get_segments_by_chapter(ch["id"]):
            if row["type"] == "dialogue" and row.get("speaker_id") is None:
                return f"ch{chapter_index}:p{row['para_index']}:s{row['span_index']}"
        return None
    finally:
        repo.close()


def test_manual_assign_new_then_clear(env):
    client, ctx, _deps = env
    segment_id = _first_unattributed_dialogue(ctx["db_path"], 5)
    assert segment_id is not None

    r = client.post(
        f"/api/books/{BOOK_ID}/segments/{segment_id}/speaker",
        json={"mode": "new", "name": "路人乙"},
    )
    assert r.status_code == 200

    # resolve 读回：归属为新建角色且 source=manual
    from storage.repository import AnalysisRepository

    repo = AnalysisRepository(ctx["db_path"])
    try:
        row = repo.resolve_segment(BOOK_ID, segment_id)
        assert row is not None
        assert row["speaker_source"] == "manual"
        char = repo.get_character(row["speaker_id"])
        assert char["name"] == "路人乙"
        sid = row["id"]
    finally:
        repo.close()

    # P4-05：章节视图把来源一并带出（人工指定 → speakerSource=manual）
    head, para, span = segment_id.split(":")
    view = client.get(
        f"/api/books/{BOOK_ID}/chapters/{int(head[2:])}"
    ).json()
    dialogue = [
        item
        for paragraph in view["paragraphs"]
        if paragraph["paraIndex"] == int(para[1:])
        for item in paragraph["segments"]
        if item["kind"] == "dialogue"
    ]
    assert dialogue[int(span[1:])]["speakerSource"] == "manual"
    assert dialogue[int(span[1:])]["speaker"] == "路人乙"

    r = client.post(
        f"/api/books/{BOOK_ID}/segments/{segment_id}/speaker",
        json={"mode": "clear"},
    )
    assert r.status_code == 200
    repo = AnalysisRepository(ctx["db_path"])
    try:
        row = repo.resolve_segment(BOOK_ID, segment_id)
        assert row["speaker_id"] is None
        assert row["id"] == sid  # 行保留、仅清空归属
    finally:
        repo.close()

    view = client.get(
        f"/api/books/{BOOK_ID}/chapters/{int(head[2:])}"
    ).json()
    dialogue = [
        item
        for paragraph in view["paragraphs"]
        if paragraph["paraIndex"] == int(para[1:])
        for item in paragraph["segments"]
        if item["kind"] == "dialogue"
    ]
    assert dialogue[int(span[1:])]["speakerSource"] is None


def test_rename_and_auto_assign_endpoints(env):
    """P4-06：改名保留音色；自动配音只填空白角色。"""
    client, ctx, _deps = env
    characters = client.get(f"/api/books/{BOOK_ID}/characters").json()
    target, other = characters[0], characters[1]
    for row, voice in ((target, "voice-a"), (other, "voice-b")):
        response = client.put(
            f"/api/books/{BOOK_ID}/characters/{row['id']}/voice",
            json={"driver": "edge-tts", "voiceId": voice},
        )
        assert response.status_code == 200

    response = client.put(
        f"/api/books/{BOOK_ID}/characters/{target['id']}/name",
        json={"name": "改名后的角色"},
    )
    assert response.status_code == 200
    assert response.json()["voice_id"] == "voice-a"

    renamed = next(
        row
        for row in client.get(f"/api/books/{BOOK_ID}/characters").json()
        if row["id"] == target["id"]
    )
    assert renamed["name"] == "改名后的角色"
    assert renamed["voice_id"] == "voice-a"

    # 留一个空音色，自动配音只补它，其他角色保持原样。
    ctx["store"].update_character_voice(
        BOOK_ID, "改名后的角色", "", "edge-tts", None
    )
    response = client.post(f"/api/books/{BOOK_ID}/characters/auto-assign")
    assert response.status_code == 200
    body = response.json()
    assigned_ids = {item["characterId"] for item in body["assigned"]}
    assert target["id"] in assigned_ids
    assert other["id"] not in assigned_ids
    assert body["skipped"] >= 1

    refreshed = {
        row["id"]: row
        for row in client.get(f"/api/books/{BOOK_ID}/characters").json()
    }
    assert refreshed[target["id"]]["voice_id"], "空音色应被自动补上"
    assert refreshed[other["id"]]["voice_id"] == "voice-b", "已有音色不得被覆盖"


def test_mapping_pending_endpoint_parses_refs(env):
    """P4-06：待确认记录带可定位坐标，未映射项不会隐藏。"""
    client, ctx, _deps = env
    conn = ctx["repo"]._connect()
    try:
        conn.execute(
            """INSERT INTO revision_mapping_pending
               (book_id, from_revision_id, to_revision_id, kind, from_ref,
                candidates_json, reason)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                BOOK_ID,
                "legacy:fixture",
                "canonical:p4-test",
                "segment",
                "ch2:p5:s1|99",
                '["ch2:p5:s1", "ch2:p6:s0"]',
                "ambiguous",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    rows = client.get(
        f"/api/books/{BOOK_ID}/mapping-pending?revisionId=canonical:p4-test"
    ).json()
    target = next(row for row in rows if row["fromRef"].startswith("ch2:p5:s1"))
    assert (target["chapterIndex"], target["paraIndex"], target["spanIndex"]) == (
        2,
        5,
        1,
    )
    assert target["reason"] == "ambiguous"
    assert len(target["candidates"]) == 2


# ── 音色 / 缓存 ──────────────────────────────────────────────────
def test_voices_drivers(env):
    client, _ctx, _deps = env
    r = client.get("/api/voices").json()
    assert r["current"] == "edge-tts"
    ids = {d["id"] for d in r["drivers"]}
    assert {"edge-tts", "mimo"} <= ids
    edge = client.get("/api/voices/edge-tts").json()
    assert any(v["name"] == "zh-CN-XiaoxiaoNeural" for v in edge["voices"])
    assert client.get("/api/voices/nope").status_code == 404


def test_cache_info_and_clear(env):
    client, _ctx, deps = env
    os.makedirs(deps.cache_manager.cache_dir, exist_ok=True)
    with open(
        os.path.join(deps.cache_manager.cache_dir, "abc.mp3"), "wb"
    ) as f:
        f.write(b"x" * 1024)

    info = client.get("/api/cache/info").json()
    assert info["files"] == 1
    assert info["sizeMb"] >= 0.0
    assert info["maxSizeMb"] == deps.cache_manager.max_size_mb

    cleared = client.post("/api/cache/clear").json()
    assert cleared["cleared"] == 1
    assert client.get("/api/cache/info").json()["files"] == 0


def test_cache_info_enforces_size_limit(env):
    """回归：enforce_size_limit 此前在 src/ 内无任何调用点（死代码），
    缓存会无界增长；/api/cache/info 现在必须真正把占用压回上限内。"""
    client, _ctx, deps = env
    cache = deps.cache_manager
    cache.max_size_mb = 1  # 1MB 上限
    os.makedirs(cache.cache_dir, exist_ok=True)
    chunk = b"x" * (256 * 1024)  # 256KB × 8 = 2MB，超过上限一倍
    for i in range(8):
        with open(os.path.join(cache.cache_dir, f"blob{i}.mp3"), "wb") as f:
            f.write(chunk)

    info = client.get("/api/cache/info").json()
    assert info["sizeMb"] <= 1.0, f"缓存未被压回上限内：{info['sizeMb']}MB"
    assert info["maxSizeMb"] == 1


# ── 角色分析 ─────────────────────────────────────────────────────
def test_analysis_start_applies_voices(env):
    client, _ctx, _deps = env
    r = client.post("/api/analysis/start", json={"bookId": BOOK_ID})
    assert r.status_code == 200
    assert r.json()["state"] == "running"
    assert r.json()["phase"] == "queued"

    st = _poll_status(client, {"done", "failed", "cancelled"})
    assert st["state"] == "done"

    chars = client.get(f"/api/books/{BOOK_ID}/characters").json()
    test_char = next(c for c in chars if c["name"] == "测试角色")
    assert test_char["voice_id"], "分析完成后应自动补配音色"


def test_analysis_cancel_does_not_apply(env):
    client, _ctx, _deps = env
    _FakeAnalysisService.delay = 0.02
    _FakeAnalysisService.n = 500
    try:
        client.post("/api/analysis/start", json={"bookId": BOOK_ID})
        time.sleep(0.03)
        cancel = client.post("/api/analysis/cancel").json()
        assert cancel["phase"] == "cancelling", "取消只进 cancelling，不是终态"
        assert cancel["state"] == "running"
        st = _poll_status(client, {"cancelled"})
        assert st["state"] == "cancelled"
        assert st["phase"] == "cancelled"

        chars = client.get(f"/api/books/{BOOK_ID}/characters").json()
        assert not any(c["name"] == "测试角色" for c in chars), "取消后不得回填角色"
    finally:
        _FakeAnalysisService.delay = 0.0
        _FakeAnalysisService.n = 8


def test_analysis_double_start_conflict(env):
    client, _ctx, _deps = env
    _FakeAnalysisService.delay = 0.02
    _FakeAnalysisService.n = 200
    try:
        assert client.post("/api/analysis/start", json={"bookId": BOOK_ID}).status_code == 200
        r = client.post("/api/analysis/start", json={"bookId": BOOK_ID})
        assert r.status_code == 409
        client.post("/api/analysis/cancel")
    finally:
        _FakeAnalysisService.delay = 0.0
        _FakeAnalysisService.n = 8


def test_analysis_reanalyze_guards_and_job(env, monkeypatch):
    """POST /api/analysis/reanalyze：空 segmentIds → 400；有效 → 建任务并跑完。"""
    client, ctx, _deps = env
    assert client.post(
        "/api/analysis/reanalyze", json={"bookId": BOOK_ID, "segmentIds": []}
    ).status_code == 400

    from storage.repository import AnalysisRepository

    repo = AnalysisRepository(ctx["db_path"])
    try:
        chapter = repo.get_chapter_by_index(BOOK_ID, 0)
        seg = next(
            r for r in repo.get_segments_by_chapter(chapter["id"])
            if r["type"] == "dialogue"
        )
        segment_id = f"ch0:p{seg['para_index']}:s{seg['span_index']}"
    finally:
        repo.close()

    r = client.post(
        "/api/analysis/reanalyze",
        json={"bookId": BOOK_ID, "segmentIds": [segment_id]},
    )
    assert r.status_code == 200
    assert r.json()["kind"] == "reanalyze"
    assert r.json()["phase"] == "queued"
    assert r.json()["segmentIds"] == [segment_id]

    # 测试环境未配置 LLM 端点：任务应终止并如实报告失败，而不是永远 running
    st = _poll_status(client, {"done", "failed", "cancelled"})
    assert st["state"] in {"failed", "done", "cancelled"}

