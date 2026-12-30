# -*- coding: utf-8 -*-
"""Studio（语音合成编辑器）端点：``/api/studio/*``（M1）。

- 路由全部挂 ``require_token``（router 级依赖；token 可走头或查询参数，与媒体端点一致）；
- 业务错误一律经 :class:`StudioError` → 契约错误信封（code 与 ErrorCode 同名）；
- 同步 ``def`` 端点由 FastAPI 放进线程池执行（MiMo/ffmpeg 都是阻塞调用，不堵事件循环）；
- 三个二进制端点（行音频/生成记录音频/导出下载）不声明 response_model，
  与阅读器音频端点同口径（登记在 tests/test_contracts.py 的豁免表）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response

from ..auth import require_token
from ..contracts import (
    ContractError,
    ErrorCode,
    OkResponse,
    StudioCacheClearResult,
    StudioDesignSamplesBody,
    StudioEmotionTagsResponse,
    StudioExport,
    StudioExportBody,
    StudioJob,
    StudioJobAccepted,
    StudioLabelBody,
    StudioLabelResult,
    StudioLine,
    StudioLinePatchBody,
    StudioLineTakesResponse,
    StudioProjectCreateBody,
    StudioProjectDetail,
    StudioProjectList,
    StudioProjectPatchBody,
    StudioRenderBody,
    StudioRenderProjectBody,
    StudioRole,
    StudioRoleCreateBody,
    StudioRolePatchBody,
    StudioSample,
    StudioSamplesResponse,
    StudioSelectSampleBody,
    StudioSplitBody,
    StudioUploadSampleBody,
)
from ..deps import get_studio_service

router = APIRouter(
    prefix="/api/studio",
    tags=["studio"],
    dependencies=[Depends(require_token)],
)

_ERROR_CODES = {code.value: code for code in ErrorCode}


def _call(fn, *args, **kwargs):
    from studio.errors import StudioError

    try:
        return fn(*args, **kwargs)
    except StudioError as exc:
        code = _ERROR_CODES.get(exc.code, ErrorCode.internal)
        raise ContractError(code, exc.message, entity_id="studio") from exc


# ── 项目 ────────────────────────────────────────────────────────
@router.post("/projects", response_model=StudioProjectDetail)
def create_project(body: StudioProjectCreateBody):
    return _call(get_studio_service().create_project, body.title, body.text)


@router.get("/projects", response_model=StudioProjectList)
def list_projects():
    return {"projects": _call(get_studio_service().list_projects)}


@router.get("/projects/{project_id}", response_model=StudioProjectDetail)
def get_project(project_id: str):
    return _call(get_studio_service().get_project, project_id)


@router.patch("/projects/{project_id}", response_model=StudioProjectDetail)
def patch_project(project_id: str, body: StudioProjectPatchBody):
    return _call(get_studio_service().update_project, project_id, body.title)


@router.delete("/projects/{project_id}", response_model=OkResponse)
def delete_project(project_id: str):
    _call(get_studio_service().delete_project, project_id)
    return {"ok": True}


@router.post("/projects/{project_id}/split", response_model=StudioProjectDetail)
def split_project(project_id: str, body: StudioSplitBody):
    return _call(get_studio_service().split_project, project_id, body.text)


@router.post("/projects/{project_id}/label", response_model=StudioLabelResult)
def label_project(project_id: str, body: StudioLabelBody):
    return _call(get_studio_service().label_project, project_id, body.lineIds)


# ── 角色 ────────────────────────────────────────────────────────
@router.post("/projects/{project_id}/roles", response_model=StudioRole)
def create_role(project_id: str, body: StudioRoleCreateBody):
    return _call(
        get_studio_service().create_role,
        project_id,
        name=body.name,
        alias=body.alias,
        color=body.color,
        voice_mode=body.voiceMode,
        voice_id=body.voiceId,
        voice_description=body.voiceDescription,
    )


@router.patch("/roles/{role_id}", response_model=StudioRole)
def patch_role(role_id: str, body: StudioRolePatchBody):
    changes = body.model_dump(exclude_unset=True)
    return _call(get_studio_service().update_role, role_id, changes)


@router.delete("/roles/{role_id}", response_model=OkResponse)
def delete_role(role_id: str):
    _call(get_studio_service().delete_role, role_id)
    return {"ok": True}


@router.post("/roles/{role_id}/design-samples", response_model=StudioSamplesResponse)
def design_samples(role_id: str, body: StudioDesignSamplesBody):
    return _call(
        get_studio_service().generate_role_samples,
        role_id,
        count=body.count,
        text=body.text,
    )


@router.post("/roles/{role_id}/upload-sample", response_model=StudioSample)
def upload_sample(role_id: str, body: StudioUploadSampleBody):
    return _call(
        get_studio_service().upload_role_sample,
        role_id,
        data_base64=body.dataBase64,
        filename=body.filename,
    )


@router.post("/roles/{role_id}/select-sample", response_model=StudioRole)
def select_sample(role_id: str, body: StudioSelectSampleBody):
    return _call(get_studio_service().select_role_sample, role_id, body.sampleId)


# ── 行 ──────────────────────────────────────────────────────────
@router.patch("/lines/{line_id}", response_model=StudioLine)
def patch_line(line_id: str, body: StudioLinePatchBody):
    changes = body.model_dump(exclude_unset=True)
    return _call(get_studio_service().patch_line, line_id, changes)


@router.post("/lines/{line_id}/render", response_model=StudioLine)
def render_line(line_id: str, body: StudioRenderBody):
    return _call(get_studio_service().render_line, line_id, body.force)


@router.get("/lines/{line_id}/takes", response_model=StudioLineTakesResponse)
def list_takes(line_id: str):
    return {"takes": _call(get_studio_service().list_takes, line_id)}


@router.post("/lines/{line_id}/takes/{take_id}/select", response_model=StudioLine)
def select_take(line_id: str, take_id: str):
    return _call(get_studio_service().select_take, line_id, take_id)


@router.delete("/lines/{line_id}/takes/{take_id}", response_model=StudioLine)
def delete_take(line_id: str, take_id: str):
    return _call(get_studio_service().delete_take, line_id, take_id)


# ── 批量渲染任务 ────────────────────────────────────────────────
@router.post("/projects/{project_id}/render", response_model=StudioJobAccepted)
def render_project(project_id: str, body: StudioRenderProjectBody):
    return _call(
        get_studio_service().render_project,
        project_id,
        line_ids=body.lineIds,
        stale_only=body.staleOnly,
        force=body.force,
    )


@router.get("/jobs/{job_id}", response_model=StudioJob)
def get_job(job_id: str):
    return _call(get_studio_service().get_job, job_id)


@router.delete("/jobs/{job_id}", response_model=StudioJob)
def cancel_job(job_id: str):
    return _call(get_studio_service().cancel_job, job_id)


@router.delete("/cache", response_model=StudioCacheClearResult)
def clear_cache():
    return _call(get_studio_service().clear_cache)


# ── 导出 ────────────────────────────────────────────────────────
@router.post("/projects/{project_id}/export", response_model=StudioExport)
def export_project(project_id: str, body: StudioExportBody):
    return _call(
        get_studio_service().export_project,
        project_id,
        body.format,
        body.autoRender,
    )


@router.get("/emotion-tags", response_model=StudioEmotionTagsResponse)
def emotion_tags():
    return get_studio_service().emotion_tags()


# ── 二进制端点（不声明 response_model）──────────────────────────
@router.get("/lines/{line_id}/audio")
def line_audio(line_id: str):
    path = _call(get_studio_service().line_audio_path, line_id)
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.get("/takes/{take_id}/audio")
def take_audio(take_id: str):
    path = _call(get_studio_service().take_audio_path, take_id)
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.get("/exports/{export_id}/download")
def export_download(export_id: str):
    path, media_type, filename = _call(
        get_studio_service().export_file, export_id
    )
    return FileResponse(
        path,
        media_type=media_type,
        filename=filename,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/exports/{export_id}/srt")
def export_srt(export_id: str):
    filename, content = _call(get_studio_service().export_srt, export_id)
    return Response(
        content=content,
        media_type="application/x-subrip; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/samples/{sample_id}/audio")
def sample_audio(sample_id: str):
    path = _call(get_studio_service().sample_audio_path, sample_id)
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})
