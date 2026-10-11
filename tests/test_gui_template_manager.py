"""Standalone GUI contract tests; settings and native IO use external temp roots."""

import hashlib
import gc
import os
import weakref
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from uuid import uuid4

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog

from music_renamer_core.naming_library import (
    NamingLibrary, NamingLibraryError, TemplateDefinition, serialize_naming_library,
)
from music_renamer_core.naming_library_store import (
    LibraryToken, LoadedNamingLibrary, MissingNamingLibrary, NamingLibraryStore,
    NamingLibraryStoreError,
)
from music_renamer_core.normalization import ArtistAliasRule, TitleCleanupRule, TitleCleanupRuleKind
from music_renamer_gui.naming_session import NamingSessionError, Outcome, StoreFailure, StoreResult, SubmissionRejected
from music_renamer_gui.naming_store_runner import ThreadPoolStoreRunner
from music_renamer_gui.template_manager import TemplateManagerDialog, TemplateManagerHost


def observed(path, library):
    raw = serialize_naming_library(library).encode("utf-8")
    return LoadedNamingLibrary(library, LibraryToken(path, library.revision, hashlib.sha256(raw).hexdigest()))


class MemoryStore:
    def __init__(self, path, backend):
        self.path, self.backend = path, backend

    def load(self):
        self.backend.threads.append(get_ident())
        self.backend.calls.append("load")
        if self.backend.error_on_load:
            raise NamingLibraryStoreError(self.backend.error_on_load, "load", self.path)
        return (MissingNamingLibrary(self.path) if self.backend.library is None else
                observed(self.path, self.backend.library))

    def save(self, candidate, expected, *, timeout, cancel):
        self.backend.threads.append(get_ident())
        self.backend.calls.append("save")
        if self.backend.entered is not None:
            self.backend.entered.set()
            if not self.backend.release.wait(10):
                raise RuntimeError("Missing test release")
        if cancel() and not self.backend.late_commit:
            raise NamingLibraryStoreError("cancelled_before_commit", "save", self.path)
        if self.backend.save_error:
            raise NamingLibraryStoreError(self.backend.save_error, "verify", self.path)
        if observed(self.path, self.backend.library).token != expected:
            raise NamingLibraryStoreError("stale_save", "save", self.path)
        self.backend.library = replace(candidate, revision=expected.revision + 1)
        return observed(self.path, self.backend.library)


class Backend:
    def __init__(self):
        self.library = NamingLibrary(
            templates=(TemplateDefinition("custom.one", "原格式", "【{artist}】 {title}"),),
            artist_aliases=(ArtistAliasRule(" e\u0301 ", " 藝人 "),),
            title_cleanup_rules=(TitleCleanupRule(TitleCleanupRuleKind.REMOVE_PREFIX, " Intro "),))
        self.calls, self.threads = [], []
        self.error_on_load = self.save_error = None
        self.entered = self.release = None
        self.late_commit = False

    def factory(self, path):
        return MemoryStore(path, self)


def complete(qtbot, host, action):
    request = action()
    qtbot.waitUntil(lambda: host.session.state.pending is None, timeout=15000)
    assert host.last_result.request == request
    return host.last_result


def make_host(tmp_path, runner=None, protection=()):
    return TemplateManagerHost(library_path=tmp_path / "library.json",
                               binding_path=tmp_path / "binding.json",
                               protected_template_ids=protection, runner=runner)


@pytest.fixture
def manager(qtbot, tmp_path):
    backend = Backend()
    host = make_host(tmp_path, ThreadPoolStoreRunner(library_factory=backend.factory))
    assert not backend.calls
    complete(qtbot, host, host.reload)
    decisions = []
    dialog = TemplateManagerDialog(host, ask=lambda reason: decisions.append(reason) or True)
    qtbot.addWidget(dialog)
    dialog.show()
    return host, dialog, backend, decisions


def select(dialog, template_id):
    for row in range(dialog.list.count()):
        if dialog.list.item(row).data(Qt.ItemDataRole.UserRole) == template_id:
            dialog.list.setCurrentRow(row)
            return
    raise AssertionError(template_id)


