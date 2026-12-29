# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .queue_transitions import OPEN_STATES


class LiwanQueueTicketStep(models.Model):
    """One pass of a ticket through one service.

    ``entered_at`` is never rewritten and serves the reports; ``queued_at`` is the ordering time. ``started_at`` is the
    queue's own measurement and stays empty when a consumer answered the step.
    """

    _name = 'liwan.queue.ticket.step'
    _description = 'LiwanOS queue ticket step'
    _inherit = 'liwan.queue.service.written'
    _liwan_scope = 'company'
    _order = 'id'

    ticket_id = fields.Many2one('liwan.queue.ticket', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='ticket_id.company_id')
    queue_id = fields.Many2one('liwan.queue.queue', required=True, ondelete='restrict')
    state = fields.Selection(
        [('waiting', 'Waiting'), ('called', 'Called'), ('serving', 'Serving'), ('left', 'Left')],
        required=True, default='waiting',
    )
    outcome = fields.Selection(
        [('served', 'Served'), ('no_show', 'No-show'), ('cancelled', 'Cancelled'), ('transferred', 'Transferred')],
    )
    entered_at = fields.Datetime(required=True)
    queued_at = fields.Datetime(required=True)
    sent_back = fields.Boolean(default=False)
    called_at = fields.Datetime()
    call_count = fields.Integer(required=True, default=0)
    called_by_id = fields.Many2one('res.users', ondelete='set null')
    # Related, so read as superuser: whoever reads the step reads the name, also of an agent since moved elsewhere.
    called_by_name = fields.Char(related='called_by_id.name', string='Called by (name)')
    point_id = fields.Many2one('liwan.queue.point', ondelete='restrict')
    destination_label = fields.Char()
    started_at = fields.Datetime()
    left_at = fields.Datetime()
    auto_closed = fields.Boolean(default=False)

    _queue_entered_at_idx = models.Index('(queue_id, entered_at)')
    # The board's cursor reads the open steps of every day on each poll; the day end leaves few of them.
    _open_queue_idx = models.Index('(queue_id) WHERE state IN %s' % (OPEN_STATES,))
    _occupied_point_unique = models.UniqueIndex(
        "(point_id) WHERE state IN ('called', 'serving')", 'a service point holds one called ticket',
    )
    _one_destination = models.Constraint(
        'CHECK(called_at IS NULL OR (point_id IS NULL) <> (destination_label IS NULL))',
        'a called ticket goes to a service point or to a named destination',
    )
