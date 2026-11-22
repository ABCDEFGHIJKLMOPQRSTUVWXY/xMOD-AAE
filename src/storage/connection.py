# -*- coding: utf-8 -*-
"""SQLite 连接与事务入口（P1-01）。

三条规则，其他模块只能通过这里拿连接：

1. **连接按线程分配**：同一线程复用一条，线程之间不共享裸连接（旧实现用一条
   `check_same_thread=False` 的连接跨 QThread 共用，写操作会互相穿插）。
2. **连接配置只有一处**：WAL、`foreign_keys=ON`、`busy_timeout`、`row_factory`。
3. **事务显式**：连接工作在 `isolation_level=None`（自动提交）模式，单条写
   语句的旧行为保持不变；需要原子性时用 :meth:`TransactionalStorage.transaction`，
   它内部执行 `BEGIN IMMEDIATE`，并且让事务内的写方法不再自行提交。

嵌套事务用 `SAVEPOINT` 实现：内层失败只回滚内层，外层仍可选择提交或回滚。
"""
from __future__ import annotations

import contextlib
import functools
import os
import sqlite3
import threading
from typing import Iterator

BUSY_TIMEOUT_MS = 5000


def configure(conn: sqlite3.Connection) -> sqlite3.Connection:
    """统一连接配置；幂等。

    注意顺序与条件：busy_timeout 必须先设，否则后面的语句撞锁就直接失败；
    journal_mode 只在不是 WAL 时才去改——在并发写时执行 PRAGMA journal_mode=WAL
    会要求独占锁，新连接一多就报 "database is locked"。
    """
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    if str(mode).lower() != "wal":
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def connect(path: str) -> sqlite3.Connection:
    """建一条配置好的连接。`isolation_level=None`：由事务入口显式控制边界。"""
    return configure(sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None))


class Database:
    """按线程分配连接的持有者。

    `close_all()` 关闭所有已建立的连接（进程退出、测试清理、依赖重建时调用）。
    """

    def __init__(self, path: str):
        self.path = path
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._lock = threading.Lock()

    def connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = connect(self.path)
            self._local.conn = conn
            with self._lock:
                self._connections.append(conn)
        return conn

    def close_thread_connection(self) -> None:
        """只关当前线程的连接。

        共享 Database 上不能跨线程 close：别的线程可能正拿着这条连接处于事务中，
        从外部关闭会留下未释放的锁（表现为后续写入一直 "database is locked"）。
        """
        conn = getattr(self._local, "conn", None)
        self._local.conn = None
        if conn is None:
            return
        with self._lock:
            try:
                self._connections.remove(conn)
            except ValueError:
                pass
        try:
            conn.close()
        except Exception:
            pass

    def close_all(self) -> None:
        with self._lock:
            connections, self._connections = self._connections, []
        for conn in connections:
            try:
                conn.close()
            except Exception:
                pass
        self._local = threading.local()

    @property
    def txn_depth(self) -> int:
        """当前线程上打开的事务层数（0 = 无事务）。"""
        return getattr(self._local, "depth", 0)

    @txn_depth.setter
    def txn_depth(self, value: int) -> None:
        self._local.depth = value

    def thread_connection_count(self) -> int:
        """已建立的连接数；测试用来断言「线程之间不共享裸连接」。"""
        with self._lock:
            return len(self._connections)


_REGISTRY: dict[str, Database] = {}
_REGISTRY_LOCK = threading.Lock()


def get_database(path: str) -> Database:
    """同一个库文件共用一个 Database（= 同一线程共用一条连接）。

    CharacterStore（V1 表）与 AnalysisRepository（V2 表）读写同一个 store.db：
    只有共用连接，一个 transaction() 才能同时覆盖两边的写入。
    """
    key = os.path.abspath(path)
    with _REGISTRY_LOCK:
        db = _REGISTRY.get(key)
        if db is None:
            db = Database(key)
            _REGISTRY[key] = db
        return db


def reset_databases() -> None:
    """关闭并遗忘所有已注册的库；测试清理用。"""
    with _REGISTRY_LOCK:
        databases = list(_REGISTRY.values())
        _REGISTRY.clear()
    for db in databases:
        db.close_all()


def atomic(method):
    """让一个写方法自成事务：没有外层事务时开一个，有外层时直接加入。

    自动提交模式下「一条语句一个事务」会把批量写（导入一本书 900+ 段）放大成
    900+ 次提交；这个装饰器把每次写方法调用重新合并成一个事务，同时保证
    「方法内部失败 = 整个方法回滚」。
    """

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        if self.in_transaction():
            return method(self, *args, **kwargs)
        with self.transaction():
            return method(self, *args, **kwargs)

    return wrapper


class TransactionalStorage:
    """把事务语义加到持有 :class:`Database` 的仓储上。

    子类必须设置 `self._db`，并在 `__init__` 里初始化 `self._txn_depth = 0`。
    """

    _db: Database

    @contextlib.contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """原子区间：成功提交，异常整体回滚；嵌套用 SAVEPOINT。

        事务状态挂在共享的 Database 上（按线程记深度），所以同一个库上的
        CharacterStore 与 AnalysisRepository 处在同一个事务里。
        """
        conn = self._db.connection()
        depth = self._db.txn_depth
        savepoint = f"sp_{depth}"
        if depth:
            conn.execute(f"SAVEPOINT {savepoint}")
        else:
            conn.execute("BEGIN IMMEDIATE")
        self._db.txn_depth = depth + 1
        try:
            yield conn
        except BaseException:
            self._db.txn_depth = depth
            if depth:
                conn.execute(f"ROLLBACK TO {savepoint}")
                conn.execute(f"RELEASE {savepoint}")
            else:
                conn.rollback()
            raise
        else:
            self._db.txn_depth = depth
            if depth:
                conn.execute(f"RELEASE {savepoint}")
            else:
                conn.commit()

    def in_transaction(self) -> bool:
        return self._db.txn_depth > 0

    def _commit(self, conn: sqlite3.Connection) -> None:
        """事务内不提交：交给最外层 transaction() 决定。"""
        if self.in_transaction():
            return
        conn.commit()

    def _rollback(self, conn: sqlite3.Connection) -> None:
        """事务内不回滚：提前回滚会毁掉外层事务，由外层统一处理。"""
        if self.in_transaction():
            return
        conn.rollback()