def test_builtin_catalog_and_copy_crud_preserve_rules(manager):
    host, dialog, backend, _ = manager
    original = backend.library
    assert dialog.list.count() == 3
    assert dialog.name_edit.isReadOnly() and not dialog.delete_button.isEnabled()
    with pytest.raises(NamingLibraryError) as error:
        host.edit("builtin.music-renamer", "Edited", "{title}")
    assert error.value.code == "protected_template"
    with pytest.raises(NamingLibraryError):
        host.delete("builtin.music-renamer")
    dialog.copy_selected()
    copied = host.library.templates[-1]
    assert copied.id.startswith("custom.") and copied.template == "{artist} - {title}"
    select(dialog, copied.id)
    dialog.name_edit.setText(" 新名稱 ")
    dialog.template_edit.setText("『{title}』")
    assert dialog.form_dirty
    assert host.library.resolve_template(copied.id) == copied
    assert dialog.apply_form()
    edited = host.library.resolve_template(copied.id)
    assert edited.id == copied.id and edited.display_name == " 新名稱 " and edited.template == "『{title}』"
    assert host.library.artist_aliases == original.artist_aliases
    assert host.library.title_cleanup_rules == original.title_cleanup_rules
    assert backend.library is original and host.dirty
    dialog.delete_selected()
    assert copied.id not in [entry.id for entry in host.library.templates]


def test_add_form_and_custom_copy(manager):
    host, dialog, backend, _ = manager
    dialog.begin_add()
    dialog.name_edit.setText("日文・繁體中文")
    dialog.template_edit.setText("【{artist}】 {title}{% optional %} [{album}]{% endoptional %}")
    assert dialog.apply_form()
    added = host.library.templates[-1]
    dialog.copy_selected()
    copied = host.library.templates[-1]
    assert copied.id != added.id and copied.template == added.template
    assert not dialog.form_dirty
    assert backend.calls == ["load"]


@pytest.mark.parametrize("name, template, code", [
    ("X", "{bad_field}", "invalid_template"),
    ("X", "{artist", "invalid_template"),
    ("原格式", "{title}", "duplicate_template_name"),
    ("   ", "{title}", "invalid_text"),
])
def test_validation_rejects_without_partial_draft(manager, name, template, code):
    host, dialog, _, _ = manager
    original = host.library
    dialog.begin_add()
    dialog.name_edit.setText(name)
    dialog.template_edit.setText(template)
    assert dialog.apply_form() is None
    assert code in dialog.status_label.text()
    assert host.library is original and dialog.form_dirty


def test_duplicate_id_and_default_replacement(manager):
    host, _, _, _ = manager
    with pytest.raises(NamingLibraryError) as error:
        host.add("New", "{title}", template_id="custom.one")
    assert error.value.code == "duplicate_template_id"
    host.session.set_library_draft(replace(host.library, default_template_id="custom.one"))
    before = host.library
    with pytest.raises(NamingLibraryError) as error:
        host.delete("custom.one")
    assert error.value.code == "default_replacement_required" and host.library is before
    with pytest.raises(NamingLibraryError):
        host.delete("custom.one", replacement_default_id="missing.id")
    assert host.library is before
    host.delete("custom.one", replacement_default_id="builtin.downloader")
    assert host.library.default_template_id == "builtin.downloader"


@pytest.mark.parametrize("protection, code", [(None, "selection_context_required"),
                                             (("custom.one",), "selected_template_protected")])
def test_selection_protection(qtbot, tmp_path, protection, code):
    backend = Backend()
    host = make_host(tmp_path, ThreadPoolStoreRunner(library_factory=backend.factory), protection)
    complete(qtbot, host, host.reload)
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    qtbot.addWidget(dialog)
    select(dialog, "custom.one")
    assert not dialog.delete_button.isEnabled() and dialog.delete_button.toolTip()
    with pytest.raises(NamingSessionError) as error:
        host.delete("custom.one")
    assert error.value.code == code and host.library is backend.library


def test_dirty_form_switch_requires_explicit_choice(manager):
    host, dialog, _, _ = manager
    select(dialog, "custom.one")
    dialog.name_edit.setText("尚未套用")
    dialog._ask = lambda _: False
    select(dialog, "builtin.downloader")
    assert dialog.list.currentItem().data(Qt.ItemDataRole.UserRole) == "custom.one"
    assert dialog.name_edit.text() == "尚未套用" and host.library.templates[0].display_name == "原格式"
    dialog._ask = lambda _: True
    select(dialog, "builtin.downloader")
    assert dialog.name_edit.text() == "Downloader" and not dialog.form_dirty


