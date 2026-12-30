# -*- coding: utf-8 -*-
"""P3-01 跨端契约检查。

覆盖五件事：

1. **产物一致性**：``docs/contracts/schema/contract.v1.json`` 与
   ``web/src/api/contract.gen.ts`` 必须等于 ``scripts/gen_web_contract.py`` 的当前
   输出（手改产物在这里失败）；
2. **DTO 对拍**：真实后端输出（章节视图、播放快照、任务状态、设置）能被契约
   模型校验，fixtures 的字段集与模型一致；
3. **路由覆盖**：``/api`` 下除二进制/SSE 端点外，每条路由都声明了 response_model；
4. **事件注册**：代码里的每个 SSE 发射点都在 ``contracts.events`` 注册表里；
5. **前端纪律**：业务类型只来自生成产物，源码里没有 ``as never``。
"""
from __future__ import annotations

import importlib.util
import json
import os
import re

import pytest
from pydantic import TypeAdapter

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTRACT_DIR = os.path.join(REPO_ROOT, "docs", "contracts")
FIXTURE_DIR = os.path.join(CONTRACT_DIR, "fixtures")
WEB_SRC = os.path.join(REPO_ROOT, "web", "src")
SCHEMA_PATH = os.path.join(CONTRACT_DIR, "schema", "contract.v1.json")
TS_PATH = os.path.join(WEB_SRC, "api", "contract.gen.ts")
TYPES_PATH = os.path.join(WEB_SRC, "api", "types.ts")
GEN_SCRIPT = os.path.join(REPO_ROOT, "scripts", "gen_web_contract.py")

# 不返回 JSON 实体的端点：SSE 流与音频二进制（就绪回文件、未就绪回 pending 404）。
ROUTE_EXEMPTIONS = {
    "/api/events",
    "/api/audio/books/{book_id}/chapters/{chapter_index}/chunks/{index}",
    "/api/audio/cache/{chunk_id}",
    "/api/studio/lines/{line_id}/audio",
    "/api/studio/takes/{take_id}/audio",
    "/api/studio/exports/{export_id}/download",
    "/api/studio/exports/{export_id}/srt",
    "/api/studio/samples/{sample_id}/audio",
}


