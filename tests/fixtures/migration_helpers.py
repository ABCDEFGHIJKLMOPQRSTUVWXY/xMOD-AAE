# -*- coding: utf-8 -*-
"""迁移测试辅助：把数据库冻结在某个旧版本。

早期测试用 mock.patch 逐个替换 _migrate_v4/_v5/_v6 来模拟「旧库」。每新增一个
迁移就要回来补一行，漏了就会让新迁移在旧库模拟里先跑、把 user_version 顶到最高，
后续 migrate 于是跳过尚未建表的低版本（P2-02、P2-04 各踩过一次）。

这里改成按版本区间自动冻结：target_version 之上的迁移步骤全部替换为空操作。
"""
from __future__ import annotations

import contextlib

from unittest import mock


@contextlib.contextmanager
def freeze_migrations_at(target_version: int):
    """在 with 块内让 target_version 之上的迁移步骤不生效。"""
    from storage import migrations

    patchers = []
    for version in range(int(target_version) + 1, migrations.CURRENT_VERSION + 1):
        name = f"_migrate_v{version}"
        if hasattr(migrations, name):
            patchers.append(mock.patch.object(migrations, name, lambda conn: None))
    for patcher in patchers:
        patcher.start()
    try:
        yield
    finally:
        for patcher in reversed(patchers):
            patcher.stop()