def test_reload_preserves_form_and_draft_until_explicit_discard(manager, qtbot):
    host, dialog, backend, decisions = manager
    select(dialog, "custom.one")
    host.edit("custom.one", "草稿", "{title}")
    dialog.name_edit.setText("表單")
    draft = host.session.state.library_draft
    backend.library = replace(backend.library, revision=1)
    dialog.reload()
    qtbot.waitUntil(lambda: host.session.state.pending is None)
    assert "reload" in decisions
    assert host.session.state.library_draft is draft and draft.base_token.revision == 0
    assert host.session.state.library.token.revision == 1
    assert dialog.name_edit.text() == "表單"
    dialog.use_loaded_library()
    assert "discard" in decisions
    assert not host.dirty and host.session.state.library_draft.base_token.revision == 1
    assert host.library.templates[0].display_name == "原格式"


def test_save_success_not_activation_and_cancel_does_not_undo_commit(manager, qtbot):
    host, dialog, backend, _ = manager
    from music_renamer_gui.controller import ApplicationController
    from music_renamer_core import ExecutionResult, RenamePlan, RenamePlanItem, RenameStatus, TransactionOutcome
    from datetime import datetime, timezone
    controller = ApplicationController()
    controller.select_folder(host.session.state.library_path.parent)
    plan = RenamePlan((RenamePlanItem(source_path=controller.selected_folder / "old.opus",
        destination_path=controller.selected_folder / "new.opus", metadata=None, status=RenameStatus.READY),))
    controller.accept_plan(plan, revision=controller.input_revision)
    now = datetime.now(timezone.utc)
    undo = ExecutionResult(uuid4(), plan.plan_id, now, now, TransactionOutcome.SUCCEEDED, ())
    controller.record_execution_result(undo)
    before = dict(vars(controller))
    select(dialog, "custom.one")
    dialog.template_edit.setText("「{title}」")
    dialog.save()
    qtbot.waitUntil(lambda: host.session.state.pending is None)
    assert backend.library.templates[0].template == "「{title}」"
    assert backend.library.revision == 1 and not host.dirty
    assert "已確認保存" in dialog.status_label.text()
    dialog.name_edit.setText("未保存")
    dialog.reject()
    assert not dialog.isVisible() and backend.library.templates[0].display_name == "原格式"
    assert vars(controller) == before
    assert backend.calls == ["load", "save"]


def test_cancel_dirty_draft_requires_confirmation_and_never_saves(manager):
    host, dialog, backend, _ = manager
    original = backend.library
    host.edit("custom.one", "未保存", "{title}")
    dialog._ask = lambda _: False
    dialog.reject()
    assert dialog.isVisible() and host.dirty
    dialog._ask = lambda _: True
    dialog.reject()
    assert not dialog.isVisible() and not host.dirty
    assert backend.library is original and backend.calls == ["load"]


def test_delete_default_through_explicit_ui_replacement(manager):
    host, dialog, _, _ = manager
    host.session.set_library_draft(replace(host.library, default_template_id="custom.one"))
    dialog.refresh()
    select(dialog, "custom.one")
    before = host.library
    dialog.delete_selected()
    assert "default_replacement_required" in dialog.status_label.text() and host.library is before
    dialog.replacement_combo.setCurrentIndex(dialog.replacement_combo.findData("builtin.downloader"))
    dialog.delete_selected()
    assert host.library.default_template_id == "builtin.downloader"


def test_closed_dialog_does_not_receive_foreign_or_lose_host_outcome(qtbot, tmp_path):
    runner = ManualRunner()
    host = make_host(tmp_path, runner)
    request = host.reload()
    runner.call[2](StoreResult(request, Outcome.READ_ONLY, observed(request.path, NamingLibrary())))
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.reject()
    assert not dialog.isVisible()
    host.add("New", "{title}")
    request = host.save()  # Owner still lives; reopening is not required for delivery.
    result = StoreResult(request, Outcome.COMMITTED, observed(request.path, replace(request.candidate, revision=1)))
    runner.call[2](result)
    assert host.last_result is result and host.session.state.pending is None
    runner.call[2](result)
    assert len(host.session.state.outcomes) == 2 and host.library.revision == 1


