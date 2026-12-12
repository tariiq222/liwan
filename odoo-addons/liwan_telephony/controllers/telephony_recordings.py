# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The signed recording link (design 4.4).

Listening to a recording is its own capability, and every listen is written to the audit. The route does not stream the
audio: it asks the company's agent for a one-minute signed URL and returns it, so the file never crosses Odoo and a
link that leaks stops working almost at once.
"""
import re
import time

from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_visible_record,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.models.agent_client import (
    AGENT_BAD_ANSWER,
    LINK_TIMEOUT_SECONDS,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    RECORDING_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_recording_access import (
    recording_finished,
)

RECORDING_URL_PATTERN = re.compile(r'^https?://.+')
RECORDING_LINK_MIN_SECONDS = 1
RECORDING_LINK_SECONDS = 60
NO_RECORDING = 'This call has no recording.'


def can_listen():
    """Whether the user may listen: the listening capability and the recording feature being readable, both."""
    env = request.env
    return (
        env['liwan.access.service']._liwan_has_capability(env.user, 'telephony.recordings.listen', company=env.company)
        and env['liwan.entitlement.service']._liwan_feature_read(RECORDING_FEATURE)
    )


def get_company_call(call_id):
    """The visible call ``call_id`` in the current working company, or ``MissingError``."""
    call = get_visible_record('liwan.telephony.call', call_id)
    if call.company_id != request.env.company:
        raise MissingError(request.env._('Record does not exist'))
    return call


class TelephonyRecordingController(http.Controller):

    @http.route(
        '/api/v1/telephony/calls/<int:call_id>/recording',
        type='json2',
        auth='user',
        methods=['GET'],
        readonly=False,
    )
    @api_handler
    @requires_feature(EVENTS_FEATURE, RECORDING_FEATURE, operation='read')
    @requires_capability('telephony.recordings.listen')
    def recording_link(self, call_id, **_):
        """A one-minute signed link to the recording of a call whose recording is ready.

        A call outside the caller's visibility, one whose recording is not ready and an anonymised one answer the same
        not-found. The agent is asked inside this request's transaction, which holds no row lock yet, so it gets a
        short timeout.
        """
        call = get_company_call(call_id)
        if not can_listen():
            raise ApiError(403, 'forbidden', request.env._('Recording access is required.'))
        if call.recording_state != 'available' or not recording_finished(call):
            raise ApiError(404, 'not_found', NO_RECORDING)
        answer = request.env['liwan.telephony.agent']._liwan_request(
            'POST',
            '/recordings/link',
            {
                'linkedid': call.linkedid,
                'database': request.env.cr.dbname,
                'expires_at': int(time.time()) + RECORDING_LINK_SECONDS,
            },
            not_found_message=NO_RECORDING,
            timeout=LINK_TIMEOUT_SECONDS,
        )
        url = answer.get('url')
        expires_in = answer.get('expiresInSeconds')
        valid = (
            isinstance(url, str) and bool(RECORDING_URL_PATTERN.fullmatch(url))
            and type(expires_in) is int and RECORDING_LINK_MIN_SECONDS <= expires_in <= RECORDING_LINK_SECONDS
        )
        if not valid:
            raise ApiError(502, 'bad_gateway', AGENT_BAD_ANSWER)
        # The listen is recorded before the link is handed out, so the audit never misses a play it permitted.
        request.env['liwan.telephony.recording.access']._liwan_record_listen(call)
        return {'url': url, 'expiresInSeconds': expires_in}
