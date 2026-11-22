# -*- coding: utf-8 -*-
"""手动指定对白说话人对话框。

列表展示全书已识别角色，也可直接输入新角色名；
支持"清除角色"（把该对白还原为未归属）。
"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from ui.character_panel import sort_characters


class SpeakerAssignDialog(QDialog):
    def __init__(
        self,
        characters: list[dict],
        current_speaker_id: int | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("指定角色")
        self.setMinimumWidth(360)
        self._choice: tuple[str, object] | None = None

        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("选择说话人："))
        self._list = QListWidget()
        for c in sort_characters(characters):
            name = c.get("canonical_name") or c.get("name") or ""
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, c["id"])
            if current_speaker_id is not None and c["id"] == current_speaker_id:
                item.setSelected(True)
            self._list.addItem(item)
        self._list.itemDoubleClicked.connect(lambda _item: self._accept_character())
        layout.addWidget(self._list)

        layout.addWidget(QLabel("或输入新角色名："))
        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("新角色名（回车确认）")
        self._name_edit.returnPressed.connect(self._accept_new)
        layout.addWidget(self._name_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self._clear_btn = buttons.addButton(
            "清除角色", QDialogButtonBox.ButtonRole.ActionRole
        )
        self._clear_btn.clicked.connect(self._accept_clear)
        buttons.accepted.connect(self._accept_character)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ── 结果访问 ─────────────────────────────────────────────────
    def choice(self) -> tuple[str, object] | None:
        """返回 ('character', id) | ('new', name) | ('clear', None) | None。"""
        return self._choice

    # ── 内部确认逻辑 ─────────────────────────────────────────────
    def _accept_character(self) -> None:
        item = self._list.currentItem()
        if item is not None:
            self._choice = ("character", item.data(Qt.ItemDataRole.UserRole))
            self.accept()
        else:
            self._accept_new()

    def _accept_new(self) -> None:
        name = self._name_edit.text().strip()
        if name:
            self._choice = ("new", name)
            self.accept()

    def _accept_clear(self) -> None:
        self._choice = ("clear", None)
        self.accept()
