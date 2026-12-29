# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LiwanQueueTicketLink(models.Model):
    """The record of another application a ticket was issued for, as an opaque reference."""

    _name = 'liwan.queue.ticket.link'
    _description = 'LiwanOS queue ticket link'
    _inherit = 'liwan.queue.service.written'
    _liwan_scope = 'company'
    _order = 'id'

    ticket_id = fields.Many2one('liwan.queue.ticket', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='ticket_id.company_id')
    kind = fields.Char(required=True)
    ref = fields.Char(required=True)
    # Stored for the partial index below, and precomputed so that the inserted row already meets it.
    ticket_state = fields.Selection(related='ticket_id.state', store=True, precompute=True)

    _open_link_unique = models.UniqueIndex(
        "(kind, ref) WHERE ticket_state = 'open'", 'a linked record has one open ticket',
    )
