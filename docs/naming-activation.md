# Controller naming activation — Phase 3 / Slice 3B-1

This is a pure GUI application-state contract, not Startup or Selector wiring.
Main Window, Template Manager, settings v3, Core and Store behavior are unchanged.

## Configuration boundary

`NamingConfigurationSnapshot(binding, library, extraction_rules)` is frozen and
uses `LoadedNamingBinding`, `LoadedNamingLibrary`, and app-local
`ExtractionRuleConfig`. Shared Binding mode, Library observation path and explicit
selected ID must agree. Missing IDs never use the Library default. Template,
Alias and Cleanup all come from that one observed Library; Extraction stays local.
Validation reuses formal Binding/Library models and Core validators. It performs
no Store IO and does not verify that an external file has remained unchanged.
The future application owner must validate operation identity/generations before
constructing or applying this snapshot. Session candidate resolution is not a
committed activation source; do not use `NamingSession.resolve_template()` here.

`ApplicationController.apply_naming_configuration(snapshot)` rejects every media
busy state with `NamingActivationError("media_busy")`. All validation precedes
state changes. It applies the four naming inputs together, not via successive
setters. Its bool result reports whether naming values changed. Actual value
changes increment input revision once; changed source observations/selection can
invalidate naming generation without changing input revision. Identical values
and identical source at SHARED_READY do not invalidate an existing preview.
Invalid or busy application leaves the Controller unchanged.

Value/source/readiness changes clear active plan, plan revision and preflight.
They preserve same-session Undo, transaction records and in-flight requests.
Runtime template editing remains a session working-text override; this Slice
does not persist it or provide Template selection / mode switching.

## Readiness and generations

`NamingReadiness`: PENDING, LEGACY_READY, SHARED_READY, BLOCKED. Ordinary Controller
construction defaults to LEGACY_READY for existing GUI compatibility. Future
Startup may pass `naming_readiness=NamingReadiness.PENDING` before any Scan.
SHARED_READY requires a successfully applied shared snapshot. Switching back to
Legacy inputs after Shared activation is not implemented by this availability API.

`set_naming_readiness(state, error=None)` records a separate source-error string
(only BLOCKED), not a template syntax error. A changed state/error increments
naming generation, clears plan/preflight, but does not change input revision or
Undo eligibility. Reasserting the same state/error is a no-op. This method may
close the gate while media is running; it never interrupts Core mutation.

Scan, preflight, execution and plan/result acceptance enforce readiness in the
Controller, not only in button policy. Scan/preflight ownership captures naming
generation inside the Controller; worker request and Core plan schemas do not
change. Closing and reopening the gate cannot revive an old result with the same
input revision. Owned obsolete read-only completions still release their busy
slot, without authorizing preview or confirmation. Confirmation cancellation
remains available even if readiness has since changed.

`accept_plan(..., naming_generation=...)` requires the producer's captured
generation, not the current generation assigned after completion. Untagged
external plans are accepted only at generation zero for existing Legacy callers.
Internal Scan completion supplies its captured generation. Accepted plans retain
that generation for execution eligibility.

Rename/Undo terminal acceptance retains its existing task/revision/transaction
ownership checks, independent of current naming readiness. A gate change cannot
erase a real mutation outcome. Undo itself remains available when otherwise
eligible; the follow-up rescan is blocked until naming becomes ready.

## Verification and deferred integration

Controller-focused tests use immutable observations and controlled result
delivery; corrupt fixtures also verify defensive revalidation at application.
They cover one-revision apply, source-only changes, gates, stale results, busy
rejection, worker snapshot isolation, preflight clearing, Undo preservation and
mutation terminal delivery. No Store, APPDATA or audio operations are needed.

Binding/Library asynchronous startup and long-lived application ownership belong
to 3B-2. Selector, Binding selection Save, Manager wiring and working-text prompts
belong to 3B-3. This Slice adds none of those integrations, automatic initialization,
legacy import, Shared rule editing, or new persistence behavior.

Related contracts: [naming-session.md](naming-session.md),
[naming-binding.md](naming-binding.md), [template-manager.md](template-manager.md).
