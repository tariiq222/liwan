# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Queue report aggregation in the effective reader's ordinary, company-pinned environment."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import api, models
from odoo.exceptions import AccessError
from odoo.tools import email_normalize

from .feature_registry import EVENTS_FEATURE, QUEUES_FEATURE, RECORDING_FEATURE
from .telephony_call import TERMINAL_STATES
from odoo.addons.liwan_api.controllers.common import ApiError

# Bounded application aggregation retains native ACL/record rules and rejects overflow instead of dropping rows.
MAX_REPORT_CALLS = 10000
REPORT_FIELDS = ['queue_id', 'user_id', 'started_at', 'answered_at', 'ended_at', 'wait_seconds',
                 'abandoned', 'recording_state', 'anonymised_at']


def _metrics(recording_access):
    return {'total': 0, 'answered': 0, 'abandoned': 0, 'other': 0,
            'waitSeconds': 0, 'waitCount': 0, 'talkSeconds': 0, 'talkCount': 0,
            'recordingsAvailable': 0 if recording_access else None}


def _add(metrics, call, observed_wait_ids):
    metrics['total'] += 1
    # answered_at records the human pickup; queue entry/IVR answering never counts as an agent answer.
    answered = bool(call.answered_at)
    metrics['answered' if answered else 'abandoned' if call.abandoned else 'other'] += 1
    if call.id in observed_wait_ids:
        metrics['waitSeconds'] += max(0, call.wait_seconds)
        metrics['waitCount'] += 1
    if answered and call.ended_at >= call.answered_at:
        metrics['talkSeconds'] += int((call.ended_at - call.answered_at).total_seconds())
        metrics['talkCount'] += 1
    if metrics['recordingsAvailable'] is not None and not call.anonymised_at and call.recording_state == 'available':
        metrics['recordingsAvailable'] += 1


def _finish(metrics, wrap_up_seconds):
    handle_seconds = metrics['talkSeconds'] + metrics['talkCount'] * wrap_up_seconds
    return {**metrics,
            'averageWaitSeconds': round(metrics['waitSeconds'] / metrics['waitCount'], 2) if metrics['waitCount'] else None,
            'averageTalkSeconds': round(metrics['talkSeconds'] / metrics['talkCount'], 2) if metrics['talkCount'] else None,
            'handleSeconds': handle_seconds,
            'averageHandleSeconds': round(handle_seconds / metrics['talkCount'], 2) if metrics['talkCount'] else None}


