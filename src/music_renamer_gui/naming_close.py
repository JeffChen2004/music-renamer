"""Non-interactive close checkpoints; no Window prompts or event processing."""

from dataclasses import dataclass
from threading import get_ident
from weakref import ReferenceType

from shiboken6 import isValid


@dataclass(frozen=True, slots=True)
class NamingClosePreflight:
    """A short-lived, owner-thread checkpoint, not permission to discard drafts.

    Keep owners alive independently. Pending cancellation does not prove that a
    write failed. A later UI must obtain consent and then collect fresh checks.
    """

    owner: ReferenceType
    checkpoint: tuple
    pending: bool = False
    admitting: bool = False
    form_dirty: bool = False
    draft_dirty: bool = False
    unresolved: bool = False
    media_busy: bool = False
    dialog: ReferenceType | None = None
    form_checkpoint: tuple | None = None


def commit_naming_close(*checks: NamingClosePreflight, allow_unresolved=False) -> bool:
    """Reserve all admissions before any potentially reentrant validation.

    Dirty state always vetoes here; discard/prompts belong to future Window UI.
    allow_unresolved is explicit exit-warning consent, not reconciliation.
    Pending owners receive cancellation, but no owner is permanently closed on
    veto. Do not treat an empty owner list as an application close permission.
    """
    if not checks or type(allow_unresolved) is not bool:
        return False
    owners = tuple(check.owner() for check in checks)
    if (any(owner is None or not isValid(owner) for owner in owners)
            or len({id(owner) for owner in owners}) != len(owners)):
        return False
    if any(get_ident() != owner._owner_thread for owner in owners):
        return False
    if any(owner._close_reservation is not None for owner in owners):
        return False
    reservation = object()
    try:
        # Supported Hosts use plain fields: no signals, ownership predicates,
        # event processing or overridable acquisition methods in this interval.
        for owner in owners:
            owner._close_reservation = reservation
        if any(not owner._close_checkpoint_current(check) for owner, check in zip(owners, checks)):
            return False
        # Predicates above may process events or change an earlier owner. This
        # final pass only reads local Host/Session/Controller/Dialog state.
        if any(not isValid(owner) or not owner._close_checkpoint_current_without_callbacks(check)
               for owner, check in zip(owners, checks)):
            return False
        veto = any(check.pending or check.admitting or check.form_dirty or check.draft_dirty
                   or check.media_busy or check.unresolved and not allow_unresolved for check in checks)
        if veto:
            for owner, check in zip(owners, checks):
                if check.pending:
                    owner.session.cancel()
                elif check.admitting:
                    owner.cancel_close_admission()
            return False
        # No callbacks or event-loop processing between this pass and sealing.
        for owner in owners:
            owner._seal_naming_close()
        return True
    finally:
        for owner in owners:
            if owner._close_reservation is reservation:
                owner._close_reservation = None
