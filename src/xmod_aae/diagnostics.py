# -*- coding: utf-8 -*-
"""启动前诊断（P5-01）：数据目录、静态产物、ffmpeg。

三种结果分开，避免「起不来」和「能起但页面空白」被混成一句话：

- fatal：数据目录不可写——没有库和缓存就起不来，拒绝启动；
- blocking：前端产物缺失——服务能起但只有 API，发布形态拒绝启动
  （--api-only 是显式放行，用于开发或纯 API 调试）；
- warning：ffmpeg 缺失——MiMo 等驱动退回 WAV，仍能播放，只提示。
"""
from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path
from typing import Any

from . import paths


def describe_os_error(exc: OSError) -> str:
    """把 OSError 翻译成可执行的说明（权限 / 空间 / 只读 / 其他）。"""
    reason = exc.strerror or str(exc)
    if exc.errno in (errno.EACCES, errno.EPERM):
        return f"拒绝访问（{reason}）：检查目录权限，或改用可写目录"
    if exc.errno == errno.ENOSPC:
        return f"磁盘空间不足（{reason}）"
    if exc.errno == errno.EROFS:
        return f"只读文件系统（{reason}）"
    return reason


def probe_directory_writable(path: str | os.PathLike[str]) -> tuple[bool, str | None]:
    """在目标目录创建并删除探针文件，返回 (可写, 错误说明)。"""
    target = Path(path)
    probe = target / f".xmod-aae-write-probe-{os.getpid()}"
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"probe")
        return True, None
    except OSError as exc:
        return False, describe_os_error(exc)
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


def web_dist_status(dist: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """前端产物状态；不传 dist 时沿用 paths 的三级解析并报告来源。"""
    target = Path(dist) if dist is not None else paths.web_dist_dir()
    return {
        "path": str(target),
        "source": "explicit" if dist is not None else paths.web_dist_source(),
        "present": (target / "index.html").is_file(),
    }


def ffmpeg_status(configured: str = "") -> dict[str, Any]:
    """ffmpeg 可用性；空配置等价于 PATH 里的 ffmpeg。"""
    command = (configured or "ffmpeg").strip() or "ffmpeg"
    resolved = shutil.which(command)
    return {
        "configured": configured,
        "command": command,
        "path": resolved,
        "available": resolved is not None,
        "fallback": None if resolved else "wav",
    }


def collect(
    *,
    data_dir: str,
    dist: str | os.PathLike[str] | None = None,
    ffmpeg_path: str = "",
) -> dict[str, Any]:
    """汇总致命 / 阻塞 / 警告三类结果。"""
    writable, error = probe_directory_writable(data_dir)
    web = web_dist_status(dist)
    ffmpeg = ffmpeg_status(ffmpeg_path)

    fatal: list[str] = []
    blocking: list[str] = []
    warnings: list[str] = []

    if not writable:
        fatal.append(f"数据目录不可写：{data_dir}（{error}）")
    if not web["present"]:
        blocking.append(
            f"前端构建产物缺失：{Path(web['path']) / 'index.html'} 不存在；"
            "先在 web/ 运行 npm run build，或用 --web-dist 指向已构建目录；"
            "纯 API 调试可加 --api-only 显式放行"
        )
    if not ffmpeg["available"]:
        warnings.append(
            "未找到 ffmpeg：MiMo 等驱动会保留 WAV 不转 MP3（功能可用，缓存格式不同）"
        )

    return {
        "dataDir": {"path": str(data_dir), "writable": writable, "error": error},
        "webDist": web,
        "ffmpeg": ffmpeg,
        "fatal": fatal,
        "blocking": blocking,
        "warnings": warnings,
    }
