# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import Command, http
from odoo.http import request

from .telephony_lines import _no_extra_keys, _refuse, parse_destination
from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    IVR_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_business_hours import (
    CLOSED_TYPES,
    check_windows,
    valid_timezone,
)
from odoo.addons.liwan_telephony.models.telephony_ivr import lock_ivr_reference
from odoo.addons.liwan_telephony.serializers.telephony_business_hours import (
    dump_business_hours,
)

KEYS = frozenset({'timezone', 'weekly', 'exceptions', 'closedDestination'})
WINDOW_KEYS = frozenset({'startMinute', 'endMinute'})


def _windows(value, *, weekly=False):
    field = 'weekly' if weekly else 'exceptions'
    if not isinstance(value, list) or len(value) > (336 if weekly else 48):
        _refuse(field, request.env._('Windows must be a bounded list.'))
    expected = WINDOW_KEYS | ({'day'} if weekly else set())
    parsed = []
    for item in value:
        if not isinstance(item, dict) or set(item) != expected:
            _refuse(field, request.env._('Every window carries local startMinute and endMinute, and a weekday for weekly windows.'))
        if weekly and (type(item['day']) is not int or not 0 <= item['day'] <= 6):
            _refuse(field, request.env._('day must be Monday 0 to Sunday 6.'))
        start, end = item['startMinute'], item['endMinute']
        if type(start) is not int or type(end) is not int:
            _refuse(field, request.env._('Local minutes must be integers.'))
        parsed.append({'start_minute': start, 'end_minute': end, **({'day': item['day']} if weekly else {})})
    for day in range(7) if weekly else [None]:
        check_windows([(item['start_minute'], item['end_minute']) for item in parsed if not weekly or item['day'] == day], field, request.env)
    return parsed


def parse_business_hours(payload):
    _no_extra_keys(payload, KEYS)
    if set(payload) != KEYS:
        _refuse(next(key for key in sorted(KEYS) if key not in payload), request.env._('A complete schedule is required.'))
    timezone = payload['timezone']
    if not valid_timezone(timezone):
        _refuse('timezone', request.env._('timezone must be an IANA timezone.'))
    weekly = _windows(payload['weekly'], weekly=True)
    exceptions = payload['exceptions']
    if not isinstance(exceptions, list) or len(exceptions) > 366:
        _refuse('exceptions', request.env._('exceptions must be a bounded list.'))
    dates = set()
    parsed_exceptions = []
    for item in exceptions:
        if not isinstance(item, dict) or set(item) != {'date', 'windows'}:
            _refuse('exceptions', request.env._('Each exception carries date and windows.'))
        value = item['date']
        if not isinstance(value, str):
            _refuse('exceptions', request.env._('date must be an ISO calendar date.'))
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError:
            _refuse('exceptions', request.env._('date must be an ISO calendar date.'))
        if parsed_date.isoformat() != value:
            _refuse('exceptions', request.env._('date must be an ISO calendar date.'))
        if value in dates:
            _refuse('exceptions', request.env._('Exception dates must be unique.'))
        dates.add(value)
        parsed_exceptions.append({'date': value, 'window_ids': [Command.create(window) for window in _windows(item['windows'])]})
    kind, target = (False, None) if payload['closedDestination'] is None else parse_destination(payload['closedDestination'], CLOSED_TYPES, 'closedDestination')
    if kind in ('extension', 'queue'):
        record = (request.env['liwan.telephony.extension'].browse(target) if kind == 'extension'
                  else request.env['liwan.telephony.queue'].browse(target))
        lock_ivr_reference(record)
        record.invalidate_recordset(['active'])
    if kind == 'extension' and not request.env['liwan.telephony.extension'].browse(target).active:
        _refuse('closedDestination', request.env._('The closed destination must be active.'))
    if kind == 'queue' and not request.env['liwan.telephony.queue'].browse(target).active:
        _refuse('closedDestination', request.env._('The closed destination must be active.'))
    return {
        'timezone': timezone,
        'weekly_ids': [Command.clear(), *[Command.create(window) for window in weekly]],
        'exception_ids': [Command.clear(), *[Command.create(item) for item in parsed_exceptions]],
        'closed_type': kind,
        'closed_extension_id': target if kind == 'extension' else False,
        'closed_queue_id': target if kind == 'queue' else False,
        'closed_announcement': target if kind == 'announcement' else False,
    }


class TelephonyBusinessHoursController(http.Controller):
    @http.route('/api/v1/telephony/business-hours', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.manage')
    def get_business_hours(self, **_):
        return dump_business_hours(request.env['liwan.telephony.business.hours'].search([('company_id', '=', request.env.company.id)], limit=1))

    @http.route('/api/v1/telephony/business-hours', type='json2', auth='user', methods=['PUT'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, IVR_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def put_business_hours(self, **payload):
        request.env['liwan.telephony.routing.fence']._liwan_acquire(request.env.company)
        values = parse_business_hours(payload)
        model = request.env['liwan.telephony.business.hours']
        hours = model.search([('company_id', '=', request.env.company.id)], limit=1)
        if hours:
            hours.write(values)
        else:
            hours = model.create(values)
        hours.flush_recordset()
        hours._liwan_queue_agent_push()
        return dump_business_hours(hours)

    @http.route('/api/v1/telephony/business-hours/disable', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def disable_business_hours(self, **payload):
        """Turn the hours off for every number and clear the closed destination; it needs no IVR feature."""
        _no_extra_keys(payload, frozenset())
        hours = request.env['liwan.telephony.business.hours'].search([('company_id', '=', request.env.company.id)], limit=1)
        if hours:
            hours._liwan_turn_off()
        return dump_business_hours(hours)