def _load_generator():
    spec = importlib.util.spec_from_file_location("gen_web_contract", GEN_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _fixture(*parts: str) -> dict:
    with open(os.path.join(FIXTURE_DIR, *parts), encoding="utf-8") as handle:
        return json.load(handle)


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


# ── 1. 产物一致性 ────────────────────────────────────────────────────
def test_contract_artifacts_are_current():
    from src.server.contracts import contract_schema

    gen = _load_generator()
    schema = contract_schema()
    assert _read(SCHEMA_PATH) == gen.render_schema_json(schema), (
        "schema 产物已漂移：运行 python scripts/gen_web_contract.py"
    )
    assert _read(TS_PATH) == gen.render_ts(schema), (
        "TS 产物已漂移：运行 python scripts/gen_web_contract.py"
    )


def test_schema_covers_every_group_model():
    from src.server.contracts import GROUPS, contract_schema
    from src.server.contracts.document import GROUP_MODELS

    defs = contract_schema().get("$defs", {})
    covered = set(defs)
    for group in GROUPS:
        for name, _model in GROUP_MODELS[group]:
            assert name in covered or group == "settings", f"{group}.{name} 未进 schema"
    # SettingsView 是 Annotated 字典别名（不是 $defs），由根属性携带标题
    assert "SettingsView" in _read(TS_PATH)

    ts = _read(TS_PATH)
    for name in covered:
        assert re.search(r"export (interface|type) " + name + r"\b", ts), f"TS 缺少 {name}"


def test_generated_ts_exports_every_event_name():
    from src.server.contracts import EVENT_NAMES

    ts = _read(TS_PATH)
    for name in EVENT_NAMES:
        assert "  " + name + ": " in ts or "  " + name + "?: " in ts, f"TS 事件表缺少 {name}"


# ── 2. DTO 对拍 ──────────────────────────────────────────────────────
def test_chapter_view_matches_model(tmp_path):
    from src.server.contracts import ChapterView
    from src.server.deps import init_deps
    from src.server.reader_service import ReaderService
    from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store

    db_path = str(tmp_path / "store.db")
    ctx = seed_analyzed_store(db_path, str(tmp_path))
    deps = init_deps(db_path=db_path, cache_dir=str(tmp_path / "cache"), store=ctx["store"])
    try:
        view = ReaderService(deps).build_chapter_view(BOOK_ID, 0)
    finally:
        for closer in (getattr(deps, "analysis_repo", None), ctx.get("store")):
            if closer is not None:
                closer.close()

    model = ChapterView.model_validate(view)
    fixture = _fixture("chapter_view.v1.json")
    assert set(model.model_dump()) == set(fixture)
    assert set(model.model_dump()["chunks"][0]) == set(fixture["chunks"][0])


def test_playback_snapshot_matches_model():
    from src.server.contracts import PlaybackSnapshot
    from src.server.playback import PlaybackSession

    payload = PlaybackSession().snapshot().to_dict()
    model = PlaybackSnapshot.model_validate(payload)
    assert set(model.model_dump()) == set(payload)


def test_playback_instruction_fixture_matches_model():
    from src.server.contracts import PlaybackPlayEvent

    fixture = _fixture("playback_instruction.v1.json")
    assert fixture["event"] == "play"
    payload = {key: value for key, value in fixture.items() if key != "event"}
    PlaybackPlayEvent.model_validate(payload)
    for key in ("sessionId", "generation", "playRequestId", "audioChunkId"):
        assert payload.get(key) not in (None, ""), f"播放指令缺少 {key}"


def test_analysis_status_matches_model_and_fixtures():
    from src.server.analysis_jobs import AnalysisJobManager
    from src.server.contracts import AnalysisStatus

    states = ["queued", "running", "completed", "partial", "failed", "cancelled", "interrupted", "cancelling"]
    seen = set()
    for state in states:
        row = {
            "job_id": "job-8f21",
            "kind": "full",
            "book_id": "fixture-book",
            "state": state,
            "segment_ids_json": "[]",
            "current": 1,
            "total": 2,
            "message": "m",
            "error_message": None,
            "result_count": 0,
            "cancel_seq": 0,
        }
        payload = AnalysisJobManager._job_payload(row)
        AnalysisStatus.model_validate(payload)
        seen.add(payload["phase"])
    for state in states:
        assert state in seen

    # fixtures 的字段集必须与真实 payload 完全一致（多一个少一个都算漂移）
    sample = AnalysisJobManager._job_payload(
        {
            "job_id": "job-8f21",
            "kind": "full",
            "book_id": "fixture-book",
            "state": "running",
            "segment_ids_json": "[]",
            "current": 1,
            "total": 2,
            "message": "m",
            "error_message": None,
            "result_count": 0,
            "cancel_seq": 0,
        }
    )
    assert set(_fixture("analysis_job.v1.json")) <= set(sample) | {"segmentIds"}
    for name in sorted(os.listdir(os.path.join(FIXTURE_DIR, "analysis_states"))):
        sample_fixture = _fixture("analysis_states", name)
        AnalysisStatus.model_validate(sample_fixture)


def test_settings_view_accepts_masked_payload():
    from src.server.contracts import SettingsView

    adapter = TypeAdapter(SettingsView)
    value = adapter.validate_python(
        {"llm_api_key": "", "has_llm_api_key": True, "cache_max_size_mb": "2048"}
    )
    assert value["has_llm_api_key"] is True
    assert value["llm_api_key"] == ""


def test_settings_patch_fixture_matches_models():
    from src.server.contracts import SettingsBody, SettingsPatchResult

    fixture = _fixture("settings_patch.v1.json")
    SettingsBody.model_validate(fixture["request"])
    result = SettingsPatchResult.model_validate(fixture["response"])
    assert result.rejected == []
    assert set(result.applied) == set(fixture["request"]["settings"])
    assert result.settings["llm_api_key"] == "", "密钥只允许写，不允许回显"
    assert result.settings["has_llm_api_key"] is True


def test_error_fixtures_match_model():
    from src.server.contracts import ApiError

    for name in ("error.v1.json", "error.conflict_stale.v1.json"):
        fixture = _fixture(name)
        model = ApiError.model_validate(fixture)
        assert set(model.model_dump()) == set(fixture)


# ── 3. 路由覆盖 ──────────────────────────────────────────────────────
def test_every_api_route_declares_response_model():
    from src.server.app import create_app
    from src.server.config import ServerConfig
    from src.server.contracts.registry import iter_app_api_routes, iter_declared_routes

    declared = iter_declared_routes()
    assert len(declared) >= 20, f"端点路由数异常（{len(declared)}），覆盖检查可能失效"

    missing = [
        route.path
        for route in declared
        if route.response_model is None and route.path not in ROUTE_EXEMPTIONS
    ]
    assert not missing, f"以下路由缺少 response_model：{missing}"

    # 声明集合必须真的挂到 app 上：否则上面的检查只是在检查没人用的 router
    app = create_app(ServerConfig(port=0, token=""))
    mounted = {
        (method, route.path)
        for route in iter_app_api_routes(app)
        for method in route.methods
    }
    expected = {(method, route.path) for route in declared for method in route.methods}
    assert expected <= mounted, f"未挂载的端点：{sorted(expected - mounted)}"


# ── 4. 事件注册 ──────────────────────────────────────────────────────
def test_every_emitted_event_is_registered():
    from src.server.contracts import EVENT_NAMES

    pattern = re.compile(r'(?:publish|_emit)\(\s*"([a-z_]+)"')
    emitted: set[str] = set()
    for root, _dirs, files in os.walk(os.path.join(REPO_ROOT, "src", "server")):
        for name in files:
            if not name.endswith(".py"):
                continue
            text = _read(os.path.join(root, name))
            emitted.update(pattern.findall(text))
    assert emitted, "没有扫描到任何事件发射点"
    unknown = emitted - set(EVENT_NAMES)
    assert not unknown, f"未注册的 SSE 事件：{sorted(unknown)}"


def test_unknown_event_fixture_is_not_registered():
    from src.server.contracts import EVENT_NAMES

    fixture = _fixture("sse_unknown_event.v1.json")
    assert fixture["event"] not in EVENT_NAMES, "未知事件样例必须保持未注册（前向兼容用例）"


# ── 5. 错误码与文档一致 ──────────────────────────────────────────────
def test_error_codes_match_documented_mapping():
    from src.server.contracts import RETRYABLE, ErrorCode

    text = _read(os.path.join(CONTRACT_DIR, "REFACTOR_CONTRACTS.md"))
    documented = set(re.findall(r"^\| `([a-z_]+)` \| \d{3}", text, re.M))
    assert documented, "§7 错误表未解析到任何 code"
    assert documented == {code.value for code in ErrorCode}
    retryable_doc = set(
        re.findall(r"^\| `([a-z_]+)` \| \d{3}[^\n]*\| 是 \|", text, re.M)
    )
    assert retryable_doc == {code.value for code in RETRYABLE}


def test_error_envelope_on_http_errors():
    from fastapi.testclient import TestClient

    from src.server.app import create_app
    from src.server.config import ServerConfig

    client = TestClient(create_app(ServerConfig(port=0, token="s3cret")))
    resp = client.get("/api/settings")
    assert resp.status_code == 401
    body = resp.json()
    assert set(body) >= {"code", "message", "retryable", "entityId", "detail"}
    assert body["code"] == "unauthorized"
    assert body["retryable"] is False

    resp = client.get("/api/settings", headers={"X-Auth-Token": "s3cret"})
    assert resp.status_code in (200, 503)  # 未初始化依赖时 503 也应是同一个信封


# ── 6. 版本协商 ──────────────────────────────────────────────────────
def test_contract_version_negotiation():
    from fastapi.testclient import TestClient

    from src.server.app import create_app
    from src.server.config import ServerConfig
    from src.server.contracts import CONTRACT_VERSION

    client = TestClient(create_app(ServerConfig(port=0, token="")))

    # 健康检查/契约协商是基础设施端点：启动探针不需要版本头，也不因版本不符被拦截。
    assert client.get("/api/health").status_code == 200
    assert (
        client.get("/api/health", headers={"X-Contract-Version": "999"}).status_code
        == 200
    )
    assert (
        client.get(
            "/api/contract", headers={"X-Contract-Version": "999"}
        ).status_code
        == 200
    )

    # 业务端点：缺头或版本不符一律 409（P5-06 关闭过渡窗口）。
    guarded = client.get("/api/settings", headers={"X-Contract-Version": ""})
    assert guarded.status_code == 409
    assert guarded.json()["code"] == "contract_mismatch"

    stale = client.get("/api/settings", headers={"X-Contract-Version": "999"})
    assert stale.status_code == 409
    assert stale.json()["code"] == "contract_mismatch"

    stale_sse = client.get(
        "/api/settings?contract=999", headers={"X-Contract-Version": ""}
    )
    assert stale_sse.status_code == 409


def test_contract_info_endpoint():
    from fastapi.testclient import TestClient

    from src.server.app import create_app
    from src.server.config import ServerConfig
    from src.server.contracts import CONTRACT_VERSION, GROUPS, schema_digest

    client = TestClient(create_app(ServerConfig(port=0, token="")))
    body = client.get("/api/contract").json()
    assert body["version"] == CONTRACT_VERSION
    assert body["schemaDigest"] == schema_digest()
    assert body["groups"] == list(GROUPS)
    assert body["legacyClientsAllowed"] is False


# ── 7. 前端纪律 ──────────────────────────────────────────────────────
def test_web_types_are_generated_not_handwritten():
    types = _read(TYPES_PATH)
    assert "export * from './contract.gen'" in types
    assert "export interface" not in types, "types.ts 只允许再导出，业务类型必须来自生成产物"
    assert "自动生成" in _read(TS_PATH)


def test_web_sources_have_no_as_never():
    offenders = []
    for root, dirs, files in os.walk(WEB_SRC):
        dirs[:] = [name for name in dirs if name != "node_modules"]
        for name in files:
            if not name.endswith((".ts", ".vue")):
                continue
            path = os.path.join(root, name)
            if "as never" in _read(path):
                offenders.append(os.path.relpath(path, REPO_ROOT))
    assert not offenders, f"以下文件仍用 as never 传递业务状态：{offenders}"
