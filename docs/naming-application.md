# Naming Application Host — Startup / Explicit Selection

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

Startup performs no Initialize, Save, legacy import, migration, fallback selection,
or mode switch. The Binding draft sets Session's Library resource cursor through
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
direct handlers also reject editing. Shared rules are edited in the Manager,
not through these app-local editors.
Format Editor remains session working text. Shared Template Selector is wired
as described below, together with the Template Manager entry.

Main Window keeps naming close owners separately from media busy state. Pending
naming operations request cancellation and reject immediate close; the event
loop stays alive until terminal delivery, after which the user may close again.
Close does not call waitForDone or terminate a thread. The current Manager Host
and live Dialog participate in the multi-owner close protocol described below,
including their aggregate form/draft and reconciliation close policy.

Runner callback failure is recoverable by re-delivering its retained terminal
result, never repeating Store IO. An owner-thread timer checks that delivery
diagnostic while pending; persistent receiver failure keeps the close guard
closed and displays an explicit error. Unknown writes are not issued by startup
(all startup results are READ_ONLY). Future write clients must retain Session's
UNKNOWN reconciliation requirements and warn / reconcile explicitly, not retry
or infer non-commit from cancellation or callback failure.

## Explicit selection — Slice 3B-3A

These Host APIs are now used by the Main Window Selector (3B-3B1). Format Editor,
startup entry point, local settings v3 and Manager remain unchanged. The Host
itself supplies no consent UI or working-template override activation.