def test_unexpected_runner_error_has_unknown_warning(qtbot, tmp_path):
    backend = Backend()
    class Store(MemoryStore):
        def save(self, *args, **kwargs):
            raise RuntimeError("Could already be published")
    host = make_host(tmp_path, ThreadPoolStoreRunner(library_factory=lambda path: Store(path, backend)))
    complete(qtbot, host, host.reload)
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    qtbot.addWidget(dialog)
    host.edit("custom.one", "Draft", "{title}")
    result = complete(qtbot, host, host.save)
    assert result.outcome is Outcome.UNKNOWN and host.session.state.reconciliations
    assert "unexpected_error" in dialog.status_label.text() and not dialog.save_button.isEnabled()


@pytest.mark.parametrize("code", ["stale_save", "commit_outcome_unknown", "lock_timeout", "cancelled_before_commit"])
def test_store_errors_and_reconciliation(manager, qtbot, code):
    host, dialog, backend, _ = manager
    host.edit("custom.one", "草稿", "{title}")
    draft = host.session.state.library_draft
    backend.save_error = code
    result = complete(qtbot, host, host.save)
    assert code in dialog.status_label.text()
    assert host.session.state.library_draft is draft
    if code in ("stale_save", "commit_outcome_unknown"):
        assert result.outcome is (Outcome.UNKNOWN if code == "commit_outcome_unknown" else Outcome.NOT_COMMITTED)
        assert not dialog.save_button.isEnabled()
        with pytest.raises(NamingSessionError) as error:
            host.save()
        assert error.value.code == "reconciliation_required"
        assert backend.calls.count("save") == 1
        with pytest.raises(NamingSessionError):
            host.use_loaded_library()
        backend.save_error = None
        complete(qtbot, host, host.reload)
        assert host.session.state.library_draft is draft and host.session.state.reconciliations
        assert not dialog.save_button.isEnabled()
        dialog.use_loaded_library()
        assert not host.session.state.reconciliations and not host.dirty


@pytest.mark.parametrize("code", [None, "invalid_document", "unsupported_schema", "permission_denied"])
def test_missing_and_unavailable_never_initialize(manager, qtbot, code):
    host, dialog, backend, _ = manager
    backend.library = None
    backend.error_on_load = code
    complete(qtbot, host, host.reload)
    assert not dialog.add_button.isEnabled() and not dialog.save_button.isEnabled()
    assert "不存在" in dialog.status_label.text() if code is None else code in dialog.status_label.text()
    assert backend.calls == ["load", "load"]


@pytest.mark.parametrize("route", ["reject", "escape", "close"])
def test_pending_close_responsive_and_late_commit_retained(manager, qtbot, route):
    host, dialog, backend, _ = manager
    host.edit("custom.one", "草稿", "{title}")
    backend.entered, backend.release = Event(), Event()
    backend.late_commit = True
    owner = get_ident()
    heartbeat = []
    host.save()
    try:
        qtbot.waitUntil(backend.entered.is_set)
        QTimer.singleShot(0, lambda: heartbeat.append(get_ident()))
        qtbot.waitUntil(lambda: bool(heartbeat))
        assert heartbeat == [owner] and all(thread != owner for thread in backend.threads)
        with pytest.raises(NamingSessionError) as error:
            host.save()
        assert error.value.code == "busy"
        if route == "reject":
            dialog.reject()
        elif route == "escape":
            qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        else:
            assert not dialog.close()
        assert dialog.isVisible() and host.session.state.pending
        assert host.session.state.cancellation_requested
    finally:
        backend.release.set()
    qtbot.waitUntil(lambda: host.session.state.pending is None)
    assert host.last_result.outcome is Outcome.COMMITTED and backend.library.revision == 1
    dialog.reject()
    assert not dialog.isVisible()
    assert host.last_result.observation.library == backend.library


def test_unknown_close_keeps_host_reconciliation(manager, qtbot):
    host, dialog, backend, decisions = manager
    host.edit("custom.one", "草稿", "{title}")
    backend.save_error = "commit_outcome_unknown"
    result = complete(qtbot, host, host.save)
    dialog._ask = lambda _: False
    dialog.reject()
    assert dialog.isVisible()
    dialog._ask = lambda reason: decisions.append(reason) or True
    dialog.reject()
    assert "unknown" in decisions and not dialog.isVisible()
    assert host.session.state.reconciliations[0].result is result
    assert backend.calls == ["load", "save"]


