"""Minimal versioned persistence for application normalization settings."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol, Sequence

from music_renamer_core import (
    ArtistAliasRule,
    TitleCleanupRule,
    TitleCleanupRuleKind,
    validate_artist_alias_rules,
    validate_title_cleanup_rules,
)

SETTINGS_SCHEMA_VERSION = 3


class ApplicationSettingsError(Exception):
    """A structured, user-presentable settings persistence failure."""

    def __init__(
        self,
        code: str,
        message: str,
        path: Path | None = None,
    ) -> None:
        self.code = code
        self.path = path
        super().__init__(message)


# Compatibility name used by the existing Artist Alias dialog contract.
ArtistAliasSettingsError = ApplicationSettingsError


@dataclass(frozen=True, slots=True)
class ExtractionRuleConfig:
    """Explicit built-in toggles; labels and Python objects are not persisted."""

    artist_quoted_title: bool = False
    title_slash_artist: bool = False

    def __post_init__(self) -> None:
        if (
            type(self.artist_quoted_title) is not bool
            or type(self.title_slash_artist) is not bool
        ):
            raise ValueError("Extraction rule toggles must be bool")


@dataclass(frozen=True, slots=True)
class ApplicationSettings:
    artist_aliases: tuple[ArtistAliasRule, ...] = ()
    title_cleanup_rules: tuple[TitleCleanupRule, ...] = ()
    extraction_rules: ExtractionRuleConfig = ExtractionRuleConfig()


@dataclass(frozen=True, slots=True)
class StartupApplicationSettings:
    settings: ApplicationSettings
    warning: ApplicationSettingsError | None = None


class ArtistAliasSettingsWriter(Protocol):
    def save(
        self, rules: Sequence[ArtistAliasRule]
    ) -> tuple[ArtistAliasRule, ...]: ...


class TitleCleanupSettingsWriter(Protocol):
    def update_title_cleanup_rules(
        self, rules: Sequence[TitleCleanupRule]
    ) -> ApplicationSettings: ...


class ExtractionSettingsWriter(Protocol):
    def update_extraction_rules(
        self, config: ExtractionRuleConfig
    ) -> ApplicationSettings: ...


@dataclass(frozen=True, slots=True)
class StartupAliasSettings:
    """Compatibility view for callers that only consume Artist Alias rules."""

    rules: tuple[ArtistAliasRule, ...]
    warning: ApplicationSettingsError | None = None


def default_settings_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise ApplicationSettingsError(
            "settings_path_unavailable",
            "無法取得 APPDATA，應用程式設定無法永久儲存。",
        )
    root = Path(appdata)
    if not root.is_absolute():
        raise ApplicationSettingsError(
            "settings_path_unavailable",
            "APPDATA 必須是絕對路徑，應用程式設定無法永久儲存。",
        )
    return root / "Music Renamer" / "settings.json"


class ApplicationSettingsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = default_settings_path() if path is None else Path(path)

    def load(self) -> ApplicationSettings:
        if not self.path.exists():
            return ApplicationSettings()
        try:
            text = self.path.read_text(encoding="utf-8")
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ApplicationSettingsError(
                "malformed_json",
                f"應用程式設定含有格式錯誤的 JSON：{exc}",
                self.path,
            ) from exc
        except (OSError, UnicodeError) as exc:
            raise ApplicationSettingsError(
                "settings_read_failed",
                f"無法讀取應用程式設定：{exc}",
                self.path,
            ) from exc

        settings = self._parse_document(document)
        return self._validate(settings, operation="載入")

    def save(self, settings: ApplicationSettings) -> ApplicationSettings:
        normalized = self._validate(settings, operation="儲存")
        # Reject malformed/unsupported existing files rather than losing their data.
        self.load()
        document = {
            "schema_version": SETTINGS_SCHEMA_VERSION,
            "artist_aliases": [
                {"source": rule.source, "target": rule.target}
                for rule in normalized.artist_aliases
            ],
            "title_cleanup_rules": [
                {"type": rule.kind.value, "text": rule.text}
                for rule in normalized.title_cleanup_rules
            ],
            "extraction_rules": {
                "artist_quoted_title": normalized.extraction_rules.artist_quoted_title,
                "title_slash_artist": normalized.extraction_rules.title_slash_artist,
            },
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
            raise ApplicationSettingsError(
                "settings_write_failed",
                f"無法儲存應用程式設定：{exc}",
                self.path,
            ) from exc
        return normalized

    def update_artist_aliases(
        self, rules: Sequence[ArtistAliasRule]
    ) -> ApplicationSettings:
        validation = validate_artist_alias_rules(rules)
        if not validation.is_valid:
            details = "; ".join(
                f"{issue.code}: {issue.message}" for issue in validation.issues
            )
            raise ApplicationSettingsError(
                "invalid_aliases",
                f"藝人別名設定無法儲存：{details}",
                self.path,
            )
        current = self.load()
        return self.save(
            replace(current, artist_aliases=validation.normalized_rules)
        )

    def update_title_cleanup_rules(
        self, rules: Sequence[TitleCleanupRule]
    ) -> ApplicationSettings:
        validation = validate_title_cleanup_rules(rules)
        if not validation.is_valid:
            details = "; ".join(
                f"{issue.code}: {issue.message}" for issue in validation.issues
            )
            raise ApplicationSettingsError(
                "invalid_title_cleanup_rules",
                f"標題清理設定無法儲存：{details}",
                self.path,
            )
        current = self.load()
        return self.save(
            replace(current, title_cleanup_rules=validation.normalized_rules)
        )

    def update_extraction_rules(
        self, config: ExtractionRuleConfig
    ) -> ApplicationSettings:
        if not isinstance(config, ExtractionRuleConfig):
            raise self._shape_error("extraction_rules 必須是 ExtractionRuleConfig。")
        current = self.load()
        return self.save(replace(current, extraction_rules=config))

    def _validate(
        self,
        settings: ApplicationSettings,
        *,
        operation: str,
    ) -> ApplicationSettings:
        if not isinstance(settings.extraction_rules, ExtractionRuleConfig):
            raise self._shape_error("extraction_rules 必須是 ExtractionRuleConfig。")
        alias_validation = validate_artist_alias_rules(settings.artist_aliases)
        if not alias_validation.is_valid:
            details = "; ".join(
                f"{issue.code}: {issue.message}"
                for issue in alias_validation.issues
            )
            raise ApplicationSettingsError(
                "invalid_aliases",
                f"藝人別名設定無法{operation}：{details}",
                self.path,
            )

        title_validation = validate_title_cleanup_rules(
            settings.title_cleanup_rules
        )
        if not title_validation.is_valid:
            details = "; ".join(
                f"{issue.code}: {issue.message}"
                for issue in title_validation.issues
            )
            raise ApplicationSettingsError(
                "invalid_title_cleanup_rules",
                f"標題清理設定無法{operation}：{details}",
                self.path,
            )

        return ApplicationSettings(
            artist_aliases=alias_validation.normalized_rules,
            title_cleanup_rules=title_validation.normalized_rules,
            extraction_rules=settings.extraction_rules,
        )

    def _parse_document(self, document: object) -> ApplicationSettings:
        if not isinstance(document, dict):
            raise self._shape_error("設定檔根節點必須是 JSON 物件。")
        if "schema_version" not in document:
            raise self._shape_error("設定檔缺少 schema_version。")
        version = document["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int):
            raise self._shape_error("schema_version 必須是整數。")
        if version == 1:
            expected_keys = {"schema_version", "artist_aliases"}
        elif version in (2, SETTINGS_SCHEMA_VERSION):
            expected_keys = {
                "schema_version",
                "artist_aliases",
                "title_cleanup_rules",
            }
            if version == SETTINGS_SCHEMA_VERSION:
                expected_keys.add("extraction_rules")
        else:
            raise ApplicationSettingsError(
                "unsupported_schema_version",
                f"不支援的應用程式設定結構版本：{version}",
                self.path,
            )
        if set(document) != expected_keys:
            required = "、".join(sorted(expected_keys))
            raise self._shape_error(f"schema v{version} 設定檔必須包含：{required}。")

        aliases = self._parse_aliases(document["artist_aliases"])
        title_rules = (
            ()
            if version == 1
            else self._parse_title_rules(document["title_cleanup_rules"])
        )
        extraction = ExtractionRuleConfig()
        if version == SETTINGS_SCHEMA_VERSION:
            section = document["extraction_rules"]
            keys = {"artist_quoted_title", "title_slash_artist"}
            if not isinstance(section, dict) or set(section) != keys:
                raise self._shape_error("extraction_rules 必須只包含兩個已知規則開關。")
            if any(type(section[key]) is not bool for key in keys):
                raise self._shape_error("extraction_rules 的值必須是 bool。")
            extraction = ExtractionRuleConfig(**section)
        return ApplicationSettings(aliases, title_rules, extraction)

    def _parse_aliases(self, aliases: object) -> tuple[ArtistAliasRule, ...]:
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

    def _parse_title_rules(
        self, title_rules: object
    ) -> tuple[TitleCleanupRule, ...]:
        if not isinstance(title_rules, list):
            raise self._shape_error("title_cleanup_rules 必須是 JSON 陣列。")
        rules: list[TitleCleanupRule] = []
        for index, item in enumerate(title_rules):
            if not isinstance(item, dict) or set(item) != {"type", "text"}:
                raise self._shape_error(
                    f"title_cleanup_rules[{index}] 必須包含 type 與 text。"
                )
            rule_type = item["type"]
            text = item["text"]
            if not isinstance(rule_type, str) or not isinstance(text, str):
                raise self._shape_error(
                    f"title_cleanup_rules[{index}] 的 type 與 text 必須是字串。"
                )
            try:
                kind = TitleCleanupRuleKind(rule_type)
            except ValueError as exc:
                raise ApplicationSettingsError(
                    "unknown_title_cleanup_rule_type",
                    f"未知的標題清理規則類型：{rule_type}",
                    self.path,
                ) from exc
            rules.append(TitleCleanupRule(kind, text))
        return tuple(rules)

    def _shape_error(self, message: str) -> ApplicationSettingsError:
        return ApplicationSettingsError("invalid_settings_shape", message, self.path)


class ArtistAliasSettingsStore:
    """Compatibility adapter that preserves every non-alias settings section."""

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        application_store: ApplicationSettingsStore | None = None,
    ) -> None:
        self.application_store = application_store or ApplicationSettingsStore(path)

    @property
    def path(self) -> Path:
        return self.application_store.path

    def load(self) -> tuple[ArtistAliasRule, ...]:
        return self.application_store.load().artist_aliases

    def save(
        self, rules: Sequence[ArtistAliasRule]
    ) -> tuple[ArtistAliasRule, ...]:
        return self.application_store.update_artist_aliases(rules).artist_aliases


def load_startup_settings(
    store: ApplicationSettingsStore,
) -> StartupApplicationSettings:
    try:
        return StartupApplicationSettings(store.load())
    except ApplicationSettingsError as exc:
        return StartupApplicationSettings(ApplicationSettings(), exc)


def load_startup_aliases(
    store: ArtistAliasSettingsStore,
) -> StartupAliasSettings:
    """Compatibility startup helper for existing alias-only callers."""

    try:
        return StartupAliasSettings(store.load())
    except ApplicationSettingsError as exc:
        return StartupAliasSettings((), exc)
