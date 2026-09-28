"""Small modal editor for persistent artist alias rules."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from music_renamer_core import ArtistAliasRule, validate_artist_alias_rules

from .controller import artist_alias_issue_text
from .settings import ArtistAliasSettingsError, ArtistAliasSettingsWriter


class AliasRuleFormDialog(QDialog):
    def __init__(
        self,
        rule: ArtistAliasRule | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("藝人別名")
        self.source_edit = QLineEdit("" if rule is None else rule.source)
        self.target_edit = QLineEdit("" if rule is None else rule.target)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)

        form = QFormLayout()
        form.addRow("原始藝人名稱：", self.source_edit)
        form.addRow("標準藝人名稱：", self.target_edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("確定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)

    @property
    def rule(self) -> ArtistAliasRule:
        return ArtistAliasRule(self.source_edit.text(), self.target_edit.text())

    def _validate_and_accept(self) -> None:
        validation = validate_artist_alias_rules((self.rule,))
        if not validation.is_valid:
            self.error_label.setText(artist_alias_issue_text(validation.issues[0]))
            return
        self.accept()

    @classmethod
    def get_rule(
        cls,
        parent: QWidget,
        rule: ArtistAliasRule | None = None,
    ) -> ArtistAliasRule | None:
        dialog = cls(rule, parent)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.rule


class ArtistAliasDialog(QDialog):
    def __init__(
        self,
        rules: Sequence[ArtistAliasRule],
        settings_writer: ArtistAliasSettingsWriter,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("藝人別名")
        self.resize(680, 420)
        self.settings_writer = settings_writer
        self._draft_rules = list(rules)
        self.saved_rules: tuple[ArtistAliasRule, ...] | None = None

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(("原始藝人名稱", "標準藝人名稱"))
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        self.add_button = QPushButton("新增")
        self.edit_button = QPushButton("編輯")
        self.remove_button = QPushButton("移除")
        edit_buttons = QHBoxLayout()
        edit_buttons.addWidget(self.add_button)
        edit_buttons.addWidget(self.edit_button)
        edit_buttons.addWidget(self.remove_button)
        edit_buttons.addStretch(1)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.button_box.button(QDialogButtonBox.StandardButton.Save).setText("儲存")
        self.button_box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("藝人別名"))
        layout.addWidget(self.table, stretch=1)
        layout.addLayout(edit_buttons)
        layout.addWidget(self.error_label)
        layout.addWidget(self.button_box)

        self.add_button.clicked.connect(self._request_add)
        self.edit_button.clicked.connect(self._request_edit)
        self.remove_button.clicked.connect(self.remove_selected_rule)
        self.button_box.accepted.connect(self.save)
        self.button_box.rejected.connect(self.reject)
        self._refresh_table()

    @property
    def draft_rules(self) -> tuple[ArtistAliasRule, ...]:
        return tuple(self._draft_rules)

    def add_rule(self, rule: ArtistAliasRule) -> None:
        self._draft_rules.append(rule)
        self._refresh_table(select_row=len(self._draft_rules) - 1)

    def edit_selected_rule(self, rule: ArtistAliasRule) -> bool:
        row = self.table.currentRow()
        if not 0 <= row < len(self._draft_rules):
            return False
        self._draft_rules[row] = rule
        self._refresh_table(select_row=row)
        return True

    def remove_selected_rule(self) -> bool:
        row = self.table.currentRow()
        if not 0 <= row < len(self._draft_rules):
            return False
        del self._draft_rules[row]
        next_row = min(row, len(self._draft_rules) - 1)
        self._refresh_table(select_row=next_row)
        return True

    def save(self) -> None:
        validation = validate_artist_alias_rules(self._draft_rules)
        if not validation.is_valid:
            self._show_validation_errors(validation.issues)
            return
        try:
            saved = self.settings_writer.save(validation.normalized_rules)
        except ArtistAliasSettingsError as exc:
            self.error_label.setText("無法儲存藝人別名。")
            self.error_label.setToolTip(f"{exc.code}: {exc}")
            return
        self.saved_rules = saved
        self.accept()

    def _request_add(self) -> None:
        rule = AliasRuleFormDialog.get_rule(self)
        if rule is not None:
            self.add_rule(rule)

    def _request_edit(self) -> None:
        row = self.table.currentRow()
        if not 0 <= row < len(self._draft_rules):
            return
        rule = AliasRuleFormDialog.get_rule(self, self._draft_rules[row])
        if rule is not None:
            self.edit_selected_rule(rule)

    def _refresh_table(self, *, select_row: int = -1) -> None:
        self.table.setRowCount(len(self._draft_rules))
        for row, rule in enumerate(self._draft_rules):
            self.table.setItem(row, 0, QTableWidgetItem(rule.source))
            self.table.setItem(row, 1, QTableWidgetItem(rule.target))
        if 0 <= select_row < self.table.rowCount():
            self.table.selectRow(select_row)
        self.error_label.clear()
        self.error_label.setToolTip("")

    def _show_validation_errors(self, issues) -> None:
        self.error_label.setText(artist_alias_issue_text(issues[0]))
        self.error_label.setToolTip(
            "\n".join(
                f"{issue.code}: {artist_alias_issue_text(issue)}"
                for issue in issues
            )
        )
