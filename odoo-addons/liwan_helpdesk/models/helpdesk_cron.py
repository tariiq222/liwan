# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Closing the ticket nobody answered: the cron and the bell that tell the owner it happened.

One run per company closes the tickets that have seen no activity for the company's own number of days
and sit in one of the stages it named, measured on the ticket's own activity stamp (``liwan_last_activity_at``)
rather than on the row's last write, which the engine's bookkeeping also moves. A ticket already closed is
never touched, and a run that has nothing to do writes nothing.
"""
import logging
from datetime import timedelta

import psycopg2

from odoo import api, fields, models
from odoo.exceptions import MissingError, UserError

AUTO_CLOSED_KIND = 'helpdesk.auto_closed'
AUTO_CLOSE_FEATURE = 'helpdesk.auto_close'
REQUEST_MODEL = 'helpdesk.ticket'
# What one ticket's closing can refuse for a reason of its own (a stage, a validation, an access, a missing record or the
# bell). Anything else is a programming error and stops the run.
EXPECTED_FAILURES = (UserError, MissingError, psycopg2.Error)

_logger = logging.getLogger(__name__)


class LiwanHelpdeskCron(models.AbstractModel):
    _name = 'liwan.helpdesk.cron'
    _description = 'LiwanOS Support Desk scheduled work'
    _liwan_scope = 'global'

    @api.model
    def _liwan_auto_close(self):
        """Close every inactive ticket of every company whose plan and settings ask for it; returns the count.

        A company whose plan does not carry ``helpdesk.auto_close`` keeps its tickets: the switch is read with the
        platform's own reader in that company, never from a cached payload of the cron's own company.
        """
        closed_total = 0
        for company in self.env['res.company'].search([('active', '=', True)]):
            settings = self.env['liwan.helpdesk.settings']._liwan_for(company)
            if not settings.auto_close_days:
                continue
            if not self.env['liwan.entitlement.service'].with_company(company)._liwan_feature_write(
                    AUTO_CLOSE_FEATURE):
                continue
            cutoff = fields.Datetime.now() - timedelta(days=settings.auto_close_days)
            domain = [
                ('company_id', '=', company.id),
                ('stage_id.closed', '=', False),
                ('liwan_last_activity_at', '<', cutoff),
            ]
            if settings.auto_close_stage_ids:
                domain.append(('stage_id', 'in', settings.auto_close_stage_ids.ids))
            tickets = self.env[REQUEST_MODEL].with_company(company).search(domain)
            closed_total += self._liwan_close_batch(tickets)
        return closed_total

    @api.model
    def _liwan_close_batch(self, tickets):
        """Close each ticket in its own savepoint: one that refuses is logged and left open, the rest still close.

        A ticket counts only once its savepoint is released: the release flushes the pending writes, and a refusal
        there rolls the closing back like any other.
        """
        closed_total = 0
        for ticket in tickets:
            try:
                with self.env.cr.savepoint():
                    self._liwan_close_ticket(ticket)
            except EXPECTED_FAILURES as error:
                _logger.warning('ticket %s not auto-closed: %s', ticket.id, error)
                continue
            closed_total += 1
        return closed_total

    @api.model
    def _liwan_close_ticket(self, ticket):
        """Close ``ticket`` in the closed stage of its own team or company, and tell its owner.

        The stage is read in the ticket's own company: the run elevates, and a teamless ticket never takes the stage of
        the session company. A company with no closed stage refuses here, and ``_liwan_close_batch`` logs and skips it.
        """
        closed_stage = self.env['liwan.helpdesk.service']._liwan_default_stage(
            ticket.team_id, ticket.company_id, closed=True)
        ticket.write({'stage_id': closed_stage.id})
        service = self.env['liwan.access.service']
        for user in (ticket.user_id | ticket.liwan_requester_user_id):
            # Vendor support may have opened the ticket; it receives none of the tenant's notices.
            if user.partner_id and not service._liwan_is_vendor_support(user):
                self.env['liwan.notify.service']._liwan_deliver(
                    ticket._name, ticket.id, AUTO_CLOSED_KIND, user.partner_id,
                    self.env._('The inactive ticket %(ticket)s was closed', ticket=ticket.display_name),
                    key='%s:%s:%s' % (AUTO_CLOSED_KIND, ticket.id, user.partner_id.id),
                    values={'subject': ticket.display_name},
                )
