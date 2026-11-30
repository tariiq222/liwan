# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.fields import Domain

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

        ``public_only`` leaves the desk's internal messages out, by the share domain ``_liwan_internal`` also reads:
        a requester reads the replies meant for them, an agent reads the whole thread. The caller's environment
        decides what may be read (the customer's page elevates).
        """
        domain = Domain([
            ('model', '=', TICKET_MODEL), ('res_id', '=', ticket.id), ('message_type', '=', COMMENT_TYPE),
        ])
        if public_only:
            domain &= self._get_search_domain_share()
        return self.search(domain, order='date asc, id asc')

    def _liwan_internal(self):
        """The messages of ``self`` a requester never reads: the ones Odoo's share domain refuses.

        That domain is the one rule for the thread filter, the internal badge and the hidden files: employee-only
        flag, internal subtype or no subtype at all.
        """
        return self - self.filtered_domain(self._get_search_domain_share())

    @api.model
    def _liwan_internal_attachments(self, attachments):
        """The files of ``attachments`` that internal messages carry and no public message does.

        Odoo links a note's files to the ticket, not to the note, and a merge moves a file to another ticket while
        its message stays behind, so the test follows the file to every message that carries it, whatever ticket
        that message sits on. The messages are read elevated because a requester cannot read the thread of a merged
        source ticket; only file ids leave that read, and the answer is a subset of the caller's own ``attachments``
        in the caller's environment.
        """
        messages = self.sudo().search([('attachment_ids', 'in', attachments.ids)])
        internal = messages._liwan_internal()
        hidden_ids = set((internal.attachment_ids - (messages - internal).attachment_ids).ids)
        return attachments.filtered(lambda item: item.id in hidden_ids)
