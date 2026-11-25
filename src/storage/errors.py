# -*- coding: utf-8 -*-
"""存储层异常（P1-01）。

出现位置在调用栈里必须留下证据：查询失败**不能**伪装成空列表，写失败必须
向上传递。旧代码用「打印到 stderr 后继续」保持 UI 不炸，代价是数据静默不一致
（重构方案 §2「校验前产生业务写入」的直接成因之一）。
"""
from __future__ import annotations


class StorageError(RuntimeError):
    """存储层错误基类。"""


class RepositoryQueryError(StorageError):
    """查询失败（语法、锁、缺表、外键约束等）。调用方必须当作失败处理。"""

    def __init__(self, sql: str, cause: BaseException):
        self.sql = " ".join(sql.split())
        self.cause = cause
        super().__init__(f"查询失败：{cause}；SQL={self.sql[:200]}")


class SchemaVersionError(StorageError):
    """数据库 schema 版本高于当前程序支持的版本。

    旧程序打开新库时必须拒绝写入：新库可能已有旧代码不认识的列与表，
    允许它继续跑就会产生半写、丢字段或破坏人工数据。
    """


class RepositoryWriteError(StorageError):
    """写失败。事务路径上由外层事务回滚；旧路径上已经回滚再抛出。"""

    def __init__(self, operation: str, cause: BaseException):
        self.operation = operation
        self.cause = cause
        super().__init__(f"写入失败（{operation}）：{cause}")
