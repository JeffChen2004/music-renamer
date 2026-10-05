"""Background folder discovery and Core planning boundary."""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol
from uuid import UUID

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from music_renamer_core import (
    ArtistAliasNormalizer,
    ArtistAliasRule,
    ExecutionResult,
    IdentityTemplateContextResolver,
    JapaneseQuotedTitleRule,
    MetadataNormalizationPipeline,
    PreflightResult,
    RenameExecutor,
    RenamePlan,
    RenamePlanner,
    RuleBasedTemplateContextResolver,
    TemplateContextResolver,
    TitleCleanupNormalizer,
    TitleCleanupRule,
    TitleSlashArtistRule,
    UndoExecutor,
    UndoResult,
    preflight,
)

from .discovery import discover_candidates
from .settings import ExtractionRuleConfig


@dataclass(frozen=True, slots=True)
class NormalizationConfigSnapshot:
    artist_alias_rules: tuple[ArtistAliasRule, ...] = ()
    title_cleanup_rules: tuple[TitleCleanupRule, ...] = ()
    extraction_rules: ExtractionRuleConfig = ExtractionRuleConfig()

    def __post_init__(self) -> None:
        if not isinstance(self.extraction_rules, ExtractionRuleConfig):
            raise TypeError("extraction_rules must be ExtractionRuleConfig")


@dataclass(frozen=True, slots=True, init=False)
class ScanRequest:
    task_id: int
    revision: int
    folder: Path
    template_text: str
    normalization: NormalizationConfigSnapshot

    def __init__(
        self,
        task_id: int,
        revision: int,
        folder: Path,
        template_text: str,
        artist_alias_rules: tuple[ArtistAliasRule, ...] = (),
        title_cleanup_rules: tuple[TitleCleanupRule, ...] = (),
        *,
        normalization: NormalizationConfigSnapshot | None = None,
    ) -> None:
        if normalization is not None and (
            artist_alias_rules or title_cleanup_rules
        ):
            raise ValueError(
                "normalization cannot be combined with individual rule sets"
            )
        snapshot = normalization or NormalizationConfigSnapshot(
            artist_alias_rules=tuple(artist_alias_rules),
            title_cleanup_rules=tuple(title_cleanup_rules),
        )
        object.__setattr__(self, "task_id", task_id)
        object.__setattr__(self, "revision", revision)
        object.__setattr__(self, "folder", folder)
        object.__setattr__(self, "template_text", template_text)
        object.__setattr__(self, "normalization", snapshot)

    @property
    def artist_alias_rules(self) -> tuple[ArtistAliasRule, ...]:
        return self.normalization.artist_alias_rules

    @property
    def title_cleanup_rules(self) -> tuple[TitleCleanupRule, ...]:
        return self.normalization.title_cleanup_rules


@dataclass(frozen=True, slots=True)
class ScanFailure:
    kind: str
    message: str


@dataclass(frozen=True, slots=True)
class ScanResult:
    task_id: int
    revision: int
    candidate_paths: tuple[Path, ...] = ()
    plan: RenamePlan | None = None
    failure: ScanFailure | None = None


WorkerFailure = ScanFailure


@dataclass(frozen=True, slots=True)
class PreflightRequest:
    task_id: int
    revision: int
    plan: RenamePlan


@dataclass(frozen=True, slots=True)
class PreflightWorkerResult:
    task_id: int
    revision: int
    plan_id: UUID
    preflight_result: PreflightResult | None = None
    failure: WorkerFailure | None = None


@dataclass(frozen=True, slots=True)
class ExecutionRequest:
    task_id: int
    revision: int
    plan: RenamePlan
    allow_warnings: bool


@dataclass(frozen=True, slots=True)
class ExecutionWorkerResult:
    task_id: int
    revision: int
    plan_id: UUID
    execution_result: ExecutionResult | None = None
    failure: WorkerFailure | None = None


@dataclass(frozen=True, slots=True)
class UndoRequest:
    task_id: int
    revision: int
    transaction: ExecutionResult


@dataclass(frozen=True, slots=True)
class UndoWorkerResult:
    task_id: int
    revision: int
    transaction_id: UUID
    undo_result: UndoResult | None = None
    failure: WorkerFailure | None = None


def _context_resolver(config: ExtractionRuleConfig) -> TemplateContextResolver:
    """Build existing Core rules in fixed order from the immutable request."""
    rules = []
    if config.artist_quoted_title:
        rules.append(JapaneseQuotedTitleRule("builtin.artist_quoted_title"))
    if config.title_slash_artist:
        rules.append(TitleSlashArtistRule("builtin.title_slash_artist"))
    if not rules:
        return IdentityTemplateContextResolver()
    return RuleBasedTemplateContextResolver(tuple(rules))


def plan_folder(request: ScanRequest) -> ScanResult:
    """Do all disk enumeration and Core planning away from the GUI thread."""

    try:
        candidates = discover_candidates(request.folder)
        snapshot = request.normalization
        normalizer = MetadataNormalizationPipeline(
            (
                ArtistAliasNormalizer(snapshot.artist_alias_rules),
                TitleCleanupNormalizer(snapshot.title_cleanup_rules),
            )
        )
        plan = RenamePlanner(
            request.template_text,
            normalizer=normalizer,
            context_resolver=_context_resolver(snapshot.extraction_rules),
        ).plan(candidates)
        return ScanResult(request.task_id, request.revision, candidates, plan)
    except Exception as exc:
        traceback.print_exc()
        return ScanResult(
            request.task_id,
            request.revision,
            failure=ScanFailure(type(exc).__name__, str(exc) or type(exc).__name__),
        )


