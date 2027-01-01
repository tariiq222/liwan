# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LiwanOSTelephonyLineRemoteRange(models.Model):
    """The extensions of another phone system that a line reaches, as one inclusive range of equally long numbers."""
    _name = 'liwan.telephony.line.remote.range'
    _description = 'Telephony line remote extension range'
    _liwan_scope = 'company'
    _order = 'line_id, first'

    line_id = fields.Many2one('liwan.telephony.line', required=True, ondelete='cascade', index=True)
    first = fields.Char(required=True)
    last = fields.Char(required=True)
    company_id = fields.Many2one('res.company', related='line_id.company_id', store=True, index=True)

    _digits = models.Constraint(
        "CHECK(first ~ '^[0-9]{2,6}$' AND last ~ '^[0-9]{2,6}$')", 'A remote extension has 2 to 6 digits.',
    )
    _same_length = models.Constraint(
        'CHECK(char_length(first) = char_length(last))', 'Both ends of a remote range have the same number of digits.',
    )
    _ordered = models.Constraint('CHECK(first <= last)', 'A remote range starts at its lowest extension.')
    _first_unique = models.Constraint('unique(line_id, first)', 'A line lists each remote range once.')
