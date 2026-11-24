# -*- coding: utf-8 -*-
"""应用生命周期工具（P3-08）：数据目录单实例锁。

同一数据目录只允许一个服务进程：第二次启动会拿到明确的失败原因，而不是两个进程
同时写 SQLite/缓存。锁是**建议锁**（操作系统级），进程崩溃时由系统释放，不会留下
需要手工清理的死锁文件。
"""
from __future__ import annotations

import os
from pathlib import Path

LOCK_FILE_NAME = ".instance.lock"


class InstanceLockError(RuntimeError):
    """同一数据目录已有实例在运行。"""


class InstanceLock:
    """基于操作系统文件锁的单实例守卫（Windows msvcrt / POSIX fcntl）。"""

    def __init__(self, data_dir: str) -> None:
        self.path = Path(data_dir) / LOCK_FILE_NAME
        self._handle = None

    def acquire(self) -> "InstanceLock":
        os.makedirs(self.path.parent, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise InstanceLockError(
                f"数据目录已被另一个实例占用：{self.path.parent}（{exc}）"
            ) from exc
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(str(os.getpid()).encode("ascii"))
            handle.flush()
        except OSError:
            pass  # 写 pid 只是排障信息，失败不影响锁本身的语义
        self._handle = handle
        return self

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            handle.close()

    def __enter__(self) -> "InstanceLock":
        return self.acquire()

    def __exit__(self, *_exc) -> None:
        self.release()