def check_plan(request: PreflightRequest) -> PreflightWorkerResult:
    try:
        result = preflight(request.plan)
        return PreflightWorkerResult(
            request.task_id,
            request.revision,
            request.plan.plan_id,
            preflight_result=result,
        )
    except Exception as exc:
        traceback.print_exc()
        return PreflightWorkerResult(
            request.task_id,
            request.revision,
            request.plan.plan_id,
            failure=WorkerFailure(type(exc).__name__, str(exc) or type(exc).__name__),
        )


def execute_plan(
    request: ExecutionRequest,
    *,
    executor: RenameExecutor | None = None,
) -> ExecutionWorkerResult:
    try:
        result = (executor or RenameExecutor()).execute(
            request.plan,
            allow_warnings=request.allow_warnings,
        )
        return ExecutionWorkerResult(
            request.task_id,
            request.revision,
            request.plan.plan_id,
            execution_result=result,
        )
    except Exception as exc:
        traceback.print_exc()
        return ExecutionWorkerResult(
            request.task_id,
            request.revision,
            request.plan.plan_id,
            failure=WorkerFailure(type(exc).__name__, str(exc) or type(exc).__name__),
        )


def execute_undo(
    request: UndoRequest,
    *,
    executor: UndoExecutor,
) -> UndoWorkerResult:
    try:
        result = executor.undo(request.transaction)
        return UndoWorkerResult(
            request.task_id,
            request.revision,
            request.transaction.transaction_id,
            undo_result=result,
        )
    except Exception as exc:
        traceback.print_exc()
        return UndoWorkerResult(
            request.task_id,
            request.revision,
            request.transaction.transaction_id,
            failure=WorkerFailure(type(exc).__name__, str(exc) or type(exc).__name__),
        )


class ScanRunner(Protocol):
    def submit(self, request: ScanRequest, on_result: Callable[[ScanResult], None]) -> None: ...


class OperationRunner(Protocol):
    def submit_preflight(
        self,
        request: PreflightRequest,
        on_result: Callable[[PreflightWorkerResult], None],
    ) -> None: ...

    def submit_execution(
        self,
        request: ExecutionRequest,
        on_result: Callable[[ExecutionWorkerResult], None],
    ) -> None: ...

    def submit_undo(
        self,
        request: UndoRequest,
        on_result: Callable[[UndoWorkerResult], None],
    ) -> None: ...


class _WorkerSignals(QObject):
    finished = Signal(object)


class _ScanRunnable(QRunnable):
    def __init__(self, request: ScanRequest) -> None:
        super().__init__()
        self.request = request
        self.signals = _WorkerSignals()

    def run(self) -> None:
        self.signals.finished.emit(plan_folder(self.request))


class _OperationRunnable(QRunnable):
    def __init__(self, operation: Callable[[], object]) -> None:
        super().__init__()
        self.operation = operation
        self.signals = _WorkerSignals()

    def run(self) -> None:
        self.signals.finished.emit(self.operation())


class ThreadPoolScanRunner:
    """Own a single-thread pool and retain the live runnable through delivery."""

    def __init__(self) -> None:
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)
        self._active: _ScanRunnable | None = None

    def submit(self, request: ScanRequest, on_result: Callable[[ScanResult], None]) -> None:
        if self._active is not None:
            raise RuntimeError("已有掃描正在進行")
        worker = _ScanRunnable(request)
        self._active = worker

        def deliver(result: ScanResult) -> None:
            self._active = None
            on_result(result)

        worker.signals.finished.connect(deliver)
        try:
            self.pool.start(worker)
        except Exception:
            self._active = None
            raise


class ThreadPoolOperationRunner:
    """Serialize GUI preflight and execution without owning Core semantics."""

    def __init__(self, *, undo_executor: UndoExecutor) -> None:
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)
        self._active: _OperationRunnable | None = None
        self.undo_executor = undo_executor

    def submit_preflight(
        self,
        request: PreflightRequest,
        on_result: Callable[[PreflightWorkerResult], None],
    ) -> None:
        self._submit(lambda: check_plan(request), on_result)

    def submit_execution(
        self,
        request: ExecutionRequest,
        on_result: Callable[[ExecutionWorkerResult], None],
    ) -> None:
        self._submit(lambda: execute_plan(request), on_result)

    def submit_undo(
        self,
        request: UndoRequest,
        on_result: Callable[[UndoWorkerResult], None],
    ) -> None:
        self._submit(
            lambda: execute_undo(request, executor=self.undo_executor),
            on_result,
        )

    def _submit(self, operation: Callable[[], object], on_result: Callable) -> None:
        if self._active is not None:
            raise RuntimeError("已有檔案系統操作正在進行")
        worker = _OperationRunnable(operation)
        self._active = worker

        def deliver(result: object) -> None:
            self._active = None
            on_result(result)

        worker.signals.finished.connect(deliver)
        try:
            self.pool.start(worker)
        except Exception:
            self._active = None
            raise
    MetadataNormalizationPipeline,
