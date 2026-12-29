# Part of Odoo. See LICENSE file for full copyright and licensing details.
import secrets

from odoo import fields, models


class LiwanQueueTicket(models.Model):
    """One visit of one branch day under one number. It names no person: no customer and no phone.

    ``request_key`` is ``<issuer>:<key of the client's attempt>``; it makes issuing idempotent for the ticket's day and
    is never serialized or exported.
    """

    _name = 'liwan.queue.ticket'
    _description = 'LiwanOS queue ticket'
    _inherit = 'liwan.queue.service.written'
    _liwan_scope = 'company'
    _rec_name = 'number'
    _order = 'id'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, ondelete='cascade')
    number = fields.Char(required=True)
    day = fields.Date(required=True, help='The date in the time zone of the branch.')
    priority_class = fields.Selection(
        [('booked', 'Booked'), ('walk_in', 'Walk-in'), ('special', 'Special')], required=True,
    )
    priority_id = fields.Many2one('liwan.queue.priority', ondelete='restrict', check_company=True)
    display_label = fields.Char()
    source = fields.Selection(
        [('reception', 'Reception'), ('kiosk', 'Kiosk'), ('mobile', 'Phone'), ('consumer', 'Consumer')], required=True,
    )
    access_token = fields.Char(required=True, default=lambda self: secrets.token_urlsafe(24))
    request_key = fields.Char()
    state = fields.Selection([('open', 'Open'), ('closed', 'Closed')], required=True, default='open')
    step_ids = fields.One2many('liwan.queue.ticket.step', 'ticket_id')
    link_ids = fields.One2many('liwan.queue.ticket.link', 'ticket_id')

    _number_unique = models.Constraint('UNIQUE(company_id, day, number)', 'a number is issued once a day in a branch')
    _request_key_unique = models.UniqueIndex(
        '(company_id, day, request_key) WHERE request_key IS NOT NULL', 'a request issues one ticket',
    )
    # The day end looks for the open tickets of earlier days each run; few stay open.
    _open_day_idx = models.Index("(company_id, day) WHERE state = 'open'")
    _special_has_priority = models.Constraint(
        "CHECK((priority_class = 'special') = (priority_id IS NOT NULL))",
        'a special ticket has a priority category, and no other ticket does',
    )

    def _liwan_was_served(self):
        self.ensure_one()
        return any(step.outcome == 'served' for step in self.step_ids)
