# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Queue performance over completed calls visible to the supervising reader."""
from datetime import timezone
from zoneinfo import ZoneInfo

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.controllers.telephony_calls import _id_arg
from odoo.addons.liwan_telephony.controllers.telephony_dates import date_range
from odoo.addons.liwan_telephony.controllers.telephony_recordings import can_listen
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_call import TERMINAL_STATES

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


def _finish(metrics):
    return {**metrics,
            'averageWaitSeconds': round(metrics['waitSeconds'] / metrics['waitCount'], 2) if metrics['waitCount'] else None,
            'averageTalkSeconds': round(metrics['talkSeconds'] / metrics['talkCount'], 2) if metrics['talkCount'] else None}


class TelephonyReportsController(http.Controller):

    @http.route('/api/v1/telephony/queue-report', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.supervise', 'telephony.use')
    def queue_report(self, **_):
        """All metrics use the caller's normal call-read rules, scoped to the current company.

        The range is mandatory (at most 92 local calendar days). Wait denominator includes only observed waits,
        including measured zero waits; an unobserved wait contributes neither seconds nor a measurement. Talk denominator is the answered calls with a valid answer-to-end span.
        Anonymised calls retain anonymous counts but never identify an agent or count an accessible recording.
        """
        env = request.env
        access = env['liwan.access.service']
        for key in ('telephony.supervise', 'telephony.use'):
            if not access._liwan_has_capability(env.user, key, company=env.company):
                raise ApiError(403, 'forbidden', request.env._('Queue supervision is required in the current company.'))
        date_domain, start, end, zone_name = date_range(required=True)
        domain = [('company_id', '=', env.company.id), ('queue_id', '!=', False),
                  ('state', 'in', TERMINAL_STATES), ('ended_at', '!=', False), *date_domain]
        queue_id, user_id = _id_arg('queueId'), _id_arg('user_id')
        if queue_id:
            domain.append(('queue_id', '=', queue_id))
        if user_id:
            # An anonymised row must not reveal its former assignee through a filter.
            domain += [('user_id', '=', user_id), ('anonymised_at', '=', False)]
        calls = env['liwan.telephony.call'].search_fetch(domain, REPORT_FIELDS, limit=MAX_REPORT_CALLS + 1)
        if len(calls) > MAX_REPORT_CALLS:
            raise ApiError(422, 'report_too_large', request.env._('Choose a shorter period or a queue or agent filter.'), field='from')
        observed_wait_ids = calls._liwan_observed_wait_ids()
        recording_access = can_listen()
        summary = _metrics(recording_access)
        queues, agents, dates = {}, {}, {}
        zone = ZoneInfo(zone_name)
        for call in calls:
            queue_key = call.queue_id.id
            agent = call.user_id if not call.anonymised_at else env['res.users']
            agent_key = agent.id or 0
            day = call.started_at.replace(tzinfo=timezone.utc).astimezone(zone).date().isoformat()
            queue = queues.setdefault(queue_key, {'queue': {'id': queue_key, 'name': call.queue_id.display_name}, **_metrics(recording_access)})
            employee = agents.setdefault(agent_key, {'agent': {'id': agent.id, 'name': agent.display_name} if agent else None, **_metrics(recording_access)})
            date_row = dates.setdefault(day, {'date': day, **_metrics(recording_access)})
            for metrics in (summary, queue, employee, date_row):
                _add(metrics, call, observed_wait_ids)
        return {
            'from': start.isoformat(), 'to': end.isoformat(), 'timeZone': zone_name,
            'summary': _finish(summary),
            'byQueue': [_finish(queues[key]) for key in sorted(queues)],
            'byAgent': [_finish(agents[key]) for key in sorted(agents)],
            'byDate': [_finish(dates[key]) for key in sorted(dates)],
        }
