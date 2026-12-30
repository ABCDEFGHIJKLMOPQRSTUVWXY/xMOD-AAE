# -*- coding: utf-8 -*-
"""Studio 存储层：studio_* 五张表的读写（schema 13）。

只做 SQL 与事务；业务校验与编排在 ``studio.service``。连接复用
``storage.connection``（与 CharacterStore / AnalysisRepository 共享同一个库与
事务机制：``get_database(path)`` 同一线程同一连接）。
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Iterable

from storage.connection import TransactionalStorage, atomic, get_database

_ROLE_FIELDS = (
    "name",
    "alias",
    "color",
    "voice_mode",
    "driver_id",
    "voice_id",
    "voice_description",
    "sample_path",
    "sample_hash",
    "source",
    "locked",
)
_LINE_FIELDS = (
    "idx",
    "kind",
    "text",
    "role_id",
    "role_source",
    "params_json",
    "locked",
    "status",
    "audio_key",
    "duration_ms",
    "error",
)
_TAKE_FIELDS = ("selected",)
_PROJECT_FIELDS = ("title", "settings_json")


class StudioStore(TransactionalStorage):
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._db = get_database(db_path)

    def close(self) -> None:
        self._db.close_thread_connection()

    def _connect(self) -> sqlite3.Connection:
        return self._db.connection()

    @staticmethod
    def _dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    # ── projects ────────────────────────────────────────────────
    @atomic
    def create_project(self, project_id: str, title: str, settings: dict | None = None) -> dict[str, Any]:
        conn = self._connect()
        conn.execute(
            "INSERT INTO studio_projects (id, title, source_type, settings_json) "
            "VALUES (?, ?, 'script', ?)",
            (project_id, title, json.dumps(settings or {}, ensure_ascii=False)),
        )
        return self.get_project(project_id) or {}

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        row = self._connect().execute(
            "SELECT * FROM studio_projects WHERE id = ?", (project_id,)
        ).fetchone()
        return self._dict(row)

    def list_projects(self) -> list[dict[str, Any]]:
        rows = self._connect().execute(
            "SELECT p.*, "
            "(SELECT COUNT(*) FROM studio_lines l WHERE l.project_id = p.id) AS line_count, "
            "(SELECT COUNT(*) FROM studio_roles r WHERE r.project_id = p.id) AS role_count "
            "FROM studio_projects p ORDER BY p.updated_at DESC, p.rowid DESC"
        ).fetchall()
        return [dict(row) for row in rows]

    @atomic
    def update_project(self, project_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        updates = {k: v for k, v in fields.items() if k in _PROJECT_FIELDS}
        if updates:
            assignments = ", ".join(f"{key} = ?" for key in updates)
            values = list(updates.values()) + [project_id]
            self._connect().execute(
                f"UPDATE studio_projects SET {assignments}, updated_at = datetime('now') "
                "WHERE id = ?",
                values,
            )
        return self.get_project(project_id)

    @atomic
    def touch_project(self, project_id: str) -> None:
        self._connect().execute(
            "UPDATE studio_projects SET updated_at = datetime('now') WHERE id = ?",
            (project_id,),
        )

    @atomic
    def delete_project(self, project_id: str) -> bool:
        conn = self._connect()
        conn.execute("DELETE FROM studio_projects WHERE id = ?", (project_id,))
        return conn.total_changes > 0

    # ── roles ───────────────────────────────────────────────────
    @atomic
    def create_role(self, role: dict[str, Any]) -> dict[str, Any]:
        conn = self._connect()
        conn.execute(
            "INSERT INTO studio_roles (id, project_id, name, alias, color, voice_mode, "
            "driver_id, voice_id, voice_description, sample_path, sample_hash, source, locked) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                role["id"],
                role["project_id"],
                role.get("name", ""),
                role.get("alias", ""),
                role.get("color", ""),
                role.get("voice_mode", "preset"),
                role.get("driver_id", "mimo"),
                role.get("voice_id", ""),
                role.get("voice_description", ""),
                role.get("sample_path", ""),
                role.get("sample_hash", ""),
                role.get("source") or "user",
                1 if role.get("locked") else 0,
            ),
        )
        return self.get_role(role["id"]) or {}

    def get_role(self, role_id: str) -> dict[str, Any] | None:
        row = self._connect().execute(
            "SELECT * FROM studio_roles WHERE id = ?", (role_id,)
        ).fetchone()
        return self._dict(row)

    def list_roles(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._connect().execute(
            "SELECT * FROM studio_roles WHERE project_id = ? ORDER BY rowid ASC",
            (project_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    @atomic
    def update_role(self, role_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        updates = {k: v for k, v in fields.items() if k in _ROLE_FIELDS}
        if updates:
            assignments = ", ".join(f"{key} = ?" for key in updates)
            values = list(updates.values()) + [role_id]
            self._connect().execute(
                f"UPDATE studio_roles SET {assignments}, updated_at = datetime('now') "
                "WHERE id = ?",
                values,
            )
        return self.get_role(role_id)

    @atomic
    def delete_role(self, role_id: str) -> bool:
        conn = self._connect()
        conn.execute("DELETE FROM studio_roles WHERE id = ?", (role_id,))
        return conn.total_changes > 0

    # ── lines ───────────────────────────────────────────────────
    def get_line(self, line_id: str) -> dict[str, Any] | None:
        row = self._connect().execute(
            "SELECT * FROM studio_lines WHERE id = ?", (line_id,)
        ).fetchone()
        return self._dict(row)

    def list_lines(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._connect().execute(
            "SELECT * FROM studio_lines WHERE project_id = ? ORDER BY idx ASC, rowid ASC",
            (project_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    @atomic
    def create_lines(self, rows: Iterable[dict[str, Any]]) -> None:
        conn = self._connect()
        for row in rows:
            conn.execute(
                "INSERT INTO studio_lines (id, project_id, idx, kind, text, role_id, "
                "role_source, params_json, locked, status, audio_key, duration_ms, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    row["project_id"],
                    int(row.get("idx") or 0),
                    row.get("kind", "narration"),
                    row.get("text", ""),
                    row.get("role_id"),
                    row.get("role_source", ""),
                    row.get("params_json", "{}"),
                    1 if row.get("locked") else 0,
                    row.get("status", "pending"),
                    row.get("audio_key", ""),
                    int(row.get("duration_ms") or 0),
                    row.get("error", ""),
                ),
            )

    @atomic
    def update_line(self, line_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        updates = {k: v for k, v in fields.items() if k in _LINE_FIELDS}
        if updates:
            assignments = ", ".join(f"{key} = ?" for key in updates)
            values = list(updates.values()) + [line_id]
            self._connect().execute(
                f"UPDATE studio_lines SET {assignments}, updated_at = datetime('now') "
                "WHERE id = ?",
                values,
            )
        return self.get_line(line_id)

    @atomic
    def update_lines_bulk(self, fields_by_id: dict[str, dict[str, Any]]) -> None:
        for line_id, fields in fields_by_id.items():
            if not fields:
                continue
            self.update_line(line_id, fields)

    @atomic
    def delete_lines(self, line_ids: Iterable[str]) -> None:
        conn = self._connect()
        for line_id in line_ids:
            conn.execute("DELETE FROM studio_lines WHERE id = ?", (line_id,))

    @atomic
    def reorder_lines(self, project_id: str, ordered_ids: Iterable[str]) -> None:
        conn = self._connect()
        for idx, line_id in enumerate(ordered_ids):
            conn.execute(
                "UPDATE studio_lines SET idx = ? WHERE id = ? AND project_id = ?",
                (idx, line_id, project_id),
            )

    # ── takes ───────────────────────────────────────────────────
    @atomic
    def insert_take(self, take: dict[str, Any]) -> dict[str, Any]:
        conn = self._connect()
        conn.execute(
            "INSERT INTO studio_takes (id, line_id, cache_key, audio_path, params_json, selected) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                take["id"],
                take["line_id"],
                take["cache_key"],
                take["audio_path"],
                take.get("params_json", "{}"),
                1 if take.get("selected") else 0,
            ),
        )
        return self.get_take(take["id"]) or {}

    def get_take(self, take_id: str) -> dict[str, Any] | None:
        row = self._connect().execute(
            "SELECT * FROM studio_takes WHERE id = ?", (take_id,)
        ).fetchone()
        return self._dict(row)

    def list_takes(self, line_id: str) -> list[dict[str, Any]]:
        rows = self._connect().execute(
            "SELECT * FROM studio_takes WHERE line_id = ? ORDER BY created_at DESC, rowid DESC",
            (line_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    @atomic
    def clear_take_selection(self, line_id: str) -> None:
        self._connect().execute(
            "UPDATE studio_takes SET selected = 0 WHERE line_id = ?", (line_id,)
        )

    @atomic
    def mark_take_selected(self, line_id: str, take_id: str) -> None:
        conn = self._connect()
        conn.execute("UPDATE studio_takes SET selected = 0 WHERE line_id = ?", (line_id,))
        conn.execute(
            "UPDATE studio_takes SET selected = 1 WHERE id = ? AND line_id = ?",
            (take_id, line_id),
        )

    @atomic
    def delete_take(self, take_id: str) -> bool:
        conn = self._connect()
        conn.execute("DELETE FROM studio_takes WHERE id = ?", (take_id,))
        return conn.total_changes > 0

    # ── exports ─────────────────────────────────────────────────
    @atomic
    def insert_export(self, export: dict[str, Any]) -> dict[str, Any]:
        conn = self._connect()
        conn.execute(
            "INSERT INTO studio_exports (id, project_id, format, path, timeline_json) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                export["id"],
                export["project_id"],
                export["format"],
                export["path"],
                export.get("timeline_json", "{}"),
            ),
        )
        return self.get_export(export["id"]) or {}

    def get_export(self, export_id: str) -> dict[str, Any] | None:
        row = self._connect().execute(
            "SELECT * FROM studio_exports WHERE id = ?", (export_id,)
        ).fetchone()
        return self._dict(row)

    def list_exports(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._connect().execute(
            "SELECT * FROM studio_exports WHERE project_id = ? ORDER BY created_at DESC, rowid DESC",
            (project_id,),
        ).fetchall()
        return [dict(row) for row in rows]
