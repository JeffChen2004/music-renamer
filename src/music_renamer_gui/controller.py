"""Qt-independent application state and UI policy for the desktop shell."""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from .settings import ExtractionRuleConfig
from music_renamer_core.naming_library_store import LoadedNamingLibrary

from music_renamer_core import (
    ArtistAliasRule,
    ArtistAliasRuleSetError,
    ExecutionResult,
    FinalLocation,
    ForwardState,
    PreflightResult,
    RenamePlan,
    RenameStatus,
    TemplateValidationResult,
    TitleCleanupRule,
    TitleCleanupRuleSetError,
    TransactionOutcome,
    UndoExecutor,
    UndoOutcome,
    UndoResult,
    UndoState,
    ValidationIssue,
    validate_artist_alias_rules,
    validate_filename_template,
    validate_title_cleanup_rules,
)
from music_renamer_core.pathing import exact_path_key

if TYPE_CHECKING:
    from .settings import ApplicationSettings
    from .workers import (
        ExecutionRequest,
        ExecutionWorkerResult,
        PreflightRequest,
        PreflightWorkerResult,
        ScanRequest,
        ScanResult,
        UndoRequest,
        UndoWorkerResult,
    )


DEFAULT_TEMPLATE = "{artist} - {title}"

VALIDATION_ISSUE_MESSAGES = {
    "unsupported_extension": "不支援的音訊格式",
    "metadata_read_failed": "無法讀取中繼資料",
    "source_changed_during_metadata_read": "讀取中繼資料時來源檔案已變更",
    "metadata_normalization_failed": "中繼資料正規化失敗",
    "normalized_title_empty": "標題清理後不可為空白",
    "filename_generation_failed": "無法產生新檔名",
    "duplicate_source": "重新命名計畫中有重複的來源檔案",
    "duplicate_physical_source": "不同來源路徑指向同一個實體檔案",
    "duplicate_destination": "重新命名計畫中有重複的目標檔名",
    "destination_check_failed": "無法檢查目標路徑",
    "unrelated_destination_exists": "目標檔案已存在",
    "plan_item_error": "重新命名計畫包含錯誤項目",
    "source_not_absolute": "來源路徑不是絕對路徑",
    "destination_not_absolute": "目標路徑不是絕對路徑",
    "extension_changed": "不可變更音訊副檔名",
    "source_identity_missing": "缺少來源檔案識別資訊",
    "source_replaced": "來源檔案已被替換",
    "source_size_changed": "來源檔案大小已變更",
    "source_mtime_changed": "來源檔案修改時間已變更",
    "destination_missing_from_plan": "重新命名計畫缺少目標路徑",
    "cross_directory_rename": "不支援跨資料夾重新命名",
    "destination_parent_missing": "目標資料夾不存在",
    "destination_parent_stat_failed": "無法檢查目標資料夾",
    "destination_parent_link": "目標資料夾不可為符號連結或 reparse point",
    "destination_parent_not_directory": "目標父路徑不是資料夾",
    "cross_filesystem_rename": "不支援跨檔案系統重新命名",
    "undo_destination_missing": "改名後的檔案已不在原先記錄的位置",
    "undo_destination_identity_changed": "已重新命名的檔案發生變更",
    "undo_source_occupied": "原始檔名已被其他項目佔用",
}

WARNING_MESSAGES = {
    "Filename was adjusted for Windows compatibility": "檔名已調整為 Windows 相容格式",
}

ARTIST_ALIAS_ISSUE_MESSAGES = {
    "empty_source": "原始藝人名稱不可空白。",
    "empty_target": "標準藝人名稱不可空白。",
    "self_alias": "原始藝人名稱與標準藝人名稱不可相同。",
    "duplicate_source": "同一個原始藝人名稱不可對應到不同名稱。",
    "alias_cycle": "藝人別名不可形成循環。",
    "alias_chain": "藝人別名不可串接多層規則。",
}


def validation_issue_text(issue: ValidationIssue) -> str:
    return VALIDATION_ISSUE_MESSAGES.get(issue.code, issue.message)


