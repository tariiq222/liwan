# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_customers.models.access_service import CUSTOMERS_READ
from odoo.addons.liwan_telephony.models.telephony_call import TERMINAL_STATES
from odoo.addons.liwan_telephony.models.telephony_recording_access import (
    recording_finished,
)


def _ref(record):
    return {'id': record.id, 'name': record.display_name} if record else None


def _customer(call):
    """The customer the call is linked to, for a caller who holds ``customers.read`` in the current company.

    The call log is telephony's; the customer behind a number is the customers application's, so the link and its
    gate are read from ``liwan.customers.service`` and a caller without the capability gets no customer, never a name.
    Another application's picker grant (``_liwan_can_pick``) is not enough: it opens picking inside that application's
    own action. The company is the current one (``env.company``), never a descendant branch the caller holds the
    capability in, because the call log is read in the company the session works in.
    """
    env = call.env
    access = env['liwan.access.service']
    if not access._liwan_has_capability(env.user, CUSTOMERS_READ, company=env.company):
        return None
    return env['liwan.customers.service']._liwan_link_ref(call.partner_id)


def _dt(value):
    """An ISO instant with `Z`, the shape the contracts and the agent both use.

    Odoo hands a `datetime` in UTC without a zone; the wire wants the `T` separator and the `Z` suffix so a client in
    any timezone reads the same instant.
    """
    if not value:
        return None
    text = str(value).replace(' ', 'T')
    if text.endswith('Z'):
        return text
    text = text.removesuffix('+00:00')
    return f'{text}Z'


def dump_call(call, *, recording_access, observed_wait_ids):
    """The one wire shape of a call (packages/contracts/src/telephony/call.ts).

    The remote number is sent as stored: E.164, or null when none could be normalized. The detail adds ``canListen``.
    ``partner`` is null for a caller who may not read customers. ``waitSeconds`` is null until a queue call is over
    and the phone system reported a wait measurement. A measured zero stays zero.
    """
    return {
        'id': call.id,
        'linkedid': call.linkedid,
        'direction': call.direction,
        'state': call.state,
        'remoteNumber': call.remote_number or None,
        'partner': _customer(call),
        'user': _ref(call.user_id),
        'extension': _ref(call.extension_id) if call.extension_id else None,
        'startedAt': _dt(call.started_at),
        'answeredAt': _dt(call.answered_at),
        'endedAt': _dt(call.ended_at),
        'durationSeconds': call.duration_seconds if call.started_at and call.ended_at else None,
        'recordingState': call.recording_state if recording_access and recording_finished(call) else 'none',
        'companyId': call.company_id.id,
        'line': _ref(call.line_id),
        'queue': _ref(call.queue_id),
        'waitSeconds': call.wait_seconds
        if call.queue_id and call.state in TERMINAL_STATES and call.id in observed_wait_ids else None,
        'abandoned': call.abandoned,
    }


def dump_calls(calls, *, recording_access):
    observed_wait_ids = calls._liwan_observed_wait_ids()
    return [dump_call(call, recording_access=recording_access, observed_wait_ids=observed_wait_ids) for call in calls]
