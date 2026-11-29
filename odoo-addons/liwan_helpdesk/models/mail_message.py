# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

TICKET_MODEL = 'helpdesk.ticket'
COMMENT_TYPE = 'comment'


class MailMessage(models.Model):
    _inherit = 'mail.message'

    # The Support Desk kinds, registered in models/notification_types.py.
    liwan_notification_kind = fields.Selection(selection_add=[
        ('helpdesk.assigned', 'Ticket assigned'),
        ('helpdesk.auto_closed', 'Ticket closed for inactivity'),
    ])

    @api.model
    def _liwan_ticket_thread(self, ticket, public_only=False):
        """The comments on ``ticket`` in posting order, one reader for the desk and for the customer's page.

        ``public_only`` leaves the desk's internal notes out: a requester reads the replies meant for them, an agent
        reads the whole thread. The caller's environment decides what may be read (the customer's page elevates).
        """
        domain = [
            ('model', '=', TICKET_MODEL), ('res_id', '=', ticket.id), ('message_type', '=', COMMENT_TYPE),
        ]
        if public_only:
            domain.append(('subtype_id.internal', '=', False))
        return self.search(domain, order='date asc, id asc')