def _location_warning(
    observations: Iterable[tuple[FinalLocation, FinalLocation | None]],
) -> str:
    observations = tuple(observations)
    notices = []
    if any(actual is FinalLocation.UNKNOWN for actual, _ in observations):
        notices.append("無法確認部分檔案目前的位置")
    if any(actual is FinalLocation.MISSING for actual, _ in observations):
        notices.append("在已知路徑找不到部分檔案")
    if any(
        expected is not None
        and actual not in (expected, FinalLocation.UNKNOWN, FinalLocation.MISSING)
        for actual, expected in observations
    ):
        notices.append("部分檔案的位置與預期不符")
    return "；".join(notices) + "。請先檢查檔案狀態。" if notices else ""


def rename_location_warning(result: ExecutionResult) -> str:
    expected = {
        TransactionOutcome.SUCCEEDED: FinalLocation.DESTINATION,
        TransactionOutcome.FAILED_ROLLED_BACK: FinalLocation.SOURCE,
    }.get(result.outcome)
    return _location_warning(
        (
            operation.final_location,
            FinalLocation.SOURCE
            if operation.forward_state is ForwardState.NOT_APPLICABLE
            else expected,
        )
        for operation in result.operations
    )


def undo_location_warning(result: UndoResult) -> str:
    expected = {
        UndoOutcome.SUCCEEDED: FinalLocation.SOURCE,
        UndoOutcome.FAILED_RESTORED: FinalLocation.DESTINATION,
    }.get(result.outcome)
    return _location_warning(
        (
            operation.final_location,
            FinalLocation.SOURCE if operation.undo_state is UndoState.NOT_APPLICABLE else expected,
        )
        for operation in result.operations
    )


def _rejection_text(action: str, issues: tuple[ValidationIssue, ...]) -> str:
    reason = f"：{validation_issue_text(issues[0])}" if issues else ""
    return f"{action}未執行，執行前檢查未通過{reason}。"


def rename_result_text(result: ExecutionResult) -> str:
    if result.outcome is TransactionOutcome.NO_OP:
        return "沒有檔案需要重新命名。"
    if result.outcome is TransactionOutcome.PREFLIGHT_REJECTED:
        return _rejection_text("重新命名", result.preflight_issues)

    warning = rename_location_warning(result)
    if result.outcome is TransactionOutcome.SUCCEEDED:
        if warning:
            return "重新命名操作已結束，" + warning
        committed = sum(op.forward_state is ForwardState.COMMITTED for op in result.operations)
        return f"已成功重新命名 {committed} 個檔案。"
    if result.outcome is TransactionOutcome.FAILED_ROLLED_BACK:
        return "重新命名失敗；已盡力回復檔案。" + warning
    return "重新命名失敗且回復不完整，請檢查檔案位置。" + warning


def undo_result_text(result: UndoResult) -> str:
    if result.outcome is UndoOutcome.PREFLIGHT_REJECTED:
        return _rejection_text("復原", result.preflight_issues)

    warning = undo_location_warning(result)
    if result.outcome is UndoOutcome.SUCCEEDED:
        return "復原操作已結束，" + warning if warning else "復原已成功完成。"
    if result.outcome is UndoOutcome.FAILED_RESTORED:
        if warning:
            return "復原失敗，已嘗試恢復為重新命名後的狀態。" + warning
        return "復原失敗，但已恢復為重新命名後的狀態；您可以再次嘗試復原。"
    return "復原失敗且復原補償不完整，請手動檢查檔案。" + warning


def _has_undo_record(result: ExecutionResult) -> bool:
    """Check recorded prerequisites. Core still admits Undo against the live filesystem."""
    if result.outcome is not TransactionOutcome.SUCCEEDED or rename_location_warning(result):
        return False
    committed = [op for op in result.operations if op.forward_state is ForwardState.COMMITTED]
    return bool(committed) and all(
        op.temporary_path is not None
        and op.destination_path is not None
        and op.final_path is not None
        and exact_path_key(op.final_path) == exact_path_key(op.destination_path)
        and op.post_execution_identity is not None
        for op in committed
    ) and all(
        op.forward_state in (ForwardState.COMMITTED, ForwardState.NOT_APPLICABLE)
        for op in result.operations
    )


def warning_text(message: str) -> str:
    return WARNING_MESSAGES.get(message, message)


def artist_alias_issue_text(issue) -> str:
    return ARTIST_ALIAS_ISSUE_MESSAGES.get(issue.code, issue.message)


class BusyTask(str, Enum):
    NONE = "none"
    SCANNING = "scanning"
    PREFLIGHT = "preflight"
    RENAMING = "renaming"
    UNDOING = "undoing"


class PreflightDisposition(str, Enum):
    READY = "ready"
    REJECTED = "rejected"
    FAILED = "failed"
    STALE = "stale"