`request_template_selection(template_id)` returns a UUID intent identity. All
selection/review/adoption APIs require the Host's owner thread, rejecting foreign
threads before Controller or Session mutation. Selection requires current
Shared-ready committed Binding/Library matching the Controller's
active sources, media idle, no pending operation or unresolved reconciliation,
and clean working text (exactly the active definition's template). Dirty text is
rejected, not discarded; invalid/missing IDs, including None, are rejected before
changing readiness, Session drafts or Preview. Unresolved Binding candidates
cannot be silently rebased. A clean resource cursor may explicitly be rebuilt
from the confirmed Binding base through Session public APIs.

After admission, the Host closes the naming gate (`PENDING`), invalidating old
plan/preflight eligibility while preserving Undo. One immutable intent captures
Controller naming generation and input revision after this deliberate transition.
Successor dispatch does not recapture a newer Controller generation. Each result
must match the full pending request, intent ID, Session generations/resource path,
current owner and captured Controller inputs before further IO or activation.
Owned obsolete outcomes are recorded and release only their own pending slot;
they do not modify the newer Controller or dispatch another operation.

Before each selection/review Store dispatch, a short-lived Host admission guard
owns the synchronous `changed` notification and submission. Reentrant requests
are busy; Close returns false during admission. Before a Session request exists,
close suppresses IO rather than inventing a Store outcome. After notification,
the captured intent/owner, Controller inputs and Session generations are checked
again; obsolete admission cannot submit or mutate newer Controller state. Once
Session pending exists, its cancellation Event and normal close guard take over.
The Host guard is released in `finally`, including synchronous submission failure;
it adds no queue, wait, retry or delayed dispatch. Repeated close notifications
do not recursively emit `changed` while admission is reserved.

The flow is:

```text
SAVING (Binding CAS)
→ confirmed COMMITTED Binding
→ RELOADING_LIBRARY (same intent, background LOAD)
→ confirmed valid Library + explicit selected ID
→ atomic NamingConfigurationSnapshot activation
→ ACTIVATED / SHARED_READY
```

Binding Save success is distinct from activation. Template, Alias and Cleanup
are taken from the reloaded committed Library, not Session drafts; Extraction
remains app-local. Only confirmed COMMITTED Save triggers the Library LOAD.
Binding and Library are separate resources, not a cross-file atomic transaction.
Library bytes/definitions are never written by this Host.

`selection_observation` is a frozen projection of persisted selected ID (last
current confirmed Binding observation), candidate ID, active selected ID, intent
ID, phase, pending request, structured failure, confirmed Save result and unresolved
Session reconciliations. It is not a claim about the file's eternally current state.
An obsolete committed Save remains visible in `committed_save` even if Session's
generation guard correctly prevents replacing its newer Binding observation.

Failure remains fail-closed. Candidate/base and actual outcomes are retained;
there is no write retry, fallback selection, compensation or old Binding restore.
After confirmed Save, activation failure/cancellation/media busy uses Controller
error `selection_saved_activation_unavailable`; the observation retains the
specific underlying structured failure and committed Save independently. Before
confirmed Save, the structured failure code is presented directly. Ambiguous
dispatch keeps pending ownership and cancellation until terminal delivery.

Close/cancel does not convert COMMITTED to NOT_COMMITTED. It suppresses further
Reload/activation, records the actual terminal result and blocks current naming.
Cancellation of obsolete intents cannot change a newer Controller. Media-busy
observations are retained but never automatically activated when media becomes
idle; the caller must explicitly request a fresh source review.

### Read-only review / explicit adoption seam

`reload_selection_sources()` creates a new explicit review intent, returning its
UUID. It reads Binding, using `NamingSession.reconcile()` when a Binding stale/
unknown requirement exists, then loads the same Shared Library. It does not Save,
discard/rebase a candidate, acknowledge reconciliation or activate. External
Legacy mode/path changes and missing selected IDs fail closed; mode/path switching
is outside this slice. Successful review ends at `REVIEW_READY`, with the naming
gate still closed until the caller decides.

`adopt_selection_sources(intent_id)` is explicit consent to adopt those current
reviewed values and discard the retained Binding candidate. It requires media
idle, clean working text (or explicit `discard_working_text=True` consent), a current exact review ID/generation/revision, unchanged
Session generations, and fully validated committed sources. It uses one formal
Controller activation, acknowledges only reconciliations observed at that Binding,
then recreates a clean cursor through Session APIs. Foreign or superseded consent
is rejected. Reading/adopting current values does **not** prove which historical
UNKNOWN Save committed; its original outcome remains UNKNOWN in Session history.
No reload automatically retries a Save or silently adopts an external change.

The Selector provides working-text discard/cancel confirmation. Manager integration
now provides explicit adoption of Application-reviewed Library values and multi-owner
exit consent. It is not a general interactive unknown reconciliation workflow.
The Host retains unresolved records in memory; there is
no persistent recovery/history and no filesystem watcher.

## Main Window Shared Template Selector — Slice 3B-3B1

The ComboBox uses stable template IDs as item data and displays Built-in/Custom
names from the confirmed Library catalog. It shows the active ID, never treating
the candidate or newly persisted ID as activated. Missing active IDs leave no
selected row; there is no default fallback. Separate text shows persisted,
candidate and active IDs, phases, structured failures and unresolved outcomes.
Programmatic refresh blocks signals; only user `activated` dispatches selection.

Legacy, naming pending/blocked, media busy, pending Store work, unresolved
reconciliation or observations inconsistent with the active snapshot disable
selection. The handler also checks these preconditions, not only widget state.
Selection sends an intent to the existing Host; GUI performs no Store IO, draft
writes, CAS, template rendering or activation of its own.

Selecting a different ID with dirty working text prompts discard/cancel, defaulting
to cancel. Cancel preserves text/configuration and performs no Save. After explicit
consent, the existing Controller working-text setter temporarily restores the
active committed template so the formal Host can admit selection. This is not an atomic override
or Library edit. Confirmation may process events, so host identity, readiness,
media state, snapshot, input revision and naming generation are rechecked before
discard. Superseded consent does not change newer inputs. Selecting the already
active ID is a no-op, including dirty text.

`selection_owner_available` is a read-only Host hint computed from existing
QObject validity, owner-thread/ownership, closing and admission flags. It performs
no IO and does not grant admission or validate sources/templates. GUI checks it
again after confirmation (also checking Window validity); a closed/disposed owner
does not discard working text. This check alone is not a reentrancy guarantee.

If the Host synchronously rejects before accepting any new selection intent or
pending request, GUI conditionally restores its temporary text only while Window,
Controller/Host identities, active configuration, input revision, clean text,
intent identity and complete Session state still match the checkpoint. Restoration
uses the normal text setter, advancing revision and invalidating plans; it never
restores old Preview/preflight eligibility. A newly closed PENDING/BLOCKED gate
may advance naming generation without changing inputs/sources; text restoration
preserves that newer gate, generation and error, never rewinding them. A changed
generation with an open gate is not rolled back. Newer inputs/owners are not overwritten.
Once an intent is accepted, even synchronous submission failure/cancellation or
later NOT_COMMITTED/stale/UNKNOWN is not admission rollback. Accepted selection
outcomes and newer active configuration remain under the existing Host policy.

Binding COMMITTED shows persisted/active divergence while Library Reload runs.
Only confirmed Host activation updates the editor and active ComboBox selection.
Failed activation, stale and UNKNOWN remain explicit, with no retry, compensation
or implicit fallback. This slice displays blocked recovery requirements but adds
no general Binding recovery button; Library reviews originating from Manager Save
have an explicit adoption button, described below.
Preview/preflight invalidation, Undo preservation and pending close remain owned
by the existing Controller/Host contracts. Shared Alias/Cleanup use the Manager
draft/Save/Review/Adoption workflow, not the local editors.

## Deferred boundaries

General Binding recovery UI and Shared Library A→B switching remain deferred.
Shared Alias/Cleanup editing is provided by the Manager. Shared-first initialization
and first connection are provided by the Slice 5C/5D flows below; this does not
complete every Library lifecycle operation. Legacy import and full bidirectional
Legacy/Shared mode switching are not provided. Existing Core, Stores, Binding schema, local
settings v3 and media mutation semantics are unchanged.

## Template Manager integration foundation — 3B-3B2a

These Host seams are used by the Main Window integration below. Startup,
Controller activation and Format Editor contracts remain unchanged.

`register_template_manager(manager)` links one caller-owned, idle Manager to
the current Shared-ready committed Binding/resource and naming generation. It
performs no IO or signal connection. Keep the Manager alive independently;
the registration holds only a weak reference. Existing outcomes at registration
are excluded: registration cannot retroactively authorize an old Save. The link
is replaced explicitly, not inferred from a path or display name. Working-text
edits are allowed; changes of naming source/generation invalidate the link.

`review_committed_library_change(notice)` requires that registered Manager's
current Session-accepted Library SAVE result, original result object identity,
owner ID, operation ID and exact resource path. Foreign, fabricated, duplicate,
obsolete, read-only, NOT_COMMITTED/stale and UNKNOWN notices cannot claim a
confirmed change. Registration is in-process ownership validation, not a security
boundary against arbitrary Python code that can modify objects. Only operation
IDs are remembered for deduplication; Session history remains the outcome record.

On acceptance the Host closes the naming Gate and invalidates Preview/preflight,
preserving working text, input revision, Undo and in-flight media outcomes. It
creates a review-only intent with captured Controller generation/revision and
uses **its own** Session/Runner for a Library-only background LOAD. No Binding
Save, selection change, Manager draft activation, draft rebase or automatic
adoption occurs. Read-only review may complete while media is busy; adoption
still requires idle media. Missing/corrupt/unavailable Library or missing selected
ID remains BLOCKED. Owned obsolete results are recorded without modifying newer
Controller state or dispatching successor IO. The existing admission guard also
protects this LOAD from synchronous `changed`/Close reentrancy.

`reviewed_library` exposes only the current Application-confirmed LOAD at
`REVIEW_READY`; even identical naming values leave the Gate closed. Explicit
`adopt_selection_sources(intent_id)` defaults to clean-working-text-only. Explicit
`discard_working_text=True` allows one validated atomic activation after consent;
it does not preserve working text as an override or use temporary setters. New Manager pending writes,
unresolved outcomes or later confirmed Saves prevent adopting an older Manager
review. A subsequent current committed notice can start another explicit review
while the same owned review Gate is closed. Only this Host's deliberate Gate
transition advances its registration checkpoint; late callbacks never recapture
an externally changed generation. An expired bounded Manager history requires
fresh source review rather than trusting an unverifiable notice.

### Manager observation freshness — Slice 4C

Each Manager-originated review captures the Manager's confirmed Library token
and one accepted terminal-result identity as a checkpoint before dispatch. It
does not capture a Manager draft or require Manager/Application tokens to match:
an Application-owned LOAD may legitimately observe a newer external version.

Eligibility checks the existing bounded Session outcome history from that
checkpoint. A later Library LOAD with a different full token (path/revision/raw
bytes hash), Missing result or failed read invalidates the old review. Equal-token
Reload is allowed; revision alone is not sufficient. An intervening A -> B -> A
cannot resurrect the original review. Missing history fails closed, as do pending,
sealed/closing or unresolved Manager operations. No watcher or second history is
introduced. A fresh explicit Application-owned source review is required before
adoption can continue; no stale/UNKNOWN Save is replayed, merged or rebased.

Adoption rechecks local owner/Session identity, closing/reservation/pending state,
intent and accepted LOAD identity, observation, generations and Manager freshness
after the last external ownership callback. This final admission check performs
no callbacks, notifications, Store IO or event processing before atomic Controller
activation. A Close accepted inside an ownership callback rejects the old
adoption; a vetoed coordinated Close does not permanently disable valid adoption.

### Multi-owner close protocol

`close_preflight()` does not perform Store IO or permanently close an owner; its
external ownership predicate may synchronously reenter. Local checkpoint fields
are collected after that predicate returns. Use
`TemplateManagerDialog.close_preflight()` for an open Dialog, not its Session as
a generic owner, so unsaved form state participates. A closed Dialog's retained
Host still exposes draft/pending/unresolved state independently.

`naming_close.commit_naming_close(*checks, allow_unresolved=False)` first reserves
all participating admissions with one temporary identity. Acquisition uses plain
fields on the supported Application/Manager Hosts, with no external callbacks,
signals or event processing between owners. Arbitrary owner implementations must
not be substituted for these internal adapters. Only then does it evaluate
potentially reentrant ownership validation. Save/Reload/Selection/review/startup
admission is rejected while reserved; nested close cannot steal the reservation
or permanently close an owner. Reservation is not a Session operation or seal.

A final callback-free pass checks every local Host/Session/Controller/Dialog
checkpoint again, catching changes to an earlier owner during a later predicate.
No external callbacks or event processing occur from that final pass through
sealing. Dirty form/draft,
pending/admitting work, media busy or unapproved unresolved outcomes veto. Pending
owners receive cancellation without converting their real terminal outcomes.
A veto or validation exception releases every owned reservation in `finally`
without permanently closing other owners. On approval all owners are sealed; no
new Host Save/selection/review admission is permitted. Forged flags, stale form
or owner state and missing/deleted owners are rejected. Explicit unresolved exit
consent preserves records; it is not reconciliation or proof of non-commit.
Real terminal delivery remains permitted during reservation; if it changes a
checkpoint, close is rejected, but COMMITTED/UNKNOWN and reconciliation remain
recorded. The coordinator does not pump a Qt loop, wait for workers or retry IO.

The caller must include **all** owners and the actual open Dialog, obtain consent,
then collect fresh checkpoints. Main Window now enforces this protocol for its
Application Host, retained Manager Host and actual open Dialog. Never invoke standalone sticky `request_close()` on one
owner before learning whether another owner vetoes.

Related: [naming-activation.md](naming-activation.md),
[naming-session.md](naming-session.md), [naming-binding.md](naming-binding.md),
[template-manager.md](template-manager.md).

## Main Window Manager integration — 3B-3B2b

The Shared-ready, media-idle Window exposes “管理範本…” using one WindowModal
Dialog opened with `open()`. Main Window retains its Manager/Runner independently
of the Dialog. Manager and Selector admissions are mutually exclusive; Legacy,
pending, blocked and unresolved states cannot open a new Manager. Direct handlers
check availability too. Current confirmed persisted Binding ID protects deletion;
invalid/unknown context changes protection to `None`, not an empty tuple.

Session-accepted COMMITTED SAVE notices pass registered-source ownership checks
and initiate the Application's own Library-only LOAD. One bounded latest notice
can await an existing LOAD; it is not a second outcome history. Foreign, duplicate
and obsolete notices do not authorize IO or alter newer Controller state.
Current stale/UNKNOWN Save failures block naming without replaying writes.
Manager drafts never supply Selector definitions or activation values.

Review keeps working text and Undo, closes the naming gate and invalidates old
Preview/preflight. Explicit adoption offers adopt/discard, later and Cancel
(default Cancel); returning from confirmation rechecks owner, intent, revision,
generation, Session state and idle media. Later/Cancel leave the gate closed.
Adoption uses the formal Host API and one Controller activation, not text setters.
Its owned Manager registration advances before synchronous change notification,
so a subsequent Save is reviewed against the new current source.
`manager_notice_current()` is a readonly provenance guard for failure presentation,
not persistence, admission or activation authority.

Window exit collects all retained owners, respects actual Dialog dirty/pending
policy, and separately warns about unresolved outcomes even after Dialog close.
Fresh close checkpoints and all-owner reservations precede sealing. A veto leaves
owners usable; pending work receives cancellation, never proof of non-commit.
Admission cancellation before Session pending is intent-scoped through
`cancel_close_admission()`. Accepted exit prevents new Window/Host admissions;
workers are not terminated or synchronously waited on.

An already-running Manager close confirmation vetoes Window Close before another
`reject()` or Host sealing. Dialog's readonly `close_in_progress` guard spans
the entire close flow, including dirty/UNKNOWN prompts; nested Dialog requests
do not clear the outer guard. Guard and attempt counter are part of Dialog close
checkpoints, so a completed/cancelled intervening attempt invalidates old checks.
This is not permanent Host closing. After the original confirmation finishes,
Window exit starts again from fresh observations and unresolved consent.

General blocked-source recovery, initialization,
mode and path switching are not added by that integration. Restart may be needed to
re-establish a source after blocked Manager outcomes. No settings/schema, Core,
media execution or package version changes are part of this integration.

## Shared-first read-only candidate Preview — Slice 5A

`request_candidate_preview(absolute_path) -> UUID` is an explicit Host-only seam,
not a Main Window action or a mode switch. It requires completed Legacy startup
with a confirmed Missing Binding or loaded `legacy_local` Binding, media idle,
no drafts/reconciliation, and current owner/Controller/Session identity. Shared
startup failures and repair are deliberately deferred. Existing Shared Selector
admission still requires its active Shared configuration.

The Session previously required a Shared Binding draft (and hence a Template ID)
to choose a Library cursor. `NamingSession.load_library_candidate(path)` is the
minimal read-only alternative: it requires idle, draft-free, reconciled state and
a confirmed Missing or `legacy_local` Binding. Confirmed Shared, unavailable or
not-yet-loaded Binding observations are rejected before cursor/generation mutation
or submission, even when the Binding draft is empty. Ordinary Shared startup and
Reload continue to use the unchanged `load_library()` API. The candidate seam
uses official Store spelling admission, advances the session-wide draft generation,
clears the old Library observation and dispatches the ordinary Library LOAD.
It does not change Binding observation/generation or create any draft. Native
filesystem/path validation and parsing still occur in the original background
Store Runner; there is no JSON reader or second persistence implementation here.

The Host retains one immutable candidate intent and, at most, one latest waiting
replacement. It captures Host/Session/Controller identities, the exact Binding
observation and generation, Session generation, Controller input revision/naming
generation, admitted path, intent UUID and the submitted request identity. Repeated
requests (including the same path) create new intent identities, never reuse old
consent. Superseding a pending candidate requests cancellation but retains the old
pending request until its real terminal delivery. Only the latest explicit waiting
candidate can then LOAD, after revalidating its original checkpoint; intermediate
candidates are not queued. This is not a write retry or automatic activation.

`candidate_preview` returns a frozen `CandidateLibraryPreview` projection: path,
Binding source, owner/session/intent IDs, operation ID, accepted terminal result,
confirmed Loaded Library/token, immutable available Template catalog, structured
failure, phase and current eligibility. There is **no selected Template ID** and
no default selection. Missing remains a Missing observation; corrupt/unsupported/
permission/busy errors retain their distinct Store failures and never become an
empty Library. Eligibility requires the current intent, exact accepted LOAD and
observation, unchanged source generations/inputs, idle media, no pending work or
reconciliation, and live unreserved/unclosed ownership. A retained projection is
a point-in-time report, not a live lease or authority for future writes; clients
must ask the Host again. External edits not yet observed are not detected.

Admission owns synchronous notifications before dispatch. External ownership
callbacks are followed by callback-free local identity/lifecycle checks. Accepted
Close, admission cancellation or a newer input/source suppresses subsequent IO;
foreign/duplicate results cannot release another request. Owned obsolete results
still enter Session terminal history and release only their pending ownership,
but cannot make the candidate eligible. `cancel_candidate_preview()` invalidates
the intent and requests cancellation of any owned LOAD; it does not detach the
worker. Close reservations/checkpoints include the candidate, and the existing
pending-close/lifetime/terminal-delivery contract remains in force. Ownership
callback exceptions propagate without granting eligibility or erasing an already
accepted terminal result.

Pure candidate Preview does **not** change Controller configuration, readiness,
input revision, naming generation, media Preview/preflight, Undo or app-local
Extraction. In particular it does not close the Legacy naming gate or enable
`SHARED_READY`. It performs no Binding Save, Library Initialize/Save, selection,
legacy settings rewrite, Adoption, Scan or media mutation. Explicit Template
selection, consent, Binding CAS and activation belong to a later slice. No new
Legacy activation, import wizard, GUI entry or Shared repair is provided here.

## Connect existing Library / persist / review — Slice 5B-1

`request_library_connection(preview_id, template_id) -> UUID` is an explicit
Host-level connection confirmation, not a GUI entry. It only consumes this Host's
current eligible accepted Candidate LOAD from a confirmed Missing/Legacy Binding.
The Template ID is mandatory and resolved against that confirmed Library; `None`,
unknown IDs and default fallback are not accepted. The canonical token path is
persisted. Validation and the final callback-free admission precede any mutation.

The connection source is frozen and retains owner/Session/Controller identities,
Preview ID, accepted LOAD result (including path/revision/raw hash) and original
persisted Binding identity. It extends the existing bounded selection intent,
not a second Session, outcome history or persistence system. Session generations
and operation UUIDs are captured by the normal Store requests. Once the Shared
Binding draft is created, the old 5A Preview is intentionally invalid; it does not
need to remain eligible or become a fresh grant. The connection owns progress.

```text
confirmed Candidate + explicit ID + connection consent
→ Gate PENDING + Shared Binding draft
→ background Binding CAS SAVE
→ accepted COMMITTED Binding
→ Application-owned load_library() (NOT load_library_candidate())
→ validated explicit ID + new accepted Library result + fresh Review UUID
→ REVIEW_READY, still PENDING, NO Adoption/Activation
```

Missing uses the original Missing expected; Legacy uses the original Loaded
token. The Library and local settings are not written. Normal working Template,
Alias/Cleanup, input revision, Undo and Extraction remain unchanged. Only the
readiness transition invalidates old media Preview/preflight and naming generation;
it cannot revive an old Scan. Existing media terminal outcomes retain their usual
ownership. Pending writes reject duplicate connection/Preview requests.

`connection_observation` is a frozen point-in-time view with connection ID, path,
explicit selected ID, phase, persisted Binding observation, accepted COMMITTED
Save (if any), Review ID/result/current Library, token-change flag, structured
failure, pending request and unresolved reconciliations. `requires_confirmation`
is true before First Adoption: persistence/review alone grants no Adoption permission. `review_library` is only
exposed for the current accepted LOAD and unchanged operation/source ownership;
a retained projection is not a live lease. Any full-token difference from the
Candidate, even an equal-revision/different-hash edit, sets `token_changed`.
The original candidate consent must not authorize adopting that changed source.
Missing selected IDs block review; they never resolve to the Library default.

`reload_connection_sources(connection_id)` explicitly reads Binding (using the
formal reconciliation API when required), validates the SAME path and selected ID,
then LOADs Library. It creates a fresh Review ID, never saves, rebases/discards the
Binding draft, acknowledges an unresolved outcome, changes target or activates.
An observed Legacy/Missing/different Shared source fails closed. UNKNOWN remains
UNKNOWN even if the current source matches the intended connection. No write is
automatically retried. `cancel_library_connection(connection_id)` invalidates
progress and cancels pending work, but retains its real terminal ownership.

Failure policy (for an operation still owned by this connection):

| Event | Persistent Binding | Session / Controller |
| --- | --- | --- |
| Invalid/stale Preview or ID, rejected before admission | No write | No draft/Gate change or submission |
| Admission cancelled/closed/obsolete | No new Save from that admission | Retain candidate draft if already created; no late progress; Gate stays closed |
| Missing-base `already_exists` / Loaded-base `stale_binding` | May contain another writer's document | Retain actual failure/base; BLOCKED, no retry |
| Save NOT_COMMITTED | This Save did not commit; external edits remain possible | Retain draft/result; BLOCKED |
| Save UNKNOWN | Commit may have occurred | Retain UNKNOWN/reconciliation; BLOCKED, read-only recovery |
| COMMITTED + failed Library LOAD / missing selected ID | Shared connection is saved | Retain COMMITTED independently; BLOCKED, no activation |
| Review token changed | Shared connection is saved | New Review and changed-token indication; fresh consent required in 5B-2 |
| COMMITTED + accepted Close/cancel | Shared connection remains saved | Record real outcome, suppress successor IO / activation |
| Reconciliation observes another source | Actual observed document is retained | BLOCKED; no target switch, rebase or acknowledgement |
| Restart before current-session Adoption | Whatever Binding actually reached disk | Existing startup may automatically activate valid Shared; no rollback/history inference |

Close reservations and synchronous notification admission guards cover the same
selection intent. Callback-induced cancellation, ownership/input changes or Close
are rechecked before IO; accepted foreign/duplicate results cannot release another
pending request. Owned obsolete COMMITTED/UNKNOWN results are still recorded but
cannot block or overwrite newer Controller state. A Host-owned failure gate change
updates only that connection's recovery checkpoint before emitting notifications.
Submission rejection is terminal BLOCKED, not an idle false SAVING indication.
Ambiguous dispatch retains pending/cancellation until the real terminal result.

Terminal delivery rechecks local request/intent ownership and captures the latest
Session cancellation **after** the external ownership predicate returns, before
accepting the result clears pending cancellation. A Close Coordinator veto may
still cancel pending work: its true COMMITTED/UNKNOWN/LOAD outcome is retained,
but cancellation prevents successor Library LOAD and Review publication.
Dispatch exception recovery uses a callback-free checkpoint of the original
intent, Controller and Session state. An obsolete exception is retained as an
obsolete intent failure; it cannot overwrite newer Controller state, adopt a new
generation or regain reload eligibility. A real pending submission remains owned
until terminal delivery, even when submission subsequently raises.

**Persistence warning:** connection consent saves the app-local Shared Binding.
Although the current session still awaits Adoption, next startup can activate
Shared automatically. Later/Cancel in a future Adoption UI does not undo Binding.
There is no cross-file/Controller ACID transaction or automatic rollback.

The existing Shared Selector/review/adoption guards are unchanged. A first
connection cannot use `adopt_selection_sources()`; its dedicated Host API is
described below. Initialize (5C), existing-Library GUI (5D-1) and creation GUI (5D-2) are described below; Shared A→B switching (5E), import,
cross-Library Manager lifecycle and source watching are not provided here.

## First Shared Adoption / restart safety — Slice 5B-2

`adopt_library_connection(review_id, *, confirm_replace_working_configuration: bool)`
is a Host-only, owner-thread API. It performs no Store IO, saves no settings and
does not obtain consent for the caller. The caller must explicitly confirm:

> 採用後會替換目前工作中的範本、藝人別名與標題清理；Extraction 保持本機設定。
> 原本機設定檔不會被修改。Shared Binding 已保存，重新啟動仍可能自動啟用 Shared。

Only a real `bool` is accepted. `False` means Later: no ownership callback,
activation, readiness change, Review discard or Binding rollback. A still-valid
Review can be confirmed later. Explicit `cancel_library_connection()` abandons
the intent instead; it never writes Legacy back to disk. No GUI prompt or entry
is added here. Existing Shared dirty-working-text admission is not used for this
full replacement, and the existing Shared-only APIs are not relaxed.

True admission requires the current Host-owned connection, no active Shared
configuration, a retained accepted Binding SAVE/COMMITTED result and a current
Application-owned Library LOAD/READ_ONLY Review. The caller must provide that
Review UUID, not a Candidate/connection/Template ID. Selected ID, canonical paths,
full Binding token, Library observation identity/token and Store request generations
must agree. The currently observed Binding must match the original COMMITTED
observation's token and contents, even if a different hash still names the same
path/ID. No rebase or retry is offered. UNKNOWN (even with matching reconciliation
readback), pending work and any unresolved reconciliation reject First Adoption.

Candidate A / Review B is allowed only with B's Review UUID and fresh confirmation;
equal revision with different raw-byte hash still means a different Library source.
Every explicit connection Reload creates a new Review UUID, including same-token
Reload. A→B→A never resurrects the first Review. Latest accepted LOAD identity,
Session state/generations and Controller revision/generation must still match.
This checks observed state, not external edits that have not been loaded; there
is no watcher or atomic transaction with the files during activation.

Admission is reserved before the external ownership predicate. Nested Adoption
is busy; Close Coordinator veto can cancel the admitted operation without sealing
the Host. After the last external callback, snapshot construction and final
eligibility are callback-free. Host/Session/Controller identities, Qt validity,
closing/reservation/cancellation, intent/Review/result/observations, media idle,
generations and reconciliation are rechecked before the direct official
`apply_naming_configuration()` call. Reentrant cancellation, Close, newer inputs,
Session/Controller replacement or a new Review cannot authorize the old call.
Failures propagate using the existing exception types; they do not block or
overwrite a newer Controller, consume a valid Review or fabricate Store results.
The admission guard is released in `finally`, including exception/destruction
paths, and only its matching admission-cancellation marker is cleared.

Activation uses the same confirmed Library for Template/Alias/Cleanup and the
current valid app-local Extraction. Controller validation and atomic application
remain authoritative: input revision changes once for changed values; source/gate
changes invalidate naming generation, Preview and Preflight; Undo and in-flight
snapshots remain intact. Success marks the connection ACTIVATED before releasing
admission and emitting `changed`. Its projection no longer requires confirmation
for that active snapshot, and the old First Adoption cannot run again. No Session
draft/base rewrite or reconciliation acknowledgement occurs. Ordinary Shared
Selector operations can then use their existing admission contract.

Restart always starts a new Host from the actual persisted Binding. A COMMITTED
connection may start Shared without a prior in-session Adoption, including after
Later or abandonment. Missing/corrupt Library or missing selected ID stays BLOCKED,
with no fallback or default ID. A persisted file matching a previous UNKNOWN may
also start normally, but cannot prove that previous write's ownership or change
its historical UNKNOWN outcome; that in-memory history is not persisted.

## Explicit new Library initialization — Slice 5C

`request_library_initialization(missing_preview_id, *, confirm_initialize: bool)`
is an owner-thread Host API, exposed by the Slice 5D-2 GUI below. Only strict `True` authorizes
creation; `False` returns without ownership callbacks, mutation or IO. The UUID
must identify this Host's current accepted **Missing** Candidate LOAD. Missing
Previews remain ineligible for ordinary connection. Caller-supplied paths,
observations, documents and Template IDs are not accepted by this API.

Admission binds the original Host/Session/Controller identities, Missing/Legacy
Binding observation, Missing LOAD/result/path and both Session and Controller
generations. Unread/unavailable/Shared Binding, drafts, pending work, unresolved
outcomes, close/reservation, media work, stale/duplicate intents and wrong-thread
calls reject before mutation. The admission guard precedes synchronous `changed`
notification and ownership callbacks; final local checks are callback-free. An
exception or ownership change cannot rebase the original intent onto newer state.

The fixed seed is official `NamingLibrary()` (revision zero, built-in catalog,
no custom Templates/Alias/Cleanup). Nothing is copied from Legacy or working
configuration. The existing Session `set_library_draft()` / `initialize_library()`
and background Runner invoke official Store no-replace initialization. Existing
files, including corrupt files or a concurrent creator's document, are never
overwritten. Initialization does not write Binding/local settings or change
Controller configuration/readiness, Extraction, Undo or media snapshots.

`initialization_observation` is an immutable point-in-time projection, not an
authorization lease. It exposes initialization UUID/path, phase, correlated
request, accepted Initialize terminal result, fresh Candidate UUID (if any),
Store failure and cancellation. It retains only the latest bounded intent, using
existing Session outcome/reconciliation history rather than a second history.
Phases distinguish initializing, handoff, loading_candidate, ready, blocked and
`created_but_handoff_incomplete`. A ready phase describes completed handoff;
consumers must still request the current `candidate_preview` and check its current
eligibility before connecting.

Initialize results have dedicated routing, never Startup/Selection routing.
True COMMITTED/NOT_COMMITTED/UNKNOWN results are delivered to Session even after
Close, cancellation, owner replacement or a throwing ownership callback. Latest
cancellation is captured **after** that callback and **before** accepting the
terminal clears Session cancellation. Exceptions propagate; they cannot authorize
a successor or overwrite newer Controller state. Synchronous submission rejection
is terminal, whereas ambiguous accepted-then-throw submission retains real pending
ownership/cancellation until terminal delivery. No write is automatically repeated.

Only accepted COMMITTED with the original checkpoint still current may hand off:

1. Verify that the exact clean committed draft still belongs to this Initialize.
2. Call public `discard_draft(Resource.LIBRARY)`; advance only the expected Session
   generation for this cleanup, never recapture newer Controller authorization.
3. Use the existing Candidate Preview pipeline with a **new UUID**, correlated
   before its synchronous notifications, and perform a real ordinary Library LOAD.
4. Publish a new Preview only from that accepted LOAD. The Initialize observation
   itself is never repackaged as a Preview and no default Template is selected.

Public and initialization-owned Candidate requests share the same admission and
dispatch implementation. The internal handoff associates the new child UUID before
notification so cancellation cannot accidentally attach to a foreign Preview.
Synchronous Initialize delivery defers this one bounded handoff until the admission
guard releases; it introduces no timer, hidden retry or queue. While initializing
or handing off, unrelated Preview requests cannot supersede the owned operation.
After fresh Preview, only explicit Template ID → existing 5B Binding CAS → new
Application-owned Review → explicit First Adoption may activate Shared.

`cancel_library_initialization(initialization_id)` cancels only that initialization
or its correlated child LOAD/admission. It never cancels a later Binding operation,
rewrites a terminal result, rolls back publication or deletes a Library. Pending
Close remains vetoed until terminal delivery. Accepted Close/cancel suppresses
handoff, even when the Store actually committed.

| Result / failure | State and recovery boundary |
| --- | --- |
| NOT_COMMITTED (`already_exists`, permission, timeout, etc.) | Retain failure and draft; no successor or blind retry. Auxiliary parents/sidecars may exist. |
| UNKNOWN | Retain real result, draft and reconciliation; no Preview/acknowledgement/retry/delete. First version requires explicit later recovery/restart, not automatic resolution. |
| COMMITTED, ownership/draft changed or cancelled | Library remains; report created-but-handoff-incomplete. Never discard newer draft or mutate newer Controller. |
| COMMITTED, fresh LOAD failed/obsolete | Preserve original COMMITTED independently, report incomplete handoff; no connection/activation. |
| Fresh Preview ready | Require explicit Template ID and existing 5B connection/Adoption. |
| Later Binding CAS fails / Adoption Later or Cancel | Library remains; no automatic rollback. A saved Binding can still activate Shared on restart. |
| Interruption/restart | Read actual persisted files through normal Startup. Missing Binding stays Legacy; saved valid Shared Binding may activate Shared. No prior UNKNOWN is promoted to COMMITTED. |

No cross-file/Controller transaction or power-loss recovery is promised. Store
Windows/local NTFS/path admission and persistent LockFileEx sidecar guarantees
remain unchanged. Production creation/connection UI belongs to 5D; Shared A→B
switching belongs to 5E. This is neither Legacy import nor full bidirectional mode
switching, and the dev-only smoke launcher remains separate.

## Production new-Library creation GUI — Slice 5D-2

The same Window-owned `SharedLibraryDialog` adds **建立新 Library…** and
**確認建立…**. Existing/New is only the user's path-picker intent, included in
the modal checkpoint; operation state remains entirely in the Application Host.
The Save picker uses `DontConfirmOverwrite`: it grants no overwrite permission.
Every path first goes through the existing `request_candidate_preview()` LOAD.
New intent accepts only a current accepted Missing observation for initialization;
an existing valid file requires explicitly choosing Existing, while corrupt files
are never repaired or overwritten. Existing + Missing never silently creates.

The separate default-No confirmation explains the exact fixed `NamingLibrary()`
seed, no local import, no implicit Template selection, no Binding Save and no
current working-configuration change. Return from the modal rechecks the original
Window/Host/Session/Controller state, input revision/generation, exact Preview,
path intent and initialization projection. The handler calls only
`request_library_initialization(missing_preview_id, confirm_initialize=True)`.
The Host retains final admission and official no-replace Store semantics.

The UI displays Initialize pending, COMMITTED/NOT_COMMITTED/UNKNOWN, handoff and
child LOAD progress separately from Binding persistence and Controller Adoption.
Only the current Host-correlated, eligible child Candidate (same UUID/path,
accepted Library observation, no pending/reconciliation) supplies the New catalog.
It shows actual LOAD content, including intervening external changes; the combo
starts at `-1`. No GUI-generated LOAD or synthetic observation is used. Thereafter
the unchanged 5D-1 Binding confirmation, Review and First Adoption flow applies.

Cancel/ordinary pending Dialog close uses the actual current owner: Connection
first, then the exact Initialize request/correlated child, otherwise ordinary
Candidate cancellation. Admission/handoff close cancels and vetoes immediate
closure. A retained historical Initialize cannot cancel a later independent
Candidate or Binding SAVE. Window Close continues using the all-owner coordinator
and Session cancellation; real COMMITTED/UNKNOWN outcomes remain accepted.
Forced Dialog destruction leaves the long-lived Host/Runner ownership intact.

Main Window may reopen initialization status even with a retained Library draft
or reconciliation. This grants viewing only: it does not permit a new Initialize,
discard/rebase, acknowledgement, retry or rollback. Failures/incomplete handoff
show restart guidance; cancellation never deletes the created Library. Historical
initialization alone does not lock Legacy working fields after the Dialog closes;
the actual Controller/readiness and existing Connection guards remain authoritative.

Historical Windows manual acceptance: **5D-2 A–L 12/12 PASS**; the earlier
5D-1 A–K acceptance separately recorded **11/11 PASS**. The 5D-2 disk checks
passed Initial (Library/Binding missing), Created (Library exists, Binding missing,
H-created recorded), and Connected (Binding mode `shared`, selected ID
`builtin.downloader`). Final Library SHA-256 matched H-created; Legacy settings
bytes were unchanged. Manual GUI observations, disk persistence evidence and
automated offscreen/native tests are separate: hashes do not prove live Controller
Adoption, and these historical results are not a new test run.

Reverification procedure: use a **new external workspace** (not the 5D-1 fixture)
with isolated APPDATA/LOCALAPPDATA/TEMP set before Python/Qt starts. Begin with both
Library and Binding missing; decline then accept creation. Verify the new Library
exists while Binding does not, record its **H-created** SHA-256, and verify no
Template preselection. Explicitly select `builtin.downloader`, confirm Binding
Save, inspect Review, test Later/reopen, then independently confirm Adoption and
restart Shared startup. Compare final Library hash with H-created and Legacy
settings bytes with their initial baseline. Do not select media or run Rename/Undo.
The intermittent Qt6Core `0xc0000005` crash remains **Unresolved**, not fixed by
this GUI slice; no Release claim follows from passing tests or manual acceptance.

## Production existing-Library connection GUI — Slice 5D-1

Main Window's **共享命名設定…** opens one nonblocking WindowModal
`SharedLibraryDialog`, using the existing long-lived Application Host. The Dialog
owns no Session, Runner, Store or operation history. Host projections and official
admission remain authoritative; selected UI IDs and displayed diagnostics are not
persistence or activation grants. New Library creation is described in 5D-2 above;
no Legacy import, Shared A→B or bidirectional mode switching is provided.

Missing/Legacy startup with idle media may begin a first connection. Shared-ready
continues using the existing Selector/Manager. An existing first-connection intent
may reopen its status/review UI without starting another Store operation. Unread,
unavailable or invalid startup Binding does not silently become Legacy.

1. **選擇既有 Library…** uses a file picker and `request_candidate_preview()`.
   Show confirmed path, Template IDs/names/format and ordered raw Alias/Cleanup
   content. The ComboBox starts with no selection; built-in/default IDs are never
   automatically selected. Missing/corrupt input cannot be saved or initialized
   through this Existing flow; creation requires the separate New path intent.
2. **保存連接…** independently warns that persisted Binding can enable Shared at
   next startup even without current-session Adoption. After explicit confirmation,
   recheck the original Preview/selection/owner/input checkpoint, then call
   `request_library_connection()`. SAVE and subsequent Application Library LOAD
   have separate progress states. Neither changes working values automatically.
3. **採用工作配置…** uses the current Connection Review UUID and a second explicit
   confirmation covering replacement of Template/Alias/Cleanup, local Extraction
   preservation and unchanged Legacy files. It calls `adopt_library_connection()`,
   never the older Shared-only `adopt_selection_sources()` or Controller setters.
   Token changes require checking the newly reviewed content. UNKNOWN/readback
   without original accepted COMMITTED cannot enable Adoption.

**稍後採用** (or ordinary idle close) closes only the UI and retains the Host Review.
Reopening reconstructs current status; it does not resubmit a write. **取消連接流程…**
is a separate warned action calling Host cancellation: saved Binding is not rolled
back, the intent may no longer be recoverable in-session, and restart may be needed.
Pending Dialog close requests cancellation and stays open for real terminal delivery;
COMMITTED/UNKNOWN is never rewritten as NOT_COMMITTED. A later close may dismiss
the UI after terminal delivery. Forced QObject destruction cannot erase the Host's
pending ownership, accepted outcomes or reconciliation.

Confirmation/file-picker guards precede nested event processing. Duplicate handlers
are rejected; modal return rechecks Window/Host/Controller/Session identities, exact
state/projection, IDs, selected item and revision/generation. Window Close vetoes
active confirmation and invalidates its attempt. Idle Window Close may dismiss the
Dialog and then use the existing all-owner Close Coordinator; accepted exit is
idempotent. Pending Store/media and unresolved-result exit policies still apply.
Bound QObject slots and finished/disconnect/deleteLater cleanup avoid retaining
dead UI callbacks. The Host remains a Window owner, never a child of this Dialog.

While the Dialog is open, incompatible media/configuration actions are disabled
and their Window handlers reject calls. After Later or a failed/abandoned first
connection, working configuration remains read-only until Adoption/restart; the
GUI never restores Legacy readiness to conceal persisted Binding. Undo records
are retained. Outside the Dialog, independent Undo eligibility remains controlled
by Controller; newer inputs can invalidate a retained Review without reauthorizing
it. Existing Shared-only Selector/Manager/Adoption guards are not relaxed.

**重新核對來源** invokes only `reload_connection_sources()` for a supported current
intent. It is not retry Save, draft discard/rebase, path switching or reconciliation
acknowledgement. NOT_COMMITTED/stale/UNKNOWN, committed-but-review-failed and obsolete
flows show separate outcomes and restart guidance. Fixing a missing selected ID
requires fixing the source and a legitimate new review, not default fallback.

### Isolated Windows acceptance checklist

Use the production `app.main()` in a process with a fresh **external** temporary
APPDATA and an existing fixture Library. Do not use the dev Shared smoke setup:
it pre-creates Shared Binding and therefore bypasses the first-connection flow.
Never select real media folders or invoke Rename/Undo for this acceptance.

- Missing Binding starts Legacy; entry opens one Dialog.
- Preview has no preselected ID; choose an explicit Template and inspect Rules.
- Decline Binding confirmation: no Save or working-value change.
- Confirm Binding: visible SAVE/LOAD progress, saved vs reviewed vs active distinction.
- Later/reopen retains Review; a separate confirmation adopts the full configuration.
- Close/cancel and UNKNOWN preserve real outcomes; no automatic rollback/retry.
- Adoption enables the existing Shared Selector/Manager.
- Restart after saved Binding follows the real file, including after Later.
- Compare fixture Library and Legacy settings bytes; they must remain unchanged.

Offscreen/native Store tests are separate from interactive Windows acceptance.
Pending timing and Undo preservation are covered with controlled Runner/model
fixtures; they do not imply real media mutation or manual Undo verification.