class ManualRunner:
    def submit(self, request, cancellation, callback):
        self.call = request, cancellation, callback


def test_clean_reload_updates_form_and_committed_rename_only(qtbot, tmp_path):
    runner = ManualRunner()
    host = make_host(tmp_path, runner)
    initial = NamingLibrary(templates=(TemplateDefinition("custom.one", "Original", "{title}"),))
    request = host.reload()
    runner.call[2](StoreResult(request, Outcome.READ_ONLY, observed(request.path, initial)))
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    qtbot.addWidget(dialog)
    select(dialog, "custom.one")
    updated = replace(initial.edit_template("custom.one", display_name="External",
                                           template="{artist} - {title}"), revision=1)
    request = host.reload()
    runner.call[2](StoreResult(request, Outcome.READ_ONLY, observed(request.path, updated)))
    assert dialog.name_edit.text() == "External"
    assert dialog.template_edit.text() == "{artist} - {title}"
    assert not dialog.form_dirty and host.session.state.library_draft is None
    dialog.name_edit.setText("Rename only")
    assert dialog.apply_form()
    dialog.save()
    request, _, callback = runner.call
    assert request.expected == observed(request.path, updated).token
    committed = replace(request.candidate, revision=2)
    callback(StoreResult(request, Outcome.COMMITTED, observed(request.path, committed)))
    final = host.session.state.library.library.resolve_template("custom.one")
    assert final.display_name == "Rename only" and final.template == "{artist} - {title}"
    assert host.session.state.library.token.revision == 2 and not host.dirty


def test_clean_reload_missing_selection_requires_explicit_choice(qtbot, tmp_path):
    runner = ManualRunner()
    host = make_host(tmp_path, runner)
    initial = NamingLibrary(templates=(TemplateDefinition("custom.one", "Original", "{title}"),))
    request = host.reload()
    runner.call[2](StoreResult(request, Outcome.READ_ONLY, observed(request.path, initial)))
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    qtbot.addWidget(dialog)
    select(dialog, "custom.one")
    updated = replace(initial.delete_template("custom.one"), revision=1)
    request = host.reload()
    runner.call[2](StoreResult(request, Outcome.READ_ONLY, observed(request.path, updated)))
    assert dialog.list.currentItem() is None
    assert dialog.name_edit.text() == dialog.template_edit.text() == ""
    assert not dialog.form_dirty and dialog.name_edit.isReadOnly()
    assert not dialog.apply_button.isEnabled() and not dialog.copy_button.isEnabled()
    assert "missing_template" in dialog.status_label.text()
    assert dialog.apply_form() is None
    assert host.session.state.library_draft is None and host.library == updated
    select(dialog, "builtin.downloader")
    assert dialog.template_edit.text() == updated.resolve_template("builtin.downloader").template


@pytest.mark.parametrize("dirty", ["form", "library"])
def test_reload_preserves_dirty_state_without_silent_new_base(manager, qtbot, dirty):
    host, dialog, backend, _ = manager
    select(dialog, "custom.one")
    if dirty == "form":
        dialog.name_edit.setText("Unapplied")
    else:
        host.edit("custom.one", "Draft", "{title}")
        select(dialog, "builtin.downloader")
        select(dialog, "custom.one")
    old_form = (dialog.name_edit.text(), dialog.template_edit.text())
    draft = host.session.state.library_draft
    backend.library = replace(backend.library.edit_template("custom.one", display_name="External",
                                                            template="{artist} - {title}"), revision=1)
    complete(qtbot, host, host.reload)
    assert (dialog.name_edit.text(), dialog.template_edit.text()) == old_form
    assert host.session.state.library_draft is draft
    if dirty == "form":
        assert dialog.apply_form() is None and "reload_required" in dialog.status_label.text()
        assert backend.calls == ["load", "load"] and host.session.state.library_draft is None
    else:
        assert draft.base_token.revision == 0 and host.dirty
        result = complete(qtbot, host, host.save)
        assert result.failure.code == "stale_save" and host.session.state.library_draft is draft
    assert backend.library.resolve_template("custom.one").template == "{artist} - {title}"


