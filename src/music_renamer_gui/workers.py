"""Background folder discovery and Core planning boundary."""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from music_renamer_core import RenamePlan, RenamePlanner

from .discovery import discover_candidates


@dataclass(frozen=True, slots=True)
class ScanRequest:
    task_id: int
    revision: int
    folder: Path
    template_text: str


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


def plan_folder(request: ScanRequest) -> ScanResult:
    """Do all disk enumeration and Core planning away from the GUI thread."""

    try:
        candidates = discover_candidates(request.folder)
        plan = RenamePlanner(request.template_text).plan(candidates)
        return ScanResult(request.task_id, request.revision, candidates, plan)
    except Exception as exc:
        traceback.print_exc()
        return ScanResult(
            request.task_id,
            request.revision,
            failure=ScanFailure(type(exc).__name__, str(exc) or type(exc).__name__),
        )


class ScanRunner(Protocol):
    def submit(self, request: ScanRequest, on_result: Callable[[ScanResult], None]) -> None: ...


class _WorkerSignals(QObject):
    finished = Signal(object)


class _ScanRunnable(QRunnable):
    def __init__(self, request: ScanRequest) -> None:
        super().__init__()
        self.request = request
        self.signals = _WorkerSignals()

    def run(self) -> None:
        self.signals.finished.emit(plan_folder(self.request))


class ThreadPoolScanRunner:
    """Own a single-thread pool and retain the live runnable through delivery."""

    def __init__(self) -> None:
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)
        self._active: _ScanRunnable | None = None

    def submit(self, request: ScanRequest, on_result: Callable[[ScanResult], None]) -> None:
        if self._active is not None:
            raise RuntimeError("A scan is already in progress")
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