class LiwanOSTelephonyReportService(models.AbstractModel):
    _name = 'liwan.telephony.report.service'
    _description = 'Telephony permission scoped reports'
    _liwan_scope = 'global'

    @api.model
    def _liwan_check_access(self, retained=True):
        env = self.env
        access = env['liwan.access.service']
        if not all(access._liwan_has_capability(env.user, key, company=env.company)
                   for key in ('telephony.supervise', 'telephony.use')):
            raise ApiError(403, 'forbidden', env._('Queue supervision is required in the current company.'))
        entitlements = env['liwan.entitlement.service']
        for key in (EVENTS_FEATURE, QUEUES_FEATURE):
            entitlements.require_read(key, retained=retained)

    @api.model
    def _liwan_can_listen(self):
        """Whether the environment's user may listen to recordings: the listening capability and a readable recording feature."""
        env = self.env
        return (
            env['liwan.access.service']._liwan_has_capability(env.user, 'telephony.recordings.listen', company=env.company)
            and env['liwan.entitlement.service']._liwan_feature_read(RECORDING_FEATURE)
        )

    @api.model
    def _liwan_recipient_allowed(self, user, company, require_email=True):
        """Whether ``user`` may receive the reports of ``company`` or, without ``require_email``, own a schedule of them.

        Vendor support does neither: only its owner sees a schedule, so the tenant could not see or stop its mail.
        """
        # Never let with_user(root) turn a report reader into a superuser.
        if (not user or user._is_superuser() or not user.active or user.share or not company.active
                or company not in user.company_ids or (require_email and not email_normalize(user.email or ''))
                or self.env['liwan.access.service']._liwan_is_vendor_support(user)):
            return False
        effective = self.with_user(user).with_context(allowed_company_ids=[company.id]).with_company(company)
        try:
            effective._liwan_check_access(retained=False)
            # Automatic outbound delivery is a business operation, so a read-only/suspended tenant cannot send.
            for key in (EVENTS_FEATURE, QUEUES_FEATURE):
                effective.env['liwan.entitlement.service'].require(key)
        except (ApiError, AccessError):
            return False
        return True

    @api.model
    def _liwan_missed_offers(self, start_utc, end_utc, queue_id=None, user_id=None):
        """``{user id: missed queue offers}`` of the current company, as far as the reader may see them."""
        domain = [('company_id', '=', self.env.company.id), ('user_id', '!=', False),
                  ('occurred_at', '>=', start_utc), ('occurred_at', '<', end_utc)]
        if queue_id:
            domain.append(('queue_id', '=', queue_id))
        if user_id:
            domain.append(('user_id', '=', user_id))
        groups = self.env['liwan.telephony.queue.offer']._read_group(domain, ['user_id'], ['__count'])
        return {user.id: count for user, count in groups}

    @api.model
    def _liwan_report(self, start, end, zone_name, queue_id=None, user_id=None, max_calls=MAX_REPORT_CALLS):
        self._liwan_check_access()
        env = self.env
        zone = ZoneInfo(zone_name)
        start_utc, end_utc = (datetime.combine(day, time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
                              for day in (start, end + timedelta(days=1)))
        domain = [('company_id', '=', env.company.id), ('queue_id', '!=', False),
                  ('state', 'in', TERMINAL_STATES), ('ended_at', '!=', False),
                  ('started_at', '>=', start_utc), ('started_at', '<', end_utc)]
        if queue_id:
            domain.append(('queue_id', '=', queue_id))
        if user_id:
            # An anonymised row must not reveal its former assignee through a filter.
            domain += [('user_id', '=', user_id), ('anonymised_at', '=', False)]
        calls = env['liwan.telephony.call'].search_fetch(domain, REPORT_FIELDS, limit=max_calls + 1)
        if len(calls) > max_calls:
            raise ApiError(422, 'report_too_large', env._('Choose a shorter period or a queue or agent filter.'), field='from')
        observed_wait_ids = calls._liwan_observed_wait_ids()
        recording_access = self._liwan_can_listen()
        summary = _metrics(recording_access)
        queues, agents, dates = {}, {}, {}

        def agent_row(agent):
            return agents.setdefault(agent.id or 0, {
                'agent': {'id': agent.id, 'name': agent.display_name} if agent else None, **_metrics(recording_access),
            })

        for call in calls:
            queue_key = call.queue_id.id
            agent = call.user_id if not call.anonymised_at else env['res.users']
            day = call.started_at.replace(tzinfo=timezone.utc).astimezone(zone).date().isoformat()
            queue = queues.setdefault(queue_key, {'queue': {'id': queue_key, 'name': call.queue_id.display_name}, **_metrics(recording_access)})
            employee = agent_row(agent)
            date_row = dates.setdefault(day, {'date': day, **_metrics(recording_access)})
            for metrics in (summary, queue, employee, date_row):
                _add(metrics, call, observed_wait_ids)
        missed = self._liwan_missed_offers(start_utc, end_utc, queue_id, user_id)
        for user in env['res.users'].browse(missed):
            agent_row(user)
        settings = env['liwan.telephony.settings']._liwan_current()
        wrap_up = settings.queue_wrap_up_seconds if settings.report_handle_time_mode == 'talk_plus_wrap_up' else 0

        def agent_result(key):
            row = _finish(agents[key], wrap_up)
            return {**row, 'missed': missed.get(key, 0), 'offered': row['answered'] + missed.get(key, 0)}

        return {
            'from': start.isoformat(), 'to': end.isoformat(), 'timeZone': zone_name,
            'summary': _finish(summary, wrap_up),
            'byQueue': [_finish(queues[key], wrap_up) for key in sorted(queues)],
            'byAgent': [agent_result(key) for key in sorted(agents)],
            'byDate': [_finish(dates[key], wrap_up) for key in sorted(dates)],
        }
