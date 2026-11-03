"""Small filename-format editor built on the Core template contract."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import Qt

from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from music_renamer_core import (
    SUPPORTED_TEMPLATE_FIELDS,
    TemplateValidationResult,
)


COMMON_TEMPLATE_FIELDS = (
    "artist",
    "title",
    "album",
    "track_number",
    "date",
    "playlist_title",
    "playlist_index",
)

BRACKET_PAIRS = (
    ("【 】", "【", "】"),
    ("[ ]", "[", "]"),
    ("( )", "(", ")"),
    ("「 」", "「", "」"),
    ("『 』", "『", "』"),
)

OPTIONAL_OPENING = "{% optional %}"
OPTIONAL_CLOSING = "{% endoptional %}"

FIELD_LABELS = {
    "artist": "藝人",
    "title": "標題",
    "album": "專輯",
    "track_number": "曲目編號",
    "date": "日期",
    "youtube_id": "YouTube ID",
    "source_url": "來源網址",
    "playlist_title": "播放清單標題",
    "playlist_index": "播放清單序號",
    "playlist_id": "播放清單 ID",
    "source_format_id": "來源格式 ID",
    "source_codec": "來源編碼",
    "source_abr": "來源位元率",
    "source_client": "來源用戶端",
    "source_quality": "來源品質",
    "download_date": "下載日期",
    "version": "Version",
    "performer": "Performer",
    "media_type": "Media type",
    "title_artist": "Title artist",
}

_ISSUE_MESSAGES = {
    "empty_template": "請輸入檔名格式。",
    "no_placeholder": "請加入至少一個中繼資料欄位。",
    "unknown_placeholder": "格式中含有未知欄位。",
    "malformed_template": "格式語法不正確。",
    "unsupported_format_spec": "不支援格式規格。",
    "unsupported_conversion": "不支援欄位轉換。",
    "unsupported_attribute_access": "不支援欄位屬性存取。",
    "unsupported_index_access": "不支援欄位索引存取。",
    "malformed_optional_syntax": "Optional 語法格式不正確。",
    "unexpected_optional_end": "發現多餘的 Optional 結束標記。",
    "unterminated_optional_segment": "Optional 區段沒有正確結束。",
    "nested_optional_not_supported": "Optional 區段目前不支援巢狀使用。",
    "optional_segment_no_placeholder": "Optional 區段內至少需要一個欄位。",
    "optional_template_has_no_base": "檔名格式不能只有 Optional 區段。",
}


class FilenameFormatEditor(QWidget):
    """Edit template text and insert fields without parsing template syntax."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("檔名格式")
        self.validation_label = QLabel()
        self.field_buttons: dict[str, QPushButton] = {}
        self.bracket_buttons: dict[str, QPushButton] = {}
        self.optional_button = QPushButton("Optional")
        self.optional_button.setObjectName("template_optional_segment")
        self.optional_button.setToolTip(
            "將選取內容包成 Optional 區段；請一起選取前導空格、括號或分隔符號。"
        )
        self.optional_button.clicked.connect(self.insert_optional_segment)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)

        input_layout = QHBoxLayout()
        input_layout.addWidget(QLabel("檔名格式："))
        input_layout.addWidget(self.template_edit, stretch=1)
        root_layout.addLayout(input_layout)
        root_layout.addWidget(self.validation_label)

        root_layout.addWidget(QLabel("可用欄位："))
        common_layout = QGridLayout()
        self._add_field_buttons(
            common_layout,
            tuple(
                field
                for field in COMMON_TEMPLATE_FIELDS
                if field in SUPPORTED_TEMPLATE_FIELDS
            ),
        )
        root_layout.addLayout(common_layout)

        bracket_layout = QHBoxLayout()
        bracket_layout.addWidget(QLabel("常用括號："))
        for label, opening, closing in BRACKET_PAIRS:
            button = QPushButton(label)
            button.clicked.connect(
                partial(self.insert_brackets, opening, closing)
            )
            self.bracket_buttons[opening + closing] = button
            bracket_layout.addWidget(button)
        bracket_layout.addWidget(self.optional_button)
        bracket_layout.addStretch(1)
        root_layout.addLayout(bracket_layout)

        self.more_fields_button = QPushButton("更多欄位…")
        self.more_fields_button.setCheckable(True)
        help_row = QHBoxLayout()
        help_row.addWidget(self.more_fields_button)
        self.help_button = QPushButton("ℹ")
        self.help_button.setAccessibleName("檔名格式說明")
        self.help_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        help_row.addWidget(self.help_button)
        help_row.addStretch(1)
        root_layout.addLayout(help_row)

        self.more_fields_widget = QWidget()
        more_layout = QGridLayout(self.more_fields_widget)
        more_layout.setContentsMargins(0, 0, 0, 0)
        self._add_field_buttons(
            more_layout,
            tuple(
                field
                for field in SUPPORTED_TEMPLATE_FIELDS
                if field not in COMMON_TEMPLATE_FIELDS
            ),
        )
        self.more_fields_widget.setVisible(False)
        self.more_fields_button.toggled.connect(self.more_fields_widget.setVisible)
        root_layout.addWidget(self.more_fields_widget)

        self.help_label = QLabel(
            "原始 .opus / .m4a 副檔名會自動保留。\n"
            "範例：{artist} - {title}  ·  【{artist}】 {title}  ·  "
            "{track_number}. 【{artist}】 {title}\n"
            "Optional：{title}{% optional %} ({album}){% endoptional %}  ·  "
            "有專輯時為 Title (Album)，缺少專輯時為 Title。"
            "請將前導空格、括號與分隔符號一起放入 Optional 區段。"
        )
        self.help_label.setWordWrap(True)
        self.help_label.hide()
        self.help_button.setToolTip(self.help_label.text())
        self.help_button.clicked.connect(lambda: QToolTip.showText(
            self.help_button.mapToGlobal(self.help_button.rect().bottomLeft()),
            self.help_label.text(), self.help_button))

    def _add_field_buttons(
        self,
        layout: QGridLayout,
        field_names: tuple[str, ...],
    ) -> None:
        for index, field_name in enumerate(field_names):
            label = FIELD_LABELS.get(
                field_name,
                field_name.replace("_", " ").capitalize(),
            )
            button = QPushButton(label)
            button.setObjectName(f"template_field_{field_name}")
            button.clicked.connect(partial(self.insert_field, field_name))
            self.field_buttons[field_name] = button
            layout.addWidget(button, index // 4, index % 4)

    def insert_field(self, field_name: str) -> None:
        self.template_edit.insert("{" + field_name + "}")
        self.template_edit.setFocus()

    def insert_brackets(self, opening: str, closing: str) -> None:
        text = self.template_edit.text()
        selection_start = self.template_edit.selectionStart()
        if selection_start >= 0:
            selected = self.template_edit.selectedText()
            selection_end = selection_start + len(selected)
            updated = (
                text[:selection_start]
                + opening
                + selected
                + closing
                + text[selection_end:]
            )
            cursor_position = (
                selection_start + len(opening) + len(selected) + len(closing)
            )
        else:
            insertion_point = self.template_edit.cursorPosition()
            updated = (
                text[:insertion_point]
                + opening
                + closing
                + text[insertion_point:]
            )
            cursor_position = insertion_point + len(opening)

        self.template_edit.setText(updated)
        self.template_edit.setCursorPosition(cursor_position)
        self.template_edit.setFocus()

    def insert_optional_segment(self) -> None:
        text = self.template_edit.text()
        selection_start = self.template_edit.selectionStart()
        if selection_start >= 0:
            selected = self.template_edit.selectedText()
            selection_end = selection_start + len(selected)
            updated = (
                text[:selection_start]
                + OPTIONAL_OPENING
                + selected
                + OPTIONAL_CLOSING
                + text[selection_end:]
            )
            cursor_position = (
                selection_start
                + len(OPTIONAL_OPENING)
                + len(selected)
                + len(OPTIONAL_CLOSING)
            )
        else:
            insertion_point = self.template_edit.cursorPosition()
            updated = (
                text[:insertion_point]
                + OPTIONAL_OPENING
                + OPTIONAL_CLOSING
                + text[insertion_point:]
            )
            cursor_position = insertion_point + len(OPTIONAL_OPENING)

        self.template_edit.setText(updated)
        self.template_edit.setCursorPosition(cursor_position)
        self.template_edit.setFocus()

    def set_validation(self, validation: TemplateValidationResult) -> None:
        if validation.is_valid:
            self.validation_label.setText("格式有效")
            self.validation_label.setToolTip("")
            return
        issue = validation.issues[0]
        self.validation_label.setText(
            _ISSUE_MESSAGES.get(issue.code, "檔名格式無效。")
        )
        self.validation_label.setToolTip(
            "\n".join(
                f"{item.code}: {_ISSUE_MESSAGES.get(item.code, item.message)}"
                for item in validation.issues
            )
        )

    def set_editor_enabled(self, enabled: bool) -> None:
        self.template_edit.setEnabled(enabled)
        self.more_fields_button.setEnabled(enabled)
        for button in self.field_buttons.values():
            button.setEnabled(enabled)
        for button in self.bracket_buttons.values():
            button.setEnabled(enabled)
        self.optional_button.setEnabled(enabled)
