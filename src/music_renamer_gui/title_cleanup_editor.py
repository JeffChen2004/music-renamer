"""Small ordered editor for deterministic title cleanup rules."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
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

from music_renamer_core import (
    TitleCleanupRule,
    TitleCleanupRuleKind,
    validate_title_cleanup_rules,
)

from .settings import ApplicationSettingsError, TitleCleanupSettingsWriter


RULE_KIND_LABELS = {
    TitleCleanupRuleKind.REMOVE_PREFIX: "移除開頭文字",
    TitleCleanupRuleKind.REMOVE_SUFFIX: "移除結尾文字",
}

RULE_ISSUE_MESSAGES = {
    "empty_text": "規則文字不可為空白。",
    "whitespace_text": "規則文字不可只包含空白字元。",
    "duplicate_rule": "不可加入重複的同類型規則。",
}


def title_cleanup_issue_text(issue) -> str:
    return RULE_ISSUE_MESSAGES.get(issue.code, issue.message)


class TitleCleanupRuleFormDialog(QDialog):
    def __init__(
        self,
        rule: TitleCleanupRule | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("標題清理規則")
        self.kind_combo = QComboBox()
        for kind in TitleCleanupRuleKind:
            self.kind_combo.addItem(RULE_KIND_LABELS[kind], kind.value)
        if rule is not None:
            index = self.kind_combo.findData(rule.kind.value)
            self.kind_combo.setCurrentIndex(index)
        self.text_edit = QLineEdit("" if rule is None else rule.text)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)

        form = QFormLayout()
        form.addRow("類型：", self.kind_combo)
        form.addRow("文字：", self.text_edit)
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
    def rule(self) -> TitleCleanupRule:
        kind = TitleCleanupRuleKind(self.kind_combo.currentData())
        return TitleCleanupRule(kind, self.text_edit.text())

    def _validate_and_accept(self) -> None:
        validation = validate_title_cleanup_rules((self.rule,))
        if not validation.is_valid:
            self.error_label.setText(title_cleanup_issue_text(validation.issues[0]))
            return
        self.accept()

    @classmethod
    def get_rule(
        cls,
        parent: QWidget,
        rule: TitleCleanupRule | None = None,
    ) -> TitleCleanupRule | None:
        dialog = cls(rule, parent)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.rule


class TitleCleanupDialog(QDialog):
    def __init__(
        self,
        rules: Sequence[TitleCleanupRule],
        settings_writer: TitleCleanupSettingsWriter,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("標題清理")
        self.resize(720, 440)
        self.settings_writer = settings_writer
        self._draft_rules = list(rules)
        self.saved_rules: tuple[TitleCleanupRule, ...] | None = None

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(("類型", "文字"))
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
        self.up_button = QPushButton("上移")
        self.down_button = QPushButton("下移")
        edit_buttons = QHBoxLayout()
        for button in (
            self.add_button,
            self.edit_button,
            self.remove_button,
            self.up_button,
            self.down_button,
        ):
            edit_buttons.addWidget(button)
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
        layout.addWidget(QLabel("標題清理規則（依表格順序執行）"))
        layout.addWidget(self.table, stretch=1)
        layout.addLayout(edit_buttons)
        layout.addWidget(self.error_label)
        layout.addWidget(self.button_box)

        self.add_button.clicked.connect(self._request_add)
        self.edit_button.clicked.connect(self._request_edit)
        self.remove_button.clicked.connect(self.remove_selected_rule)
        self.up_button.clicked.connect(self.move_selected_up)
        self.down_button.clicked.connect(self.move_selected_down)
        self.table.itemSelectionChanged.connect(self._update_action_state)
        self.button_box.accepted.connect(self.save)
        self.button_box.rejected.connect(self.reject)
        self._refresh_table()

    @property
    def draft_rules(self) -> tuple[TitleCleanupRule, ...]:
        return tuple(self._draft_rules)

    def add_rule(self, rule: TitleCleanupRule) -> None:
        self._draft_rules.append(rule)
        self._refresh_table(select_row=len(self._draft_rules) - 1)

    def edit_selected_rule(self, rule: TitleCleanupRule) -> bool:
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
        self._refresh_table(select_row=min(row, len(self._draft_rules) - 1))
        return True

    def move_selected_up(self) -> bool:
        row = self.table.currentRow()
        if not 0 < row < len(self._draft_rules):
            return False
        self._draft_rules[row - 1], self._draft_rules[row] = (
            self._draft_rules[row],
            self._draft_rules[row - 1],
        )
        self._refresh_table(select_row=row - 1)
        return True

    def move_selected_down(self) -> bool:
        row = self.table.currentRow()
        if not 0 <= row < len(self._draft_rules) - 1:
            return False
        self._draft_rules[row], self._draft_rules[row + 1] = (
            self._draft_rules[row + 1],
            self._draft_rules[row],
        )
        self._refresh_table(select_row=row + 1)
        return True

    def save(self) -> None:
        validation = validate_title_cleanup_rules(self._draft_rules)
        if not validation.is_valid:
            self._show_validation_errors(validation.issues)
            return
        try:
            settings = self.settings_writer.update_title_cleanup_rules(
                validation.normalized_rules
            )
        except ApplicationSettingsError as exc:
            self.error_label.setText("無法儲存標題清理設定。")
            self.error_label.setToolTip(f"{exc.code}: {exc}")
            return
        self.saved_rules = settings.title_cleanup_rules
        self.accept()

    def _request_add(self) -> None:
        rule = TitleCleanupRuleFormDialog.get_rule(self)
        if rule is not None:
            self.add_rule(rule)

    def _request_edit(self) -> None:
        row = self.table.currentRow()
        if not 0 <= row < len(self._draft_rules):
            return
        rule = TitleCleanupRuleFormDialog.get_rule(
            self,
            self._draft_rules[row],
        )
        if rule is not None:
            self.edit_selected_rule(rule)

    def _refresh_table(self, *, select_row: int = -1) -> None:
        self.table.setRowCount(len(self._draft_rules))
        for row, rule in enumerate(self._draft_rules):
            self.table.setItem(row, 0, QTableWidgetItem(RULE_KIND_LABELS[rule.kind]))
            self.table.setItem(row, 1, QTableWidgetItem(rule.text))
        if 0 <= select_row < self.table.rowCount():
            self.table.selectRow(select_row)
        self.error_label.clear()
        self.error_label.setToolTip("")
        self._update_action_state()

    def _update_action_state(self) -> None:
        row = self.table.currentRow()
        selected = 0 <= row < len(self._draft_rules)
        self.edit_button.setEnabled(selected)
        self.remove_button.setEnabled(selected)
        self.up_button.setEnabled(selected and row > 0)
        self.down_button.setEnabled(
            selected and row < len(self._draft_rules) - 1
        )

    def _show_validation_errors(self, issues) -> None:
        self.error_label.setText(title_cleanup_issue_text(issues[0]))
        self.error_label.setToolTip(
            "\n".join(
                f"{issue.code}: {title_cleanup_issue_text(issue)}"
                for issue in issues
            )
        )