class NamingReadiness(str, Enum):
    CATALOG_READY = "catalog_ready"
    PENDING = "pending"
    # Standalone controllers can accept explicitly supplied working inputs.
    WORKING_READY = "working_ready"
    BLOCKED = "blocked"


class NamingActivationError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class DerivedUiState:
    browse_enabled: bool
    scan_enabled: bool
    rename_enabled: bool
    undo_enabled: bool
    template_enabled: bool
    alias_editor_enabled: bool
    busy_message: str


class ApplicationController:
    """Own session state without duplicating Core naming or safety logic."""

    def __init__(
        self,
        *,
        undo_executor: UndoExecutor | None = None,
        application_settings: ApplicationSettings | None = None,
        artist_alias_rules: tuple[ArtistAliasRule, ...] = (),
        title_cleanup_rules: tuple[TitleCleanupRule, ...] = (),
        extraction_rules: ExtractionRuleConfig | None = None,
        settings_warning_details: str | None = None,
        naming_readiness: NamingReadiness = NamingReadiness.WORKING_READY,
    ) -> None:
        if naming_readiness not in (NamingReadiness.WORKING_READY, NamingReadiness.PENDING):
            raise NamingActivationError("invalid_initial_readiness")
        if not isinstance(naming_readiness, NamingReadiness):
            raise TypeError("naming_readiness must be NamingReadiness")
        if application_settings is not None:
            if artist_alias_rules or title_cleanup_rules or extraction_rules is not None:
                raise ValueError(
                    "application_settings cannot be combined with individual rule sets"
                )
            artist_alias_rules = application_settings.artist_aliases
            title_cleanup_rules = application_settings.title_cleanup_rules
            extraction_rules = application_settings.extraction_rules
        if extraction_rules is not None and not isinstance(
            extraction_rules, ExtractionRuleConfig
        ):
            raise TypeError("extraction_rules must be ExtractionRuleConfig")
        alias_validation = validate_artist_alias_rules(artist_alias_rules)
        if not alias_validation.is_valid:
            raise ArtistAliasRuleSetError(alias_validation.issues)
        title_validation = validate_title_cleanup_rules(title_cleanup_rules)
        if not title_validation.is_valid:
            raise TitleCleanupRuleSetError(title_validation.issues)
        self.selected_folder: Path | None = None
        self.template_text = DEFAULT_TEMPLATE
        self.template_validation: TemplateValidationResult = (
            validate_filename_template(DEFAULT_TEMPLATE)
        )
        self.artist_alias_rules = alias_validation.normalized_rules
        self.title_cleanup_rules = title_validation.normalized_rules
        self.extraction_rules = extraction_rules or ExtractionRuleConfig()
        self.settings_warning_details = settings_warning_details
        self.input_revision = 0
        self.naming_readiness = naming_readiness
        self.naming_error: str | None = None
        self.naming_generation = 0
        self.catalog_configuration = None
        self._plan_naming_generation: int | None = None
        self._active_scan_generation: int | None = None
        self._active_preflight_generation: int | None = None
        self.active_plan: RenamePlan | None = None
        self.plan_revision: int | None = None
        self.busy_task = BusyTask.NONE
        self.latest_execution: ExecutionResult | None = None
        self.latest_preflight: PreflightResult | None = None
        self.undoable_execution: ExecutionResult | None = None
        self.latest_undo: UndoResult | None = None
        self.batch_message = (
            "無法載入應用程式設定，將在不套用正規化規則的情況下繼續。"
            if settings_warning_details is not None
            else "尚無預覽"
        )
        self.undo_executor = undo_executor or UndoExecutor()
        self._next_task_id = 0
        self._active_scan_id: int | None = None
        self._active_scan_preserve_message = False
        self._active_preflight_id: int | None = None
        self._active_execution_id: int | None = None
        self._active_execution_revision: int | None = None
        self._active_execution_plan_id = None
        self._active_undo_id: int | None = None
        self._active_undo_revision: int | None = None
        self._active_undo_transaction_id = None

    @property
    def naming_ready(self) -> bool:
        return self.naming_readiness in (NamingReadiness.WORKING_READY,
                                        NamingReadiness.CATALOG_READY)

    def set_naming_readiness(self, readiness: NamingReadiness, *, error: str | None = None) -> bool:
        """Source availability only; never drops an in-flight mutation outcome."""
        if not isinstance(readiness, NamingReadiness):
            raise TypeError("Expected NamingReadiness")
        if error is not None and (readiness is not NamingReadiness.BLOCKED or not isinstance(error, str)):
            raise NamingActivationError("invalid_readiness_error")
        if readiness is NamingReadiness.CATALOG_READY and self.catalog_configuration is None:
            raise NamingActivationError("catalog_configuration_required")
        if readiness is NamingReadiness.WORKING_READY and self.catalog_configuration is not None:
            raise NamingActivationError("working_activation_not_supported")
        if (readiness, error) == (self.naming_readiness, self.naming_error):
            return False
        self.naming_readiness, self.naming_error = readiness, error
        self.naming_generation += 1
        self._invalidate_plan()
        self.latest_preflight = None
        return True

    def apply_catalog_configuration(self, observation: LoadedNamingLibrary) -> bool:
        """Activate one confirmed Catalog atomically; Extraction remains app-local."""
        if self.busy_task is not BusyTask.NONE:
            raise NamingActivationError("media_busy")
        if not isinstance(observation, LoadedNamingLibrary):
            raise NamingActivationError("invalid_configuration")
        library = observation.library
        template = library.resolve_template(library.default_template_id).template
        validation = validate_filename_template(template)
        aliases = validate_artist_alias_rules(library.artist_aliases).normalized_rules
        cleanup = validate_title_cleanup_rules(library.title_cleanup_rules).normalized_rules
        changed = (template, aliases, cleanup) != (
            self.template_text, self.artist_alias_rules, self.title_cleanup_rules)
        source_changed = observation != self.catalog_configuration
        gate_changed = self.naming_readiness is not NamingReadiness.CATALOG_READY
        self.template_text, self.template_validation = template, validation
        self.artist_alias_rules, self.title_cleanup_rules = aliases, cleanup
        self.catalog_configuration = observation
        self.naming_readiness, self.naming_error = NamingReadiness.CATALOG_READY, None
        if changed:
            self.input_revision += 1
        if changed or source_changed or gate_changed:
            self.naming_generation += 1
            self._invalidate_plan()
            self.latest_preflight = None
            self.batch_message = "尚無預覽"
        return changed

    def select_folder(self, folder: str | Path) -> bool:
        if self.busy_task in (BusyTask.RENAMING, BusyTask.UNDOING):
            return False
        selected = Path(os.path.abspath(os.fspath(folder)))
        if selected == self.selected_folder:
            return False
        self.selected_folder = selected
        self.input_revision += 1
        self._invalidate_plan()
        self.latest_execution = None
        self.undoable_execution = None
        self.latest_undo = None
        self.batch_message = "尚無預覽"
        return True

    def set_template_text(self, template: str) -> bool:
        if template == self.template_text:
            return False
        self.template_text = template
        self.template_validation = validate_filename_template(template)
        self.input_revision += 1
        self._invalidate_plan()
        self.batch_message = "尚無預覽"
        return True

    def set_artist_alias_rules(
        self, rules: tuple[ArtistAliasRule, ...]
    ) -> bool:
        validation = validate_artist_alias_rules(rules)
        if not validation.is_valid:
            raise ArtistAliasRuleSetError(validation.issues)
        normalized = validation.normalized_rules
        if normalized == self.artist_alias_rules:
            return False
        self.artist_alias_rules = normalized
        self.input_revision += 1
        self._invalidate_plan()
        self.batch_message = "尚無預覽"
        return True

    def set_title_cleanup_rules(
        self, rules: tuple[TitleCleanupRule, ...]
    ) -> bool:
        validation = validate_title_cleanup_rules(rules)
        if not validation.is_valid:
            raise TitleCleanupRuleSetError(validation.issues)
        normalized = validation.normalized_rules
        if normalized == self.title_cleanup_rules:
            return False
        self.title_cleanup_rules = normalized
        self.input_revision += 1
        self._invalidate_plan()
        self.batch_message = "尚無預覽"
        return True

    def set_extraction_rules(self, config: ExtractionRuleConfig) -> bool:
        if not isinstance(config, ExtractionRuleConfig):
            raise TypeError("extraction_rules must be ExtractionRuleConfig")
        if config == self.extraction_rules:
            return False
        self.extraction_rules = config
        self.input_revision += 1
        self._invalidate_plan()
        self.batch_message = "尚無預覽"
        return True

    def clear_settings_warning(self) -> None:
        self.settings_warning_details = None

    def set_busy_task(self, task: BusyTask) -> None:
        self.busy_task = task

    def is_latest_task(self, task_id: int) -> bool:
        """Check whether a newer scan or operation has started, even if it has finished."""
        return task_id == self._next_task_id

    def begin_scan(self, *, preserve_message: bool = False) -> ScanRequest | None:
        """Capture one immutable scan request; never start a second concurrent scan."""

        if not self.derive_ui_state().scan_enabled:
            return None
        from .workers import NormalizationConfigSnapshot, ScanRequest

        assert self.selected_folder is not None
        self._next_task_id += 1
        request = ScanRequest(
            task_id=self._next_task_id,
            revision=self.input_revision,
            folder=self.selected_folder,
            template_text=self.template_text,
            normalization=NormalizationConfigSnapshot(
                artist_alias_rules=self.artist_alias_rules,
                title_cleanup_rules=self.title_cleanup_rules,
                extraction_rules=self.extraction_rules,
            ),
        )
        self._active_scan_id = request.task_id
        self._active_scan_generation = self.naming_generation
        self._active_scan_preserve_message = preserve_message
        self._invalidate_plan()
        self.busy_task = BusyTask.SCANNING
        if not preserve_message:
            self.batch_message = "正在掃描…"
        return request

    def finish_scan(self, result: ScanResult) -> bool:
        """Accept only the current task and revision; discard stale results."""

        if (
            self.busy_task is not BusyTask.SCANNING
            or result.task_id != self._active_scan_id
        ):
            return False
        preserve_message = self._active_scan_preserve_message
        previous_message = self.batch_message
        generation = self._active_scan_generation
        self._active_scan_id = None
        self._active_scan_generation = None
        self._active_scan_preserve_message = False
        self.busy_task = BusyTask.NONE
        if (result.revision != self.input_revision or not self.naming_ready
                or generation != self.naming_generation):
            return False
        if result.failure is not None or result.plan is None:
            self._invalidate_plan()
            reason = (
                result.failure.message if result.failure is not None else "未產生重新命名計畫。"
            )
            if preserve_message:
                self.batch_message = (
                    f"{previous_message}\n自動重新整理預覽失敗：{reason}\n"
                    "預覽不是最新檔案狀態，請手動重新整理。"
                )
            else:
                self.batch_message = f"掃描失敗：{reason}"
            return True
        self.accept_plan(result.plan, revision=result.revision, naming_generation=generation)
        if preserve_message:
            self.batch_message = previous_message
        else:
            self.batch_message = (
                "找不到支援的 .opus 或 .m4a 檔案。"
                if not result.candidate_paths
                else "預覽已就緒。"
            )
        return True

    def begin_preflight(self) -> PreflightRequest | None:
        """Capture the current executable plan for read-only GUI preflight."""

        if not self.derive_ui_state().rename_enabled:
            return None
        from .workers import PreflightRequest

        plan = self.active_plan
        assert plan is not None
        self._next_task_id += 1
        request = PreflightRequest(self._next_task_id, self.input_revision, plan)
        self._active_preflight_id = request.task_id
        self._active_preflight_generation = self.naming_generation
        self.latest_preflight = None
        self.busy_task = BusyTask.PREFLIGHT
        self.batch_message = "正在檢查檔案系統…"
        return request

    def finish_preflight(
        self, result: PreflightWorkerResult
    ) -> PreflightDisposition:
        """Keep a valid preflight owned until confirmation is cancelled or accepted."""

        if (
            self.busy_task is not BusyTask.PREFLIGHT
            or result.task_id != self._active_preflight_id
        ):
            return PreflightDisposition.STALE
        plan = self.active_plan
        if (
            not self.naming_ready
            or self._active_preflight_generation != self.naming_generation
            or result.revision != self.input_revision
            or self.plan_revision != self.input_revision
            or plan is None
            or result.plan_id != plan.plan_id
        ):
            self._active_preflight_id = None
            self._active_preflight_generation = None
            self.latest_preflight = None
            self.busy_task = BusyTask.NONE
            return PreflightDisposition.STALE
        if result.failure is not None or result.preflight_result is None:
            message = (
                result.failure.message
                if result.failure is not None
                else "未取得執行前檢查結果。"
            )
            self._active_preflight_id = None
            self.busy_task = BusyTask.NONE
            self.latest_preflight = None
            self._invalidate_for_refresh()
            self.batch_message = f"重新命名未執行，執行前檢查失敗：{message}"
            return PreflightDisposition.FAILED
        self.latest_preflight = result.preflight_result
        if not result.preflight_result.is_valid:
            issue = result.preflight_result.issues[0]
            self._active_preflight_id = None
            self.busy_task = BusyTask.NONE
            self._invalidate_for_refresh()
            self.batch_message = _rejection_text("重新命名", (issue,))
            return PreflightDisposition.REJECTED
        self.batch_message = "執行前檢查已通過，等待確認。"
        return PreflightDisposition.READY

    def cancel_preflight_confirmation(self, task_id: int) -> bool:
        if (
            self.busy_task is not BusyTask.PREFLIGHT
            or task_id != self._active_preflight_id
        ):
            return False
        self._active_preflight_id = None
        self._active_preflight_generation = None
        self.busy_task = BusyTask.NONE
        self.batch_message = "已取消重新命名，預覽未變更。"
        return True

    def begin_execution(
        self, preflight_task_id: int, *, allow_warnings: bool
    ) -> ExecutionRequest | None:
        """Start mutation only from the still-current, successfully checked plan."""

        plan = self.active_plan
        if (
            not self.naming_ready
            or self._active_preflight_generation != self.naming_generation
            or self.busy_task is not BusyTask.PREFLIGHT
            or preflight_task_id != self._active_preflight_id
            or plan is None
            or self.plan_revision != self.input_revision
            or self.latest_preflight is None
            or not self.latest_preflight.is_valid
            or self.latest_preflight.plan_id != plan.plan_id
            or not self._has_current_actionable_plan()
        ):
            return None
        has_warnings = any(item.status is RenameStatus.WARNING for item in plan.items)
        if has_warnings and not allow_warnings:
            return None
        from .workers import ExecutionRequest

        self._next_task_id += 1
        request = ExecutionRequest(
            self._next_task_id,
            self.input_revision,
            plan,
            allow_warnings,
        )
        self._active_preflight_id = None
        self._active_execution_id = request.task_id
        self._active_execution_revision = request.revision
        self._active_execution_plan_id = plan.plan_id
        self.busy_task = BusyTask.RENAMING
        self.latest_execution = None
        self.undoable_execution = None
        self.latest_undo = None
        self.batch_message = "正在重新命名…"
        return request

    def finish_execution(self, result: ExecutionWorkerResult) -> bool:
        """Map the owned Core result, then invalidate the preview for rescan."""

        if (
            self.busy_task is not BusyTask.RENAMING
            or result.task_id != self._active_execution_id
            or result.revision != self._active_execution_revision
            or result.plan_id != self._active_execution_plan_id
        ):
            return False
        self._active_execution_id = None
        self._active_execution_revision = None
        self._active_execution_plan_id = None
        self.busy_task = BusyTask.NONE
        self.latest_preflight = None

        execution = result.execution_result
        if result.failure is not None or execution is None:
            message = (
                result.failure.message
                if result.failure is not None
                else "未取得重新命名執行結果。"
            )
            self.latest_execution = None
            self.undoable_execution = None
            self._invalidate_for_refresh()
            self.batch_message = f"重新命名發生未預期錯誤：{message}。請手動檢查檔案。"
            return True

        self.record_execution_result(execution)
        self.batch_message = rename_result_text(execution)
        self._invalidate_for_refresh()
        return True

    def begin_undo(self) -> UndoRequest | None:
        """Capture the single eligible session transaction for background Undo."""

        if not self.derive_ui_state().undo_enabled:
            return None
        from .workers import UndoRequest

        transaction = self.undoable_execution
        assert transaction is not None
        self._next_task_id += 1
        request = UndoRequest(self._next_task_id, self.input_revision, transaction)
        self._active_undo_id = request.task_id
        self._active_undo_revision = request.revision
        self._active_undo_transaction_id = transaction.transaction_id
        self.busy_task = BusyTask.UNDOING
        self.batch_message = "正在復原…"
        return request

    def finish_undo(self, result: UndoWorkerResult) -> bool:
        """Map an owned Core Undo result and invalidate the preview for rescan."""

        if (
            self.busy_task is not BusyTask.UNDOING
            or result.task_id != self._active_undo_id
            or result.revision != self._active_undo_revision
            or result.transaction_id != self._active_undo_transaction_id
        ):
            return False
        self._active_undo_id = None
        self._active_undo_revision = None
        self._active_undo_transaction_id = None
        self.busy_task = BusyTask.NONE

        undo = result.undo_result
        if result.failure is not None or undo is None:
            message = (
                result.failure.message
                if result.failure is not None
                else "未取得復原結果。"
            )
            self.latest_undo = None
            self.undoable_execution = None
            self.batch_message = (
                f"復原發生未預期錯誤：{message}。請手動檢查檔案。"
            )
            self._invalidate_for_refresh()
            return True

        self.record_undo_result(undo)
        self.batch_message = undo_result_text(undo)
        self._invalidate_for_refresh()
        return True

    @property
    def preview_summary(self) -> str:
        plan = self.active_plan
        if plan is None or self.plan_revision != self.input_revision:
            return "尚無預覽"
        counts = {status: 0 for status in RenameStatus}
        for item in plan.items:
            counts[item.status] += 1
        return (
            f"共 {len(plan.items)} 個檔案 · "
            f"{counts[RenameStatus.READY]} 個就緒 · "
            f"{counts[RenameStatus.WARNING]} 個警告 · "
            f"{counts[RenameStatus.ERROR]} 個錯誤 · "
            f"{counts[RenameStatus.UNCHANGED]} 個不變"
        )

    def accept_plan(self, plan: RenamePlan, *, revision: int, naming_generation: int | None = None) -> bool:
        """Install a plan only when it matches the current inputs."""

        # Untagged plans retain compatibility only before any naming transition.
        generation = 0 if naming_generation is None else naming_generation
        if (not self.naming_ready or revision != self.input_revision
                or generation != self.naming_generation):
            return False
        self.active_plan = plan
        self.plan_revision = revision
        self._plan_naming_generation = generation
        self.batch_message = "預覽已就緒"
        return True

    def record_execution_result(self, result: ExecutionResult) -> None:
        """Record an externally produced result without executing anything."""

        self.latest_execution = result
        self.undoable_execution = (
            result if _has_undo_record(result) else None
        )

    def record_undo_result(self, result: UndoResult) -> None:
        """Record an externally produced Undo result without invoking Undo."""

        self.latest_undo = result
        if result.outcome in (UndoOutcome.SUCCEEDED, UndoOutcome.FAILED_RESTORE_INCOMPLETE) or (
            result.outcome is UndoOutcome.FAILED_RESTORED and undo_location_warning(result)
        ):
            self.undoable_execution = None

    def derive_ui_state(self) -> DerivedUiState:
        idle = self.busy_task is BusyTask.NONE
        return DerivedUiState(
            browse_enabled=idle,
            scan_enabled=(
                idle
                and self.naming_ready
                and self.selected_folder is not None
                and self.template_validation.is_valid
            ),
            rename_enabled=idle and self._has_current_actionable_plan(),
            undo_enabled=idle and self._has_undoable_execution(),
            template_enabled=idle,
            alias_editor_enabled=idle,
            busy_message=self._busy_message(),
        )

    def _invalidate_plan(self) -> None:
        self.active_plan = None
        self.plan_revision = None
        self._plan_naming_generation = None

    def _invalidate_for_refresh(self) -> None:
        self.input_revision += 1
        self._invalidate_plan()

    def _has_current_actionable_plan(self) -> bool:
        plan = self.active_plan
        if (not self.naming_ready or plan is None or self.plan_revision != self.input_revision
                or self._plan_naming_generation != self.naming_generation):
            return False
        if not self.template_validation.is_valid:
            return False
        if not plan.is_safe:
            return False
        return any(
            item.status in (RenameStatus.READY, RenameStatus.WARNING)
            for item in plan.items
        )

    def _has_undoable_execution(self) -> bool:
        execution = self.undoable_execution
        if execution is None or execution.outcome is not TransactionOutcome.SUCCEEDED:
            return False
        undo = self.latest_undo
        return not (
            undo is not None
            and undo.transaction_id == execution.transaction_id
            and undo.outcome is UndoOutcome.SUCCEEDED
        )

    def _busy_message(self) -> str:
        return {
            BusyTask.NONE: "",
            BusyTask.SCANNING: "正在掃描…",
            BusyTask.PREFLIGHT: "正在檢查…",
            BusyTask.RENAMING: "正在重新命名…",
            BusyTask.UNDOING: "正在復原…",
        }[self.busy_task]