@pytest.mark.parametrize("custom_ask", [False, True])
@pytest.mark.parametrize("route", ["reject", "close"])
def test_ordinary_close_releases_dialog_and_native_objects(qtbot, tmp_path, custom_ask, route):
    # Deliberately do not register the Dialog with qtbot.addWidget: its teardown
    # calls deleteLater and would mask ordinary caller retention.
    host = make_host(tmp_path)
    destroyed = []
    owner = get_ident()
    host.destroyed.connect(lambda: destroyed.append(("host", get_ident())))
    dialog = TemplateManagerDialog(host, ask=(lambda _: True) if custom_ask else None)
    dialog.destroyed.connect(lambda: destroyed.append(("dialog", get_ident())))
    dialog.name_edit.destroyed.connect(lambda: destroyed.append(("editor", get_ident())))
    host_ref, dialog_ref = weakref.ref(host), weakref.ref(dialog)
    dialog.show()
    if route == "reject":
        dialog.reject()
    else:
        assert dialog.close()
    assert not dialog.isVisible() and not host.session.state.outcomes
    del dialog
    assert dialog_ref() is None  # No ownership cycle requiring cyclic GC.
    gc.collect()
    assert dialog_ref() is None  # Python wrapper release.
    assert ("dialog", owner) in destroyed and ("editor", owner) in destroyed  # Native destruction.
    assert host_ref() is host  # Caller still owns the long-lived Host.
    del host
    gc.collect()
    assert host_ref() is None and ("host", owner) in destroyed
    assert all(thread == owner for _, thread in destroyed)


def test_destroyed_dialog_does_not_discard_host_unknown(qtbot, tmp_path):
    runner = ManualRunner()
    host = make_host(tmp_path, runner)
    request = host.reload()
    runner.call[2](StoreResult(request, Outcome.READ_ONLY, observed(request.path, NamingLibrary())))
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    destroyed = []
    dialog.destroyed.connect(lambda: destroyed.append(get_ident()))
    host.add("Draft", "{title}")
    request = host.save()
    result = StoreResult(request, Outcome.UNKNOWN,
                         failure=StoreFailure("commit_outcome_unknown", "verify", request.path))
    runner.call[2](result)
    dialog.reject()
    reference = weakref.ref(dialog)
    del dialog
    gc.collect()
    assert reference() is None and destroyed == [get_ident()]
    assert host.last_result is result and host.session.state.reconciliations[0].result is result
    assert host.session.state.pending is None
    host.add("Another draft", "{title}")
    with pytest.raises(NamingSessionError) as error:
        host.save()
    assert error.value.code == "reconciliation_required" and runner.call[0] is request


def test_host_foreign_duplicate_and_stale_delivery(qtbot, tmp_path):
    runner = ManualRunner()
    host = make_host(tmp_path, runner)
    request = host.reload()
    callback = runner.call[2]
    foreign = replace(request, operation_id=uuid4())
    callback(StoreResult(foreign, Outcome.READ_ONLY, observed(request.path, NamingLibrary())))
    assert host.session.state.pending is request and host.last_result is None
    result = StoreResult(request, Outcome.READ_ONLY, observed(request.path, NamingLibrary()))
    callback(result)
    assert host.last_result is result
    second = host.reload()
    callback(result)
    assert host.session.state.pending is second
    host.session.set_library_draft(NamingLibrary().add_template(TemplateDefinition("custom.new", "New", "{title}")))
    draft = host.session.state.library_draft
    runner.call[2](StoreResult(second, Outcome.READ_ONLY, observed(second.path, NamingLibrary(revision=1))))
    assert not host.last_result_current and host.session.state.library_draft is draft
    assert host.session.state.library.token.revision == 0


@pytest.mark.parametrize("write", [False, True])
def test_confirmed_submission_rejection_is_displayed(qtbot, tmp_path, write):
    runner = ManualRunner()
    host = make_host(tmp_path, runner)
    dialog = TemplateManagerDialog(host, ask=lambda reason: True)
    qtbot.addWidget(dialog)
    if write:
        request = host.reload()
        runner.call[2](StoreResult(request, Outcome.READ_ONLY, observed(request.path, NamingLibrary())))
        host.add("New", "{title}")
    def reject(*args):
        raise SubmissionRejected("submission_failed")
    runner.submit = reject
    (dialog.save if write else dialog.reload)()
    assert host.session.state.pending is None
    assert host.last_result.failure.code == "submission_failed"
    assert "submission_failed" in dialog.status_label.text()


