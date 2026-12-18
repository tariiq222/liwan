# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The refusals every Inventory service raises: a ``LiwanAccessRule`` the API maps to its status and code."""
from odoo.exceptions import LockError

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


def invalid(message, field=None, code='invalid'):
    """422 ``code`` (``invalid`` unless the client acts on a more precise one), on ``field`` when one is to blame."""
    raise LiwanAccessRule(code, message, field=field, status=422)


def not_found(what):
    code = 'not_found'
    raise LiwanAccessRule(code, f'{what} not found', status=404)


def conflict(message):
    code = 'conflict'
    raise LiwanAccessRule(code, message, status=409)


def lock(records):
    """Hold the row locks of ``records`` for the rest of the request, then drop what was read before the lock.

    A record another request is changing answers 409 instead of waiting, and the caller re-reads it fresh.
    """
    try:
        records.lock_for_update()
    except LockError:
        conflict('the record is being changed by someone else; try again')
    records.invalidate_recordset()
