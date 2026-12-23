# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The module-private gate that lets the transition methods of this addon write what no caller may write.

The protected fields of a subscription and the log rows are opened only inside ``opened``, by code of this addon. The
gate lives in this module, not in the context, so nothing a caller sends can open it; it is per thread and per record
id, so it survives a flush and never reaches another request.
"""
import threading
from contextlib import contextmanager

_state = threading.local()
# Stands for "any record of the model": the create of a new row, whose id is not known yet.
ANY = object()


def _open():
    if not hasattr(_state, 'open'):
        _state.open = {}
    return _state.open


@contextmanager
def opened(model, ids=ANY):
    """Open ``model`` (a model name) for the ids given, or for any record, for the length of the block."""
    gates = _open()
    previous = gates.get(model)
    gates[model] = ids if ids is ANY else frozenset(ids)
    try:
        yield
    finally:
        if previous is None:
            gates.pop(model, None)
        else:
            gates[model] = previous


def is_open(records):
    """Whether every record of ``records`` is inside an ``opened`` block of its model."""
    gate = _open().get(records._name)
    return gate is ANY or (gate is not None and set(records.ids) <= gate)


def is_open_for_create(model):
    """Whether ``model`` (a model name) is opened for any record, as the create of a new row needs."""
    return _open().get(model) is ANY
