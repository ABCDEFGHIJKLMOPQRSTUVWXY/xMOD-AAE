from __future__ import annotations

import json
import sqlite3
import sys
from typing import TYPE_CHECKING

from secret_store import clear_secret, get_secret, is_secret_key, set_secret
from storage.connection import TransactionalStorage, atomic, get_database
from storage.errors import RepositoryQueryError, RepositoryWriteError

if TYPE_CHECKING:
    from .llm_analyzer import CharacterProfile


class CharacterStore(TransactionalStorage):
    """V1 表读写（books / characters / voice_map / settings）。

    连接与事务统一走 storage.connection（P1-01）：连接按线程分配、单条写语句
    自动提交；需要原子性时用 store.transaction()。
    """

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._db = get_database(db_path)

    def _connect(self) -> sqlite3.Connection:
        return self._db.connection()

    @property
    def _conn(self) -> sqlite3.Connection:
        """兼容旧调用：始终是当前线程的连接，可以被事务包裹。"""
        return self._db.connection()

    def _ensure_column(self, table: str, column: str, ddl: str):
        """Add a column if it does not exist yet (idempotent migration)."""
        conn = self._connect()
        existing = [
            row["name"]
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        ]
        if column not in existing:
            conn.execute(ddl)

    def init_db(self):
        conn = self._connect()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS books (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                filepath TEXT NOT NULL,
                position TEXT DEFAULT '0,0',
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id TEXT NOT NULL,
                name TEXT NOT NULL,
                gender TEXT DEFAULT '未知',
                age_group TEXT DEFAULT '未知',
                personality TEXT DEFAULT '[]',
                role_type TEXT DEFAULT '未知',
                speaking_style TEXT DEFAULT '',
                summary TEXT DEFAULT '',
                voice_id TEXT DEFAULT '',
                profile_json TEXT DEFAULT '{}',
                created_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS voice_map (
                book_id TEXT NOT NULL,
                speaker_name TEXT NOT NULL,
                voice_id TEXT NOT NULL,
                PRIMARY KEY (book_id, speaker_name),
                FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT DEFAULT ''
            );
        """)

        # ── 幂等迁移：多引擎支持 ──────────────────────────────────
        # 旧库可能已存在这些表，ALTER TABLE 需按列名守卫避免重复添加。
        self._ensure_column(
            "voice_map", "driver",
            "ALTER TABLE voice_map ADD COLUMN driver TEXT DEFAULT 'edge-tts'",
        )
        self._ensure_column(
            "characters", "driver",
            "ALTER TABLE characters ADD COLUMN driver TEXT DEFAULT 'edge-tts'",
        )
        self._ensure_column(
            "voice_map", "voice_params",
            "ALTER TABLE voice_map ADD COLUMN voice_params TEXT DEFAULT '{}'",
        )
        self._ensure_column(
            "characters", "voice_params",
            "ALTER TABLE characters ADD COLUMN voice_params TEXT DEFAULT '{}'",
        )
        self._commit(conn)

        # ── V2 幂等迁移：新表 + 新列（storage.migrations）────────────
        from storage.migrations import migrate

        migrate(conn)

    def close(self):
        """关闭当前线程的连接（共享库不能跨线程关）。"""
        self._db.close_thread_connection()

    @atomic
    def save_characters(self, book_id: str, profiles: list[CharacterProfile]):
        conn = self._connect()
        try:
            conn.execute("DELETE FROM characters WHERE book_id = ?", (book_id,))
            for profile in profiles:
                conn.execute(
                    """INSERT INTO characters
                       (book_id, name, gender, age_group, personality, role_type,
                        speaking_style, summary, voice_id, profile_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        book_id,
                        profile.name,
                        profile.gender,
                        profile.age_group,
                        json.dumps(profile.personality, ensure_ascii=False),
                        profile.role_type,
                        profile.speaking_style,
                        profile.summary,
                        profile.voice_id,
                        json.dumps(
                            {
                                "name": profile.name,
                                "gender": profile.gender,
                                "age_group": profile.age_group,
                                "personality": profile.personality,
                                "role_type": profile.role_type,
                                "speaking_style": profile.speaking_style,
                                "summary": profile.summary,
                                "voice_id": profile.voice_id,
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )
            self._commit(conn)
        except Exception:
            self._rollback(conn)
            raise

    @atomic
    def upsert_character_profile(self, book_id: str, profile) -> int:
        """按 name/canonical_name 幂等 upsert 角色画像。

        V2 分析后使用：保留角色 id 及其关联（aliases/segments.speaker_id），
        不删除重建。返回角色 id。
        """
        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT id FROM characters WHERE book_id = ? AND "
                "(name = ? OR canonical_name = ?) LIMIT 1",
                (book_id, profile.name, profile.name),
            ).fetchone()
            payload = json.dumps(
                {
                    "name": profile.name,
                    "gender": profile.gender,
                    "age_group": profile.age_group,
                    "personality": profile.personality,
                    "role_type": profile.role_type,
                    "speaking_style": profile.speaking_style,
                    "summary": profile.summary,
                    "voice_id": profile.voice_id,
                },
                ensure_ascii=False,
            )
            if existing:
                conn.execute(
                    """UPDATE characters
                       SET name = ?, gender = ?, age_group = ?, personality = ?,
                           role_type = ?, speaking_style = ?, summary = ?,
                           voice_id = ?, profile_json = ?,
                           canonical_name = CASE
                               WHEN canonical_name = '' THEN ? ELSE canonical_name END
                       WHERE id = ?""",
                    (
                        profile.name,
                        profile.gender,
                        profile.age_group,
                        json.dumps(profile.personality, ensure_ascii=False),
                        profile.role_type,
                        profile.speaking_style,
                        profile.summary,
                        profile.voice_id,
                        payload,
                        profile.name,
                        existing["id"],
                    ),
                )
                self._commit(conn)
                return existing["id"]
            cur = conn.execute(
                """INSERT INTO characters
                   (book_id, name, canonical_name, gender, age_group, personality,
                    role_type, speaking_style, summary, voice_id, profile_json, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')""",
                (
                    book_id,
                    profile.name,
                    profile.name,
                    profile.gender,
                    profile.age_group,
                    json.dumps(profile.personality, ensure_ascii=False),
                    profile.role_type,
                    profile.speaking_style,
                    profile.summary,
                    profile.voice_id,
                    payload,
                ),
            )
            self._commit(conn)
            return cur.lastrowid
        except Exception:
            self._rollback(conn)
            raise

    def get_characters(self, book_id: str) -> list[dict]:
        try:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM characters WHERE book_id = ? ORDER BY id",
                (book_id,),
            ).fetchall()
            result: list[dict] = []
            for row in rows:
                d = dict(row)
                try:
                    d["personality"] = json.loads(d.get("personality", "[]") or "[]")
                except json.JSONDecodeError:
                    d["personality"] = []
                try:
                    d["voice_params"] = json.loads(d.get("voice_params", "{}") or "{}")
                except json.JSONDecodeError:
                    d["voice_params"] = {}
                result.append(d)
            return result
        except Exception as exc:
            raise RepositoryQueryError("get_characters", exc) from exc
            return []

    @atomic
    @atomic
    def rename_character(self, book_id: str, character_id: int, new_name: str) -> bool:
        """改名并迁移 voice_map（音色绑定跟随角色，不随显示名丢失）。

        P3-04：改名只动名字与 voice_map 的 speaker_name，``voice_id/driver/
        voice_params`` 原样保留；分段归属走 speaker_id（角色 id），不受影响。
        """
        conn = self._connect()
        row = conn.execute(
            "SELECT id, name, canonical_name FROM characters WHERE id = ? AND book_id = ?",
            (character_id, book_id),
        ).fetchone()
        if row is None:
            return False
        old_names = {value for value in (row["name"], row["canonical_name"]) if value}
        try:
            conn.execute(
                "UPDATE characters SET name = ?, canonical_name = ? "
                "WHERE id = ? AND book_id = ?",
                (new_name, new_name, character_id, book_id),
            )
            for old_name in old_names:
                conn.execute(
                    "UPDATE voice_map SET speaker_name = ? "
                    "WHERE book_id = ? AND speaker_name = ?",
                    (new_name, book_id, old_name),
                )
            self._commit(conn)
            return True
        except Exception as exc:  # noqa: BLE001 - 统一转仓储写错误
            self._rollback(conn)
            raise RepositoryWriteError("rename_character", exc) from exc

    def update_character_voice(
        self,
        book_id: str,
        speaker_name: str,
        voice_id: str,
        driver: str = "edge-tts",
        voice_params: dict | None = None,
    ):
        try:
            conn = self._connect()
            conn.execute(
                """UPDATE characters
                   SET voice_id = ?, driver = ?, voice_params = ?
                   WHERE book_id = ? AND (name = ? OR canonical_name = ?)""",
                (
                    voice_id,
                    driver,
                    json.dumps(voice_params or {}, ensure_ascii=False),
                    book_id,
                    speaker_name,
                    speaker_name,
                ),
            )
            conn.execute(
                """INSERT OR REPLACE INTO voice_map
                   (book_id, speaker_name, voice_id, driver, voice_params, character_id)
                   VALUES (?, ?, ?, ?, ?,
                       (SELECT id FROM characters
                        WHERE book_id = ? AND (name = ? OR canonical_name = ?)
                        LIMIT 1))""",
                (
                    book_id,
                    speaker_name,
                    voice_id,
                    driver,
                    json.dumps(voice_params or {}, ensure_ascii=False),
                    book_id,
                    speaker_name,
                    speaker_name,
                ),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("update_character_voice", exc) from exc

    @staticmethod
    def _parse_voice_params(value: str) -> dict:
        try:
            return json.loads(value or "{}")
        except json.JSONDecodeError:
            return {}

    def get_voice_map(self, book_id: str) -> dict[str, dict]:
        """Return the voice map for a book.

        Returns:
            ``{speaker: {"voice_id": str, "driver": str, "voice_params": dict}}``.
            A ``_narrator_`` entry is always present (falling back to settings
            / edge-tts defaults when missing).
        """
        try:
            conn = self._connect()
            rows = conn.execute(
                "SELECT speaker_name, voice_id, driver, voice_params "
                "FROM voice_map WHERE book_id = ?",
                (book_id,),
            ).fetchall()
            result: dict[str, dict] = {}
            for row in rows:
                result[row["speaker_name"]] = {
                    "voice_id": row["voice_id"],
                    "driver": row["driver"] or "edge-tts",
                    "voice_params": self._parse_voice_params(row["voice_params"]),
                }
            if "_narrator_" not in result:
                narrator = conn.execute(
                    "SELECT value FROM settings WHERE key = ?", ("narrator_voice",)
                ).fetchone()
                narrator_driver = conn.execute(
                    "SELECT value FROM settings WHERE key = ?", ("narrator_driver",)
                ).fetchone()
                narrator_params = conn.execute(
                    "SELECT value FROM settings WHERE key = ?", ("narrator_voice_params",)
                ).fetchone()
                result["_narrator_"] = {
                    "voice_id": (
                        narrator["value"] if narrator and narrator["value"]
                        else "zh-CN-XiaoxiaoNeural"
                    ),
                    "driver": (
                        narrator_driver["value"] if narrator_driver and narrator_driver["value"]
                        else "edge-tts"
                    ),
                    "voice_params": self._parse_voice_params(
                        narrator_params["value"] if narrator_params else "{}"
                    ),
                }
            return result
        except Exception as exc:
            raise RepositoryQueryError("get_voice_map", exc) from exc
            return {
                "_narrator_": {
                    "voice_id": "zh-CN-XiaoxiaoNeural",
                    "driver": "edge-tts",
                    "voice_params": {},
                }
            }

    @atomic
    def save_voice_map(self, book_id: str, voice_map: dict[str, dict | str]):
        """Persist a voice map.

        Args:
            voice_map: ``{speaker: {"voice_id", "driver", "voice_params"}}``.
                A bare ``speaker -> voice_id`` mapping is also accepted for
                backward compatibility.
        """
        try:
            conn = self._connect()
            conn.execute("DELETE FROM voice_map WHERE book_id = ?", (book_id,))
            for speaker_name, entry in voice_map.items():
                if isinstance(entry, dict):
                    voice_id = entry.get("voice_id", "")
                    driver = entry.get("driver", "edge-tts")
                    voice_params = entry.get("voice_params")
                else:
                    voice_id = entry
                    driver = "edge-tts"
                    voice_params = None
                conn.execute(
                    """INSERT INTO voice_map
                       (book_id, speaker_name, voice_id, driver, voice_params,
                        character_id)
                       VALUES (?, ?, ?, ?, ?,
                           (SELECT id FROM characters
                            WHERE book_id = ? AND (name = ? OR canonical_name = ?)
                            LIMIT 1))""",
                    (
                        book_id,
                        speaker_name,
                        voice_id,
                        driver,
                        json.dumps(voice_params or {}, ensure_ascii=False),
                        book_id,
                        speaker_name,
                        speaker_name,
                    ),
                )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("save_voice_map", exc) from exc

    def get_setting(self, key: str, default: str = "") -> str:
        if is_secret_key(key):
            value = get_secret(key, "")
            if value:
                return value
        try:
            conn = self._connect()
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row else default
        except Exception as exc:
            raise RepositoryQueryError("get_setting", exc) from exc
            return default

    @atomic
    def set_setting(self, key: str, value: str):
        if is_secret_key(key):
            set_secret(key, value)
            try:
                conn = self._connect()
                conn.execute("DELETE FROM settings WHERE key = ?", (key,))
                self._commit(conn)
            except Exception as exc:
                self._rollback(conn)
                raise RepositoryWriteError("set_setting", exc) from exc
            return
        try:
            conn = self._connect()
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("set_setting", exc) from exc

    def get_all_settings(self) -> dict[str, str]:
        try:
            conn = self._connect()
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            result = {row["key"]: row["value"] for row in rows}
            for key in ("mimo_api_key", "llm_api_key"):
                if is_secret_key(key):
                    secret = get_secret(key, "")
                    if secret:
                        result[key] = secret
            return result
        except Exception as exc:
            raise RepositoryQueryError("get_all_settings", exc) from exc
            return {}

    @atomic
    def add_book(self, book_id: str, title: str, filepath: str) -> bool:
        try:
            conn = self._connect()
            existing = conn.execute(
                "SELECT id FROM books WHERE id = ?", (book_id,)
            ).fetchone()
            if existing:
                return False
            conn.execute(
                "INSERT INTO books (id, title, filepath) VALUES (?, ?, ?)",
                (book_id, title, filepath),
            )
            self._commit(conn)
            return True
        except Exception as exc:
            raise RepositoryWriteError("add_book", exc) from exc
            return False

    def get_books(self) -> list[dict]:
        try:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM books ORDER BY created_at DESC"
            ).fetchall()
            return [dict(row) for row in rows]
        except Exception as exc:
            raise RepositoryQueryError("get_books", exc) from exc
            return []

    def get_book(self, book_id: str) -> dict | None:
        try:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM books WHERE id = ?", (book_id,)
            ).fetchone()
            return dict(row) if row else None
        except Exception as exc:
            raise RepositoryQueryError("get_book", exc) from exc
            return None

    @atomic
    def delete_book(self, book_id: str):
        try:
            conn = self._connect()
            conn.execute("DELETE FROM voice_map WHERE book_id = ?", (book_id,))
            conn.execute("DELETE FROM characters WHERE book_id = ?", (book_id,))
            conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("delete_book", exc) from exc

    @atomic
    def update_position(self, book_id: str, chapter: int, chunk: int):
        try:
            conn = self._connect()
            conn.execute(
                "UPDATE books SET position = ? WHERE id = ?",
                (f"{chapter},{chunk}", book_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("update_position", exc) from exc

    def get_position(self, book_id: str) -> tuple[int, int]:
        try:
            conn = self._connect()
            row = conn.execute(
                "SELECT position FROM books WHERE id = ?", (book_id,)
            ).fetchone()
            if row and row["position"]:
                parts = row["position"].split(",")
                return (int(parts[0]), int(parts[1])) if len(parts) == 2 else (0, 0)
            return (0, 0)
        except Exception as exc:
            raise RepositoryQueryError("get_position", exc) from exc
            return (0, 0)
