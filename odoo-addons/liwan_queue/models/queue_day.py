# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from psycopg2 import OperationalError

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError

from .access_service import SETTINGS_MANAGE
from .mail_message import LONG_WAIT_KIND
from .notification_types import QUEUE_MODEL

# These imports also define the model extended below, which must exist first: this file sorts before its definition.
from .queue_calling import OCCUPYING_STATES
from .queue_transitions import OPEN_STATES

_logger = logging.getLogger(__name__)


class LiwanQueueService(models.AbstractModel):
    """The scheduled work of every branch: the day end, the closing policy and the long-wait bell."""

    _inherit = 'liwan.queue.service'

    @api.model
    def _liwan_tick(self, now=None):
        """Do what is due at NOW (naive UTC, default the current time). A row another request holds waits a run.

        Each company has its own savepoint: one that fails is logged and rolled back, and the others still run.
        """
        now = now or fields.Datetime.now()
        for company in self.env['res.company'].with_context(active_test=False).search([]):
            service = self.with_company(company)
            try:
                with self.env.cr.savepoint():
                    service._liwan_close_day(now)
                    service._liwan_cancel_after_hours(now)
                    service._liwan_warn_long_waits(now)
            except (OperationalError, ConcurrencyError):
                # A serialization or lock failure is not the company's fault: the cron retries the run.
                raise
            except Exception:
                _logger.exception('queue tick failed for company %s (id %s)', company.name, company.id)

    @api.model
    def _liwan_close_day(self, now):
        """Close the open tickets of earlier branch days and release the service points opened on them."""
        company = self.env.company
        today = self.env['liwan.queue.settings']._liwan_today(company, now)
        tickets = self.env['liwan.queue.ticket'].search([
            ('company_id', '=', company.id), ('state', '=', 'open'), ('day', '<', today),
        ])
        for step in self._liwan_try_locked(tickets.step_ids.filtered(lambda step: step.state in OPEN_STATES)):
            if step.state == 'serving':
                with self._liwan_writing():
                    step.write({'auto_closed': True})
                self._liwan_leave(step, 'served')
            else:
                self._liwan_leave(step, 'cancelled')
        points = self.env['liwan.queue.point'].with_context(active_test=False).search([
            ('company_id', '=', company.id),
            ('operator_id', '!=', False),
            ('opened_at', '<', self._liwan_branch_moment(today, 0)),
        ])
        # A point already called to today stays open until its ticket leaves.
        occupied = self.env['liwan.queue.ticket.step'].search([
            ('point_id', 'in', points.ids), ('state', 'in', OCCUPYING_STATES),
        ]).point_id
        for point in self._liwan_try_locked(points - occupied):
            self._liwan_close_point(point)

    @api.model
    def _liwan_cancel_after_hours(self, now):
        """Under ``cancel_at_close``, cancel what was still waiting when a service's hours ended today.

        Staff may issue, transfer and postpone after closing: a step that entered the service or its line since stays.
        """
        company = self.env.company
        Settings = self.env['liwan.queue.settings']
        if Settings._liwan_value(company, 'closing_policy') != 'cancel_at_close':
            return
        Hours = self.env['liwan.queue.hours']
        Step = self.env['liwan.queue.ticket.step']
        waiting = Step.search([('ticket_id.company_id', '=', company.id), ('state', '=', 'waiting')])
        remaining = Step
        for queue in waiting.queue_id:
            closing = Hours._liwan_closing_minute(queue, now)
            if closing is not None:
                closed_at = self._liwan_branch_moment(Settings._liwan_today(company, now), closing)
                remaining |= waiting.filtered(
                    lambda step: step.queue_id == queue and max(step.entered_at, step.queued_at) < closed_at,
                )
        for step in self._liwan_try_locked(remaining):
            self._liwan_leave(step, 'cancelled')

    @api.model
    def _liwan_warn_long_waits(self, now):
        """Tell the queue managers of the branch, once per step, that a visitor has waited past the service's limit."""
        company = self.env.company
        queues = self.env['liwan.queue.queue'].search([
            ('company_id', '=', company.id), ('long_wait_minutes', '>', 0),
        ])
        late = self.env['liwan.queue.ticket.step'].search([
            ('queue_id', 'in', queues.ids), ('state', '=', 'waiting'),
        ]).filtered(lambda step: step.queued_at <= now - timedelta(minutes=step.queue_id.long_wait_minutes))
        if not late:
            return
        notify = self.env['liwan.notify.service']
        for user in self.env['liwan.access.service']._liwan_users_with_capability(company, SETTINGS_MANAGE):
            for step in late:
                queue = step.queue_id
                # The cron has no language of its own: the text is in the recipient's.
                text = self.with_context(lang=user.lang).env._(
                    'A visitor has been waiting too long for %(service)s.',
                    service=queue.name_ar if (user.lang or '').startswith('ar') else queue.name_en,
                )
                notify._liwan_deliver(
                    QUEUE_MODEL, queue.id, LONG_WAIT_KIND, user.partner_id, text,
                    key=f'{LONG_WAIT_KIND}:{step.id}:{user.partner_id.id}', values={'subject': text},
                )

    @api.model
    def _liwan_try_locked(self, records):
        """Those of RECORDS no other transaction holds, locked for the rest of this one and read again."""
        locked = records.try_lock_for_update()
        locked.invalidate_recordset()
        return locked

    @api.model
    def _liwan_branch_moment(self, day, minute):
        """MINUTE of the branch day DAY on the branch clock, as naive UTC."""
        zone = ZoneInfo(self.env['liwan.queue.settings']._liwan_timezone(self.env.company))
        local = datetime.combine(day, time(), zone) + timedelta(minutes=minute)
        return local.astimezone(UTC).replace(tzinfo=None)
