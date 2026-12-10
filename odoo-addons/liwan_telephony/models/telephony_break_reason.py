# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Why an agent is on a break: one list for the whole database, shown to every company's agents."""
from odoo import fields, models

BREAK_REASON_NAME_MAX_LENGTH = 60
DEFAULT_BREAK_REASON_SEQUENCE = 10


class LiwanTelephonyBreakReason(models.Model):
    _name = 'liwan.telephony.break.reason'
    _description = 'Telephony break reason'
    _liwan_scope = 'tenant'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(required=True, default=DEFAULT_BREAK_REASON_SEQUENCE)

    _name_length = models.Constraint(
        f'CHECK(char_length(btrim(name)) BETWEEN 1 AND {BREAK_REASON_NAME_MAX_LENGTH})',
        f'A break reason name is 1 to {BREAK_REASON_NAME_MAX_LENGTH} characters.',
    )