def test_failed_reload_retains_dirty_form_and_draft(manager, qtbot):
    host, dialog, backend, _ = manager
    select(dialog, "custom.one")
    host.edit("custom.one", "草稿", "{title}")
    dialog.name_edit.setText("未套用表單")
    draft = host.session.state.library_draft
    backend.error_on_load = "invalid_document"
    complete(qtbot, host, host.reload)
    assert host.session.state.library_draft is draft
    assert dialog.name_edit.text() == "未套用表單"
    assert not dialog.save_button.isEnabled() and not dialog.reset_button.isEnabled()
    with pytest.raises(NamingSessionError):
        host.save()


def test_delivery_failure_recovery_does_not_retry_store(qtbot, tmp_path, monkeypatch):
    runner = ManualRunner()
    host = make_host(tmp_path, runner)
    dialog = TemplateManagerDialog(host)
    qtbot.addWidget(dialog)
    original = host.session.accept_result
    def fail(result):
        raise RuntimeError("Receiver broken")
    monkeypatch.setattr(host.session, "accept_result", fail)
    request = host.reload()
    result = StoreResult(request, Outcome.READ_ONLY, observed(request.path, NamingLibrary()))
    runner.call[2](result)
    assert host.session.state.pending is request and host.undelivered_result is result
    assert "delivery_failure" in dialog.status_label.text()
    monkeypatch.setattr(host.session, "accept_result", original)
    dialog.delivery_button.click()
    assert host.session.state.pending is None and host.last_result is result
    assert host.delivery_failure is None


def test_host_retained_by_pending_callback_without_dialog_reference(qtbot, tmp_path):
    backend = Backend()
    backend.entered, backend.release = Event(), Event()
    runner = ThreadPoolStoreRunner(library_factory=backend.factory)
    host = make_host(tmp_path, runner)
    complete(qtbot, host, host.reload)
    host.edit("custom.one", "Saved", "{title}")
    ref = weakref.ref(host)
    host.save()
    del host
    try:
        qtbot.waitUntil(backend.entered.is_set)
        assert ref() is not None
    finally:
        backend.release.set()
    qtbot.waitUntil(lambda: backend.library.revision == 1)
    qtbot.waitUntil(lambda: runner.last_result is not None)
    assert runner.last_result.outcome is Outcome.COMMITTED
    qtbot.waitUntil(lambda: ref() is None)


def test_idle_host_has_no_adapter_ownership_cycle(qtbot, tmp_path):
    backend = Backend()
    host = make_host(tmp_path, ThreadPoolStoreRunner(library_factory=backend.factory))
    complete(qtbot, host, host.reload)
    reference = weakref.ref(host)
    del host
    assert reference() is None  # No cyclic GC, potentially on a worker, is needed.


def test_native_library_save_and_readonly_load(qtbot, tmp_path, monkeypatch):
    if os.name != "nt":
        pytest.skip("Native Windows required")
    assert not tmp_path.resolve().is_relative_to(Path(__file__).resolve().parents[1])
    isolated_appdata = tmp_path / "unused-appdata"
    monkeypatch.setenv("APPDATA", str(isolated_appdata))
    store = NamingLibraryStore(tmp_path / "library.json")
    store.initialize(Backend().library)
    host = make_host(tmp_path)
    dialog = TemplateManagerDialog(host, ask=lambda _: True)
    qtbot.addWidget(dialog)
    complete(qtbot, host, host.reload)
    host.edit("custom.one", "日本語・繁體中文", "『{title}』")
    result = complete(qtbot, host, host.save)
    assert store.load() == result.observation
    assert result.observation.token.sha256 == hashlib.sha256(store.path.read_bytes()).hexdigest()
    assert result.observation.library.artist_aliases == Backend().library.artist_aliases
    assert not isolated_appdata.exists() and not (tmp_path / "binding.json").exists()
    assert not list(tmp_path.glob("*.tmp"))
