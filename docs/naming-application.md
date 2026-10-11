# Naming Application Startup — Phase 3 / Slice 3B-2

The production entry point constructs the Controller at `PENDING` and calls
`MainWindow.start_naming_startup()` before showing the window. Tests may inject
an absolute Binding path and Store runner. Default Binding location remains the
formal per-account APPDATA path; path resolution failures block naming, not
silently select a cwd file. Local settings v3 retain their existing startup
warning / disabled Extraction fallback policy.

## Ownership and activation

`NamingApplicationHost` owns an independent NamingSession and background runner.
It is held by Main Window, not a short-lived Dialog or TemplateManagerHost.
Construction does not perform IO. Startup dispatches only LOAD operations:

- Missing Binding or confirmed `legacy_local` → `LEGACY_READY`.
- Confirmed Shared Binding → Load its Library → validate explicit selected ID,
  resource path and complete committed sources → atomic Controller activation.
- Binding / Library failure, missing Library, missing selected ID → `BLOCKED`.

No Initialize, Save, legacy import, migration, fallback selection, or mode switch
is performed. The Binding draft sets Session's Library resource cursor through
its public API; it is never an activation source. Activation reads confirmed
Session observations, not Library / Binding drafts or `resolve_template()`.
Template, Alias and Cleanup come from one Library; Extraction stays app-local.

Completion checks the full owned request, session generations, resource path,
Controller naming generation, current window ownership and cancellation/close
intent. Owned terminal results remain recorded even if obsolete or media busy;
they cannot activate. There is no deferred automatic retry or activation. All
Store IO stays in the runner, and Controller activation runs on the GUI thread.
An obsolete completion releases only its own pending ownership and records its
actual outcome; it does not change Controller readiness, error, generation,
revision, Preview, preflight or Undo. A current close/cancel completion instead
converges to `BLOCKED` (`startup_cancelled`) without rewriting the terminal
result. Cancellation of a superseded owner cannot block newer naming state.

Binding → Library sequential dispatch uses Runner's bounded successor handoff.
The Binding result may reach the GUI before its QRunnable exits. If `tryStart`
finds that previous runnable still occupying the private pool, one owned Library
successor is queued with `start`; the same single thread runs it only after the
Binding runnable returns. Session pending / Runner active identity remain held
through this wait, including cancellation and close. There is no timing delay,
Store retry, additional thread, or unbounded queue.

## Window policy

A separate status label distinguishes loading, local ready, shared ready and
blocked source errors. Template validation remains independent. Controller gates
remain authoritative for Scan, preflight and execution; Undo eligibility and
real terminal media outcomes retain their existing contracts.

Shared / loading / blocked states disable local Alias/Cleanup editors, and their
direct handlers also reject editing. Shared rules are read-only in this slice.
Format Editor remains session working text. No selector or manager entry exists.

Main Window keeps naming close owners separately from media busy state. Pending
naming operations request cancellation and reject immediate close; the event
loop stays alive until terminal delivery, after which the user may close again.
Close does not call waitForDone or terminate a thread. Future Manager owners can
join this list, but must provide their own draft / reconciliation close policy.

Runner callback failure is recoverable by re-delivering its retained terminal
result, never repeating Store IO. An owner-thread timer checks that delivery
diagnostic while pending; persistent receiver failure keeps the close guard
closed and displays an explicit error. Unknown writes are not issued by startup
(all startup results are READ_ONLY). Future write clients must retain Session's
UNKNOWN reconciliation requirements and warn / reconcile explicitly, not retry
or infer non-commit from cancellation or callback failure.

## Deferred boundaries

Selector / persisted selection change / Template Manager wiring are 3B-3.
Shared Alias/Cleanup editing is Slice 4. Legacy import, initialization, mode and
Library path switching are Slice 5. Existing Core, Stores, Binding schema, local
settings v3 and media mutation semantics are unchanged.

Related: [naming-activation.md](naming-activation.md),
[naming-session.md](naming-session.md), [naming-binding.md](naming-binding.md),
[template-manager.md](template-manager.md).
