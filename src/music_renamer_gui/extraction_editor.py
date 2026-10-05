"""Small persistence-first dialog for the two built-in extraction rules."""

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from .settings import (
    ApplicationSettingsError,
    ExtractionRuleConfig,
    ExtractionSettingsWriter,
)


class ExtractionSettingsDialog(QDialog):
    def __init__(
        self,
        config: ExtractionRuleConfig,
        settings_writer: ExtractionSettingsWriter,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("標題擷取規則")
        self.settings_writer = settings_writer
        self.saved_config: ExtractionRuleConfig | None = None
        self.quote_checkbox = QCheckBox("Artist「Title」")
        self.slash_checkbox = QCheckBox("Title ⧸ Artist")
        self.quote_checkbox.setChecked(config.artist_quoted_title)
        self.slash_checkbox.setChecked(config.title_slash_artist)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.button_box.button(QDialogButtonBox.StandardButton.Save).setText("儲存")
        self.button_box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("只在格式完全符合時套用；不修改音訊中繼資料。"))
        layout.addWidget(self.quote_checkbox)
        layout.addWidget(QLabel("例：トゲナシトゲアリ「偽りの理」 → 偽りの理"))
        layout.addWidget(self.slash_checkbox)
        layout.addWidget(QLabel("例：名無声 ⧸ MyGO!!!!! → 名無声"))
        layout.addWidget(self.error_label)
        layout.addWidget(self.button_box)
        self.button_box.accepted.connect(self.save)
        self.button_box.rejected.connect(self.reject)

    def save(self) -> None:
        candidate = ExtractionRuleConfig(
            self.quote_checkbox.isChecked(), self.slash_checkbox.isChecked()
        )
        try:
            settings = self.settings_writer.update_extraction_rules(candidate)
        except ApplicationSettingsError as exc:
            self.error_label.setText("無法儲存標題擷取設定。")
            self.error_label.setToolTip(f"{exc.code}: {exc}")
            return
        self.saved_config = settings.extraction_rules
        self.accept()
