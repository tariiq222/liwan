# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What LiwanOS adds to the OCA ticket.

The engine owns the ticket, its team, stage, category, tag, channel and SLA. The application adds the
three facts the engine has no place for: which internal user asked for the ticket (the self-service
requester, distinct from the customer contact), when an agent first answered it (the first-response
number the reports measure), and the tickets an agent declares related. Nothing here duplicates an
engine field.
"""
from odoo import api, fields, models

RELATED_RELATION = 'liwan_helpdesk_ticket_related_rel'


class HelpdeskTicket(models.Model):
    _inherit = 'helpdesk.ticket'

    # The employee who opened the ticket from their own workspace. A customer ticket leaves it empty and
    # uses the engine's partner_id. ondelete set null: removing an account keeps the ticket it asked for.
    liwan_requester_user_id = fields.Many2one(
        'res.users', string='Requested by', index='btree_not_null', ondelete='set null', copy=False,
    )
    # The last real activity of the ticket (opened, answered, assigned, moved). The engine's own bookkeeping
    # touches write_date too, so the inactivity policy measures this stamp instead of the row's last write.
    liwan_last_activity_at = fields.Datetime(default=fields.Datetime.now, copy=False, index=True)
    # The first public answer of an agent: set once, by the service, when a reply is posted.
    liwan_first_response_at = fields.Datetime(string='First response', readonly=True, copy=False)
    # The customer's page token: created when the ticket gets one, never shown to an agent, cleared with the ticket.
    liwan_portal_token = fields.Char(string='Customer page token', copy=False, index=True)
    liwan_related_ticket_ids = fields.Many2many(
        'helpdesk.ticket', RELATED_RELATION, 'ticket_id', 'related_id', string='Related tickets', copy=False,
    )

    def _notify_get_recipients(self, message, msg_vals=False, **kwargs):
        """No stock email notification for a ticket message.

        Tenant mail leaves only through ``liwan.mail.send`` (``liwan_notify`` deletes every stock row), so the follower
        email rows the engine would build for a reply, a stage template or a note are never created; the customer's
        reply is mailed by ``liwan.helpdesk.service`` and the bell rows are ``liwan_notify``'s.
        """
        recipients = super()._notify_get_recipients(message, msg_vals=msg_vals, **kwargs)
        return [item for item in recipients if item.get('notif') != 'email']

    def _track_template(self, tracking):
        """The engine's stage template mail is dropped: ``write`` mails the customer through the tenant mail contract."""
        templates = super()._track_template(tracking)
        templates.pop('stage_id', None)
        return templates

    @api.model_create_multi
    def create(self, vals_list):
        tickets = super().create(vals_list)
        service = self.env['liwan.helpdesk.service']
        for ticket in tickets:
            service._liwan_mail_stage(ticket)
        return tickets

    def write(self, vals):
        before = {ticket.id: ticket.stage_id for ticket in self}
        result = super().write(vals)
        service = self.env['liwan.helpdesk.service']
        for ticket in self.filtered(lambda item: item.stage_id != before[item.id]):
            service._liwan_mail_stage(ticket)
        return result
