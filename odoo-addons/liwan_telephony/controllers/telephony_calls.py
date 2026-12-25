# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The call log and the lookup by number (design 4.3, 8).

Every route needs the feature, the capability and the current company, and a user with only ``telephony.use`` sees
their own calls because the record rule says so, not because this controller filters.
"""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_bool_arg,
    parse_page,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_customers.models.access_service import CUSTOMERS_READ
from odoo.addons.liwan_telephony.controllers.telephony_dates import date_range
from odoo.addons.liwan_telephony.controllers.telephony_recordings import (
    can_listen,
    get_company_call,
)
from odoo.addons.liwan_telephony.models.feature_registry import EVENTS_FEATURE
from odoo.addons.liwan_telephony.models.telephony_call import (
    DIRECTIONS,
    RECORDING_STATES,
    STATES,
    TERMINAL_STATES,
)
from odoo.addons.liwan_telephony.serializers.telephony_call import dump_call, dump_calls

# The lookup card shows this many of the number's latest calls.
LOOKUP_CALLS = 5


def _arg(name):
    """A query argument as a non-blank string, or None when it is absent or blank."""
    raw = request.httprequest.args.get(name)
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def _selection_arg(name, selection):
    """A query argument that must name one of ``selection``, or None: anything else is 422 ``invalid``."""
    value = _arg(name)
    if value is not None and value not in dict(selection):
        raise ApiError(422, 'invalid', f'{name} must be one of {", ".join(dict(selection))}', field=name)
    return value


def _id_arg(name):
    """A query argument that must be a record id, or None when it is absent or blank."""
    value = _arg(name)
    return parse_positive_int(value, name) if value else None


def list_filters():
    """``direction``, ``state``, ``user_id``, ``lineId``, ``queueId`` and ``abandoned`` from the query string (a json2
    route receives only the body and the path in its arguments), as a domain; an unknown value is refused, never
    silently ignored."""
    filters = {
        'direction': _selection_arg('direction', DIRECTIONS),
        'state': _selection_arg('state', STATES),
        'user_id': _id_arg('user_id'),
        'line_id': _id_arg('lineId'),
        'queue_id': _id_arg('queueId'),
    }
    domain = [(name, '=', value) for name, value in filters.items() if value]
    abandoned = parse_bool_arg(request.httprequest.args, 'abandoned', default=None)
    if abandoned is not None:
        domain.append(('abandoned', '=', abandoned))
    recording = _selection_arg('recordingState', RECORDING_STATES)
    if recording is not None:
        if not can_listen():
            raise ApiError(403, 'forbidden', request.env._('Recording access is required.'))
        # Availability is a post-call fact. A premature ready event remains unavailable.
        finished = [('state', 'in', TERMINAL_STATES), ('ended_at', '!=', False), ('anonymised_at', '=', False)]
        if recording == 'none':
            domain += [
                '|', '|', '|', ('recording_state', '=', 'none'), ('state', 'not in', TERMINAL_STATES),
                ('ended_at', '=', False), ('anonymised_at', '!=', False),
            ]
        else:
            domain += [('recording_state', '=', recording), *finished]
    domain += date_range()[0]
    return domain


class TelephonyCallsController(http.Controller):

    @http.route('/api/v1/telephony/calls', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def list_calls(self, **_):
        """The call log of the caller's visibility, newest first."""
        args = request.httprequest.args
        domain = [('company_id', '=', request.env.company.id), *list_filters()]
        limit, offset = parse_page(args)
        Call = request.env['liwan.telephony.call']
        calls = Call.search(domain, limit=limit, offset=offset)
        return {'items': dump_calls(calls, recording_access=can_listen()), 'total': Call.search_count(domain)}

    @http.route('/api/v1/telephony/calls/<int:call_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def get_call(self, call_id, **_):
        """One call, with whether this user may listen to its recording.

        A call the own-calls rule hides from the caller answers exactly like a missing one.
        """
        call = get_company_call(call_id)
        recording_access = can_listen()
        return {
            **dump_call(call, recording_access=recording_access, observed_wait_ids=call._liwan_observed_wait_ids()),
            'canListen': recording_access,
        }

    @http.route('/api/v1/telephony/lookup', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use', CUSTOMERS_READ)
    def lookup(self, **_):
        """The caller card: the one customer the number belongs to and the latest calls with it, newest first.

        The card is the customers application's surface as much as telephony's, so it needs ``telephony.use`` and
        ``customers.read`` in the current company, and another application's picker grant (``_liwan_can_pick``) never
        opens it: a caller without either capability there is refused 403 ``forbidden`` and reads no customer, no call
        and no number. The capability gate above admits a grant held in a descendant branch, which is what lets an
        application work across the companies it is granted in; the card serves the one company the session works in,
        so both keys are checked again against ``env.company``. The number is read in the current company's country
        (the tenant's phone country when it names none), the way calls store it; a number that cannot be normalized is
        refused. ``partner`` is null when no customer has the number and when several share it. It is named the way the
        customers application names a linked customer (``_liwan_link_ref``), so one partner reads the same on the card
        and on the call.
        """
        env = request.env
        access = env['liwan.access.service']
        for key in ('telephony.use', CUSTOMERS_READ):
            if not access._liwan_has_capability(env.user, key, company=env.company):
                raise ApiError(403, 'forbidden', f'{key} capability is required')
        number = _arg('number')
        if not number:
            raise ApiError(422, 'invalid', 'A number is required.', field='number')
        Call = env['liwan.telephony.call']
        normalized = Call._liwan_e164(number, env.company)
        if not normalized:
            raise ApiError(422, 'invalid', 'The number is not a valid phone number.', field='number')
        customers = env['liwan.customers.service']
        partner = customers._liwan_single_match(normalized, env.company)
        calls = Call.search([('company_id', '=', env.company.id), ('remote_number', '=', normalized)], limit=LOOKUP_CALLS)
        return {
            'number': normalized,
            'partner': {
                **customers._liwan_link_ref(partner),
                'isCompany': partner.is_company,
                'company': {'id': partner.company_id.id, 'name': partner.company_id.display_name}
                if partner.company_id else None,
            } if partner else None,
            'calls': dump_calls(calls, recording_access=can_listen()),
        }
