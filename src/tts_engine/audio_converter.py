# -*- coding: utf-8 -*-
"""WAV → MP3 转换（系统 ffmpeg）。

调用方（MiMo 驱动）写的是缓存管理器的**原子发布临时名**——形如
``<key>.mp3.<token>.tmp``，结尾没有 `.mp3`。ffmpeg 默认靠扩展名推断输出
封装格式，遇到这种名字会直接失败（``Unable to find a suitable output format``），
所以这里显式传 ``-f mp3``，不再依赖文件名。
"""
from __future__ import annotations

import os
import subprocess
import sys

#: stderr 只回传末尾这么多个字符：ffmpeg 的版本横幅在开头，真正的错误在末尾。
_STDERR_TAIL = 800


def _tail(text: str, limit: int = _STDERR_TAIL) -> str:
    """取日志尾部：截头部会把真正的错误裁掉，只留下 ffmpeg 版本横幅。"""
    text = (text or "").strip()
    return text if len(text) <= limit else "…" + text[-limit:]


def wav_to_mp3(
    wav_path: str,
    mp3_path: str,
    ffmpeg_path: str = "ffmpeg",
) -> bool:
    """Convert a WAV file to MP3 using system ffmpeg.

    Args:
        wav_path: Source WAV file.
        mp3_path: Destination MP3 file（可以是无 `.mp3` 后缀的临时名）。
        ffmpeg_path: Path to ffmpeg executable. If empty, tries PATH.

    Returns:
        True if the conversion produced a non-empty MP3 file, False otherwise.
    """
    ffmpeg = ffmpeg_path.strip() if ffmpeg_path and ffmpeg_path.strip() else "ffmpeg"
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-i", wav_path,
        "-vn",
        "-codec:a", "libmp3lame",
        "-q:a", "2",
        # 显式指定容器：输出名是原子发布的临时名（无 .mp3 后缀），
        # 缺了这行 ffmpeg 无法推断格式，转换必然失败并降级留 WAV。
        "-f", "mp3",
        mp3_path,
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=180,
        )
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace")
            print(
                f"[AudioConverter] ffmpeg failed (exit {result.returncode}, "
                f"target={mp3_path}):\n{_tail(stderr)}",
                file=sys.stderr,
            )
            return False
        return os.path.exists(mp3_path) and os.path.getsize(mp3_path) > 0
    except FileNotFoundError:
        print(
            f"[AudioConverter] ffmpeg not found: '{ffmpeg}'. "
            "Install ffmpeg or configure its path in settings.",
            file=sys.stderr,
        )
        return False
    except subprocess.TimeoutExpired:
        print("[AudioConverter] ffmpeg timed out", file=sys.stderr)
        return False
