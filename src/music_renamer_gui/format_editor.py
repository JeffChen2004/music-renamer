"""Small filename-format editor built on the Core template contract."""

from __future__ import annotations

from functools import partial

from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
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

FIELD_LABELS = {
    "artist": "Artist",
    "title": "Title",
    "album": "Album",
    "track_number": "Track number",
    "date": "Date",
    "youtube_id": "YouTube ID",
    "source_url": "Source URL",
    "playlist_title": "Playlist title",
    "playlist_index": "Playlist index",
    "playlist_id": "Playlist ID",
    "source_format_id": "Source format ID",
    "source_codec": "Source codec",
    "source_abr": "Source ABR",
    "source_client": "Source client",
    "source_quality": "Source quality",
    "download_date": "Download date",
}

_ISSUE_MESSAGES = {
    "empty_template": "Enter a filename format.",
    "no_placeholder": "Add at least one metadata field.",
    "unknown_placeholder": "Unknown field in format.",
    "malformed_template": "Malformed template.",
    "unsupported_format_spec": "Format specifications are not supported.",
    "unsupported_conversion": "Field conversions are not supported.",
    "unsupported_attribute_access": "Field attribute access is not supported.",
    "unsupported_index_access": "Field index access is not supported.",
}


class FilenameFormatEditor(QWidget):
    """Edit template text and insert fields without parsing template syntax."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("Filename format")
        self.validation_label = QLabel()
        self.field_buttons: dict[str, QPushButton] = {}

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)

        input_layout = QHBoxLayout()
        input_layout.addWidget(QLabel("Filename format:"))
        input_layout.addWidget(self.template_edit, stretch=1)
        root_layout.addLayout(input_layout)
        root_layout.addWidget(self.validation_label)

        root_layout.addWidget(QLabel("Available fields:"))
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

        self.more_fields_button = QPushButton("More fields…")
        self.more_fields_button.setCheckable(True)
        root_layout.addWidget(self.more_fields_button)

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
            "Original .opus / .m4a extension is preserved automatically.\n"
            "Examples: {artist} - {title}  ·  【{artist}】 {title}  ·  "
            "{track_number}. 【{artist}】 {title}"
        )
        self.help_label.setWordWrap(True)
        root_layout.addWidget(self.help_label)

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

    def set_validation(self, validation: TemplateValidationResult) -> None:
        if validation.is_valid:
            self.validation_label.setText("Valid format")
            self.validation_label.setToolTip("")
            return
        issue = validation.issues[0]
        self.validation_label.setText(
            _ISSUE_MESSAGES.get(issue.code, "Invalid filename format.")
        )
        self.validation_label.setToolTip(
            "\n".join(
                f"{item.code}: {item.message}" for item in validation.issues
            )
        )

    def set_editor_enabled(self, enabled: bool) -> None:
        self.template_edit.setEnabled(enabled)
        self.more_fields_button.setEnabled(enabled)
        for button in self.field_buttons.values():
            button.setEnabled(enabled)
