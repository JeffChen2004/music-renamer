"""Read-only preview of a validated naming settings import."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

from .naming_import import NamingImportObservation


class NamingImportPreviewDialog(QDialog):
    def __init__(self, observation: NamingImportObservation, parent=None):
        super().__init__(parent)
        self.setWindowTitle("匯入命名設定預覽")

        library = observation.library
        if observation.legacy_version is None:
            source_format = f"Library v{library.schema_version}"
            source_default = library.resolve_template()
            source_default_text = f"來源預設範本：{source_default.display_name} ({source_default.id})"
        else:
            source_format = f"舊版命名設定（Legacy v{observation.legacy_version}）"
            source_default_text = ""

        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setText(
            f"來源檔案：{observation.token.path.name}\n"
            f"設定格式：{source_format}\n"
            f"自訂範本：{len(library.templates)}　藝人別名：{len(library.artist_aliases)}　"
            f"標題清理：{len(library.title_cleanup_rules)}"
            + ("\n來源預設範本：不適用（來源不含預設範本）" if not source_default_text else "")
        )
        layout = QVBoxLayout(self)
        layout.addWidget(self.summary)

        self.template_preview = QPlainTextEdit()
        self.template_preview.setReadOnly(True)
        self.template_preview.setAccessibleName("來源預設範本與自訂範本")
        sections = [source_default_text] if source_default_text else []
        if library.templates:
            sections.append("自訂範本名稱與格式")
            sections.extend(f"{template.display_name}\n{template.template}" for template in library.templates)
        else:
            self.template_preview.setMaximumHeight(self.template_preview.fontMetrics().lineSpacing() * 3)
        self.template_preview.setPlainText("\n\n".join(sections))
        layout.addWidget(self.template_preview, 1)
        self.template_preview.setVisible(bool(sections))

        self.exclusions = QLabel(
            "匯入只會建立命名範本、藝人別名與標題清理規則；其他應用程式設定不會變更。"
        )
        if observation.ignores_extraction:
            self.exclusions.setText(
                "來源檔含有標題擷取選項；這些選項不會套用，將保留目前的標題擷取設定。"
            )
        self.exclusions.setWordWrap(True)
        layout.addWidget(self.exclusions)

        self.template_selector = QComboBox()
        self.template_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.template_selector.setMinimumContentsLength(24)
        self.template_selector.setMaxVisibleItems(12)
        self.template_selector.addItem("請選擇預設範本")
        for template in library.available_templates:
            self.template_selector.addItem(f"{template.display_name} ({template.id})", template.id)
        selection_label = QLabel("匯入後的預設範本：")
        selection_label.setBuddy(self.template_selector)
        layout.addWidget(selection_label)
        layout.addWidget(self.template_selector)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm_button.setText("確認匯入")
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.setEnabled(False)
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.setText("取消")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setDefault(True)
        self.template_selector.currentIndexChanged.connect(
            lambda: self.confirm_button.setEnabled(self.selected_template_id is not None)
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.cancel_button.setFocus()
        self.resize(620, 420 if library.templates else self.sizeHint().height())

    @property
    def selected_template_id(self) -> str | None:
        return self.template_selector.currentData()

    def accept(self) -> None:
        if self.selected_template_id is not None:
            super().accept()
