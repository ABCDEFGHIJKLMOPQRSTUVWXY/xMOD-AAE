# -*- coding: utf-8 -*-
"""契约 DTO：设置/音色/缓存组。

`SettingsView` 是**键值字典**（settings 表）＋两个密钥存在性布尔：P3-05 之前
服务端没有键白名单，因此这里不发明固定字段集（契约 §8 说明 P3-05 起收紧）。
"""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

SettingsView = Annotated[dict[str, str | bool], Field(title="SettingsView")]


class SettingsBody(BaseModel):
    """PUT /api/settings 请求体（patch：只写出现的键；null/"" 表示清除）。"""

    model_config = ConfigDict(title="SettingsBody")

    settings: dict[str, str | int | float | None]


class RejectedSetting(BaseModel):
    """某个键没写成（校验失败走 400；这里只报写入期失败）。"""

    model_config = ConfigDict(title="RejectedSetting")

    key: str
    code: str
    message: str


class SettingsPatchResult(BaseModel):
    """PUT /api/settings 的返回（fixture: settings_patch.v1.json）。"""

    model_config = ConfigDict(title="SettingsPatchResult")

    applied: list[str]
    rejected: list[RejectedSetting]
    settings: SettingsView


class LlmTestBody(BaseModel):
    model_config = ConfigDict(title="LlmTestBody")

    mode: str = ""
    endpoint: str = ""
    model: str = ""
    apiKey: str = ""


class LlmTestResponse(BaseModel):
    model_config = ConfigDict(title="LlmTestResponse")

    ok: bool
    message: str


class DriverSummary(BaseModel):
    model_config = ConfigDict(title="DriverSummary")

    id: str
    voiceCount: int
    defaultNarratorVoice: str


class VoiceDriversResponse(BaseModel):
    model_config = ConfigDict(title="VoiceDriversResponse")

    current: str
    drivers: list[DriverSummary]


class VoiceInfo(BaseModel):
    """驱动音色条目：已知字段具名，其余字段原样透传（extra=allow）。"""

    model_config = ConfigDict(title="VoiceInfo", extra="allow")

    name: str
    gender: str | None = None
    locale: str | None = None
    age_group: str | None = None
    description: str | None = None


class DriverVoicesResponse(BaseModel):
    model_config = ConfigDict(title="DriverVoicesResponse")

    id: str
    defaultNarratorVoice: str
    voices: list[VoiceInfo]


class CacheInfo(BaseModel):
    model_config = ConfigDict(title="CacheInfo")

    dir: str
    files: int
    sizeMb: float
    maxSizeMb: float


class CacheClearResponse(BaseModel):
    model_config = ConfigDict(title="CacheClearResponse")

    cleared: int


class HealthResponse(BaseModel):
    model_config = ConfigDict(title="HealthResponse")

    status: str
    driver: str
    db: str | None = None


class ContractInfo(BaseModel):
    """GET /api/contract：客户端自检用（不含 schema 正文）。"""

    model_config = ConfigDict(title="ContractInfo")

    version: int
    schemaDigest: str
    groups: list[str]
    legacyClientsAllowed: bool
