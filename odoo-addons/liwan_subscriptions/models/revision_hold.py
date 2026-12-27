# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The module-private hold on revision events, for a change made in several steps that must be told once, when it is done.

Inside ``held`` the revisions still rise, but their events are collected instead of emitted; leaving the outermost block
emits one event for each subscription, with its final revision and snapshot (so the revisions in between are skipped). A
block left by an error emits nothing: the change is rolled back with it. Like ``gate``, the state lives in this module and
is per thread, so nothing a caller sends can turn it on.
"""
import threading
from contextlib import contextmanager

from .integration_registry import EVENT_UPDATED

_state = threading.local()


@contextmanager
def held(env):
    """Hold the revision events of ``env``'s subscriptions for the length of the block."""
    if getattr(_state, 'ids', None) is not None:
        yield
        return
    _state.ids = set()
    try:
        yield
        ids = sorted(_state.ids)
    finally:
        _state.ids = None
    env['liwan.subscription'].browse(ids)._liwan_emit_revision(EVENT_UPDATED)


def collect(ids):
    """Keep ``ids`` for the end of the hold and answer True; False when nothing is held."""
    pending = getattr(_state, 'ids', None)
    if pending is None:
        return False
    pending.update(ids)
    return True
