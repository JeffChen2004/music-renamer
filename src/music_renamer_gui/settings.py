"""Minimal application-level persistence for artist alias rules."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

from music_renamer_core import (
    ArtistAliasRule,
    validate_artist_alias_rules,
)

from .controller import artist_alias_issue_text


SETTINGS_SCHEMA_VERSION = 1


class ArtistAliasSettingsError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        path: Path | None = None,
    ) -> None:
        self.code = code
        self.path = path
        super().__init__(message)


class ArtistAliasSettingsWriter(Protocol):
    def save(
        self, rules: Sequence[ArtistAliasRule]
    ) -> tuple[ArtistAliasRule, ...]: ...


@dataclass(frozen=True, slots=True)
class StartupAliasSettings:
    rules: tuple[ArtistAliasRule, ...]
    warning: ArtistAliasSettingsError | None = None


def default_settings_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise ArtistAliasSettingsError(
            "settings_path_unavailable",
            "無法取得 APPDATA，藝人別名設定無法永久儲存。",
        )
    root = Path(appdata)
    if not root.is_absolute():
        raise ArtistAliasSettingsError(
            "settings_path_unavailable",
            "APPDATA 必須是絕對路徑，藝人別名設定無法永久儲存。",
        )
    return root / "Music Renamer" / "settings.json"


class ArtistAliasSettingsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = default_settings_path() if path is None else Path(path)

    def load(self) -> tuple[ArtistAliasRule, ...]:
        if not self.path.exists():
            return ()
        try:
            text = self.path.read_text(encoding="utf-8")
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ArtistAliasSettingsError(
                "malformed_json",
                f"藝人別名設定含有格式錯誤的 JSON：{exc}",
                self.path,
            ) from exc
        except (OSError, UnicodeError) as exc:
            raise ArtistAliasSettingsError(
                "settings_read_failed",
                f"無法讀取藝人別名設定：{exc}",
                self.path,
            ) from exc

        rules = self._parse_document(document)
        validation = validate_artist_alias_rules(rules)
        if not validation.is_valid:
            details = "; ".join(
                f"{issue.code}: {artist_alias_issue_text(issue)}"
                for issue in validation.issues
            )
            raise ArtistAliasSettingsError(
                "invalid_aliases",
                f"藝人別名設定無效：{details}",
                self.path,
            )
        return validation.normalized_rules

    def save(
        self, rules: Sequence[ArtistAliasRule]
    ) -> tuple[ArtistAliasRule, ...]:
        validation = validate_artist_alias_rules(rules)
        if not validation.is_valid:
            details = "; ".join(
                f"{issue.code}: {artist_alias_issue_text(issue)}"
                for issue in validation.issues
            )
            raise ArtistAliasSettingsError(
                "invalid_aliases",
                f"藝人別名未儲存：{details}",
                self.path,
            )
        normalized = validation.normalized_rules
        document = {
            "schema_version": SETTINGS_SCHEMA_VERSION,
            "artist_aliases": [
                {"source": rule.source, "target": rule.target}
                for rule in normalized
            ],
        }
        serialized = json.dumps(
            document,
            ensure_ascii=False,
            indent=2,
        ) + "\n"

        temporary_path: Path | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                dir=self.path.parent,
                prefix=".music-renamer-settings-",
                suffix=".tmp",
            )
            temporary_path = Path(temporary_name)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as file:
                file.write(serialized)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary_path, self.path)
        except OSError as exc:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise ArtistAliasSettingsError(
                "settings_write_failed",
                f"無法儲存藝人別名設定：{exc}",
                self.path,
            ) from exc
        return normalized

    def _parse_document(self, document: object) -> tuple[ArtistAliasRule, ...]:
        if not isinstance(document, dict):
            raise self._shape_error("設定檔根節點必須是 JSON 物件。")
        if set(document) != {"schema_version", "artist_aliases"}:
            raise self._shape_error(
                "設定檔只能包含 schema_version 與 artist_aliases。"
            )
        version = document["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int):
            raise self._shape_error("schema_version 必須是整數。")
        if version != SETTINGS_SCHEMA_VERSION:
            raise ArtistAliasSettingsError(
                "unsupported_schema_version",
                f"不支援的藝人別名設定結構版本：{version}",
                self.path,
            )

        aliases = document["artist_aliases"]
        if not isinstance(aliases, list):
            raise self._shape_error("artist_aliases 必須是 JSON 陣列。")
        rules: list[ArtistAliasRule] = []
        for index, item in enumerate(aliases):
            if not isinstance(item, dict) or set(item) != {"source", "target"}:
                raise self._shape_error(
                    f"artist_aliases[{index}] 必須包含 source 與 target。"
                )
            source = item["source"]
            target = item["target"]
            if not isinstance(source, str) or not isinstance(target, str):
                raise self._shape_error(
                    f"artist_aliases[{index}] 的 source 與 target 必須是字串。"
                )
            rules.append(ArtistAliasRule(source, target))
        return tuple(rules)

    def _shape_error(self, message: str) -> ArtistAliasSettingsError:
        return ArtistAliasSettingsError("invalid_settings_shape", message, self.path)


def load_startup_aliases(
    store: ArtistAliasSettingsStore,
) -> StartupAliasSettings:
    try:
        return StartupAliasSettings(store.load())
    except ArtistAliasSettingsError as exc:
        return StartupAliasSettings((), exc)
