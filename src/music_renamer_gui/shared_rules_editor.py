"""Working rows only. The Manager/Core own validation, drafts and persistence."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QHBoxLayout, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from music_renamer_core.normalization import ArtistAliasRule, TitleCleanupRule, TitleCleanupRuleKind


class SharedRulesEditor(QWidget):
    changed = Signal()

    def __init__(self, *, cleanup=False, parent=None):
        super().__init__(parent)
        self.cleanup = cleanup
        self._syncing = False
        self.edit_key = None
        self.table = QTableWidget(0, 2, self)
        self.table.setHorizontalHeaderLabels(("類型", "文字") if cleanup else ("原始藝人名稱", "標準藝人名稱"))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("依表格順序執行；空白也是規則文字的一部分。" if cleanup else
                               "NFC 完全相符、區分大小寫、單次替換；不自動排序或去重。"))
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.add_button = QPushButton("新增")
        self.remove_button = QPushButton("刪除")
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        self.add_button.clicked.connect(self.add_rule)
        self.remove_button.clicked.connect(self.remove_selected_rule)
        if cleanup:
            self.up_button = QPushButton("上移")
            self.down_button = QPushButton("下移")
            buttons.addWidget(self.up_button)
            buttons.addWidget(self.down_button)
            self.up_button.clicked.connect(self.move_selected_up)
            self.down_button.clicked.connect(self.move_selected_down)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addWidget(QLabel("直接編輯表格；保存時會一併驗證各頁的修改。"))
        self.table.itemChanged.connect(self._edited)
        self.table.itemSelectionChanged.connect(self._update_actions)
        self._update_actions()

    @property
    def rules(self):
        if self.cleanup:
            return tuple(TitleCleanupRule(TitleCleanupRuleKind(self.table.cellWidget(row, 0).currentData()),
                                         self.table.item(row, 1).text()) for row in range(self.table.rowCount()))
        return tuple(ArtistAliasRule(self.table.item(row, 0).text(), self.table.item(row, 1).text())
                     for row in range(self.table.rowCount()))

    def set_rules(self, rules, *, selected=-1):
        """Programmatic sync, including invalid working strings; no edit signal."""
        self._syncing = True
        try:
            with QSignalBlocker(self.table):
                self.table.setRowCount(0)
                self.table.setRowCount(len(rules))
                for row, rule in enumerate(rules):
                    if self.cleanup:
                        combo = QComboBox(self.table)
                        combo.addItem("移除開頭文字", TitleCleanupRuleKind.REMOVE_PREFIX.value)
                        combo.addItem("移除結尾文字", TitleCleanupRuleKind.REMOVE_SUFFIX.value)
                        combo.setCurrentIndex(combo.findData(rule.kind.value))
                        combo.currentIndexChanged.connect(self._edited)
                        self.table.setCellWidget(row, 0, combo)
                        self.table.setItem(row, 1, QTableWidgetItem(rule.text))
                    else:
                        self.table.setItem(row, 0, QTableWidgetItem(rule.source))
                        self.table.setItem(row, 1, QTableWidgetItem(rule.target))
                if 0 <= selected < len(rules):
                    self.table.selectRow(selected)
        finally:
            self._syncing = False
        self._update_actions()

    def _edited(self, *args):
        if not self._syncing:
            item = args[0] if args and isinstance(args[0], QTableWidgetItem) else None
            self.edit_key = (item.row(), item.column()) if item is not None else None
            self.changed.emit()

    def _replace_rows(self, rules, selected):
        self.set_rules(rules, selected=selected)
        self.edit_key = None
        self.changed.emit()

    def add_rule(self):
        if not self.isEnabled():
            return
        rules = self.rules
        rule = TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, "") if self.cleanup else ArtistAliasRule("", "")
        self._replace_rows(rules + (rule,), len(rules))

    def remove_selected_rule(self):
        row, rules = self.table.currentRow(), self.rules
        if self.isEnabled() and 0 <= row < len(rules):
            self._replace_rows(rules[:row] + rules[row + 1:], min(row, len(rules) - 2))

    def move_selected_up(self):
        self._move(-1)

    def move_selected_down(self):
        self._move(1)

    def _move(self, offset):
        row, rules = self.table.currentRow(), list(self.rules)
        target = row + offset
        if self.isEnabled() and 0 <= row < len(rules) and 0 <= target < len(rules):
            rules[row], rules[target] = rules[target], rules[row]
            self._replace_rows(tuple(rules), target)

    def _update_actions(self):
        row, count = self.table.currentRow(), self.table.rowCount()
        self.remove_button.setEnabled(0 <= row < count)
        if self.cleanup:
            self.up_button.setEnabled(0 < row < count)
            self.down_button.setEnabled(0 <= row < count - 1)
