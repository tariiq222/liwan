# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The structured refusals of this addon, in the shape ``api_handler`` answers: 409 ``conflict`` for a state that does
not allow the action (``details.reason`` names it) and 422 ``invalid`` for a bad value (``field`` names it)."""
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


def conflict(reason, message, **details):
    code = 'conflict'
    raise LiwanAccessRule(code, message, status=409, details={'reason': reason, **details})


def invalid(field, message, reason=None):
    code = 'invalid'
    raise LiwanAccessRule(code, message, field=field, status=422, details={'reason': reason} if reason else None)


def forbidden(message):
    code = 'forbidden'
    raise LiwanAccessRule(code, message, status=403)
