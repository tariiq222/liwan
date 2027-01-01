# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The lead route of integration keys: ``POST /api/v1/integration/crm/leads`` (spec section 12).

The order of the checks is the abuse defence: the guard authenticates, the intake must match the key, the body is
validated, and only then do the limits and the human check run, so a failed check reaches no counter but the per-client one
(or the intake's overflow budget, for a client the key's counters can no longer tell apart), and neither the store nor dedup.
"""
import logging
from urllib.parse import urlsplit

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.models.client_address import client_address
from odoo.addons.liwan_crm.models.crm_lead_intake import TURNSTILE_USE
from odoo.addons.liwan_crm.models.crm_lead_intake_bucket import (
    INTAKE,
    OVERFLOW,
    SECONDS_PER_MINUTE,
)
from odoo.addons.liwan_crm.models.integration_registry import (
    INTAKE_MODEL,
    LEADS_CREATE_SCOPE,
)
from odoo.addons.liwan_crm.providers import turnstile
from odoo.addons.liwan_crm.serializers.free_mail import is_business_email
from odoo.addons.liwan_crm.serializers.intake import parse_lead_body
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    charge_publishable_key,
    integration_client_requests,
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.models.errors import (
    IntegrationRateLimited,
    IntegrationRefused,
)
from odoo.addons.liwan_integrations_sa.models.ir_http import once_per_request
from odoo.addons.liwan_integrations_sa.providers.errors import ProviderError

_logger = logging.getLogger(__name__)

# The intake mode each kind of key may post to; any other pairing is the single refusal.
MODE_OF_KIND = {'publishable': 'web_form', 'secret': 'server'}

# Request slots (``once_per_request``): Odoo replays a whole request after a serialization failure, and neither the
# Cloudflare verdict nor the intake's counter (committed on its own cursor) may be spent a second time by a replay.
HUMAN_CHECK_SLOT = 'liwan_crm_human_check'
INTAKE_CHARGE_SLOT = 'liwan_crm_intake_charge'
OVERFLOW_CHARGE_SLOT = 'liwan_crm_overflow_charge'


def _invalid_human_check():
    return ApiError(422, 'invalid', 'the human check failed', field='human_check')


def _seconds_to_next_minute():
    return SECONDS_PER_MINUTE - fields.Datetime.now().second


def _check_email(intake, submission):
    if not intake.business_email_only:
        return
    if not submission['email'] or not is_business_email(submission['email']):
        raise ApiError(422, 'invalid', 'a business email address is required', field='email')


def _normalized_phone(submission):
    if not submission['phone']:
        return ''
    phone = request.env['liwan.customers.service']._liwan_phone_or_none(submission['phone'])
    if not phone:
        raise ApiError(422, 'invalid', 'must be a valid phone number', field='phone')
    return phone


def _human_verdict(key, token):
    """Whether Cloudflare accepts ``token`` for a host the key allows.

    Fails closed: no token, no usable Turnstile connection, an unreachable Cloudflare, a refused secret or any
    other failure of the check all fail.
    """
    connection = request.env[INTAKE_MODEL]._liwan_turnstile_connection()
    if not token or not connection:
        return False
    try:
        secret = connection._liwan_access(TURNSTILE_USE)['secret_key']
    except UserError:
        return False
    try:
        answer = turnstile.verify(secret, token, client_address(request.httprequest))
        hosts = {urlsplit(origin).hostname for origin in key.allowed_origins or ()}
        return bool(answer['success']) and answer['hostname'] in hosts
    except ProviderError:
        return False
    except Exception as error:  # noqa: BLE001 - an unexpected failure of the check is a failed check, never a 500
        _logger.warning('the Turnstile check failed unexpectedly: %s', type(error).__name__)
        return False


def _verify_human(key, token):
    """422 ``human_check`` unless the human check passes; the verdict is asked once per request, replays included."""
    if not once_per_request(HUMAN_CHECK_SLOT, key.id, lambda: _human_verdict(key, token)):
        raise _invalid_human_check()


def _charge(slot, key, intake, kind):
    """429 when ``kind``'s counter of the intake is spent; charged once per request, replays included."""
    bucket = request.env['liwan.crm.lead.intake.bucket']
    wait = once_per_request(slot, key.id, lambda: bucket._liwan_charge(intake, kind))
    if wait:
        raise IntegrationRateLimited(wait)


def _check_client(key, intake):
    """The per-client limit of a publishable key, before the human check.

    A client the key's counters cannot tell apart (more than 50 distinct clients in the minute, all counted in one
    shared row) has no per-client count. It is not refused outright, or fifty spoofed clients would shut the form:
    it spends the intake's shared overflow budget instead, so the traffic that reaches Cloudflare stays bounded.
    """
    client_requests = integration_client_requests()
    if client_requests is None:
        _charge(OVERFLOW_CHARGE_SLOT, key, intake, OVERFLOW)
    elif client_requests > intake.per_client_limit_per_minute:
        raise IntegrationRateLimited(_seconds_to_next_minute())


def _check_limits(intake, key, token):
    """The limits and the human check, in the order of the spec: the client, the human check, the key, the intake.

    A publishable key's intake is a web form, and a web form always has the Turnstile check (a stored copy of its mode,
    pinned by the model's constraints), so every publishable request passes it.
    """
    if key.kind == 'publishable':
        _check_client(key, intake)
        _verify_human(key, token)
        charge_publishable_key(key)
    _charge(INTAKE_CHARGE_SLOT, key, intake, INTAKE)


class CrmLeadIntakeController(http.Controller):

    @integration_route('/api/v1/integration/crm/leads', scope=LEADS_CREATE_SCOPE, methods=['POST'], cors=True)
    def create_lead(self, **body):
        key = integration_key()
        intake = key._liwan_require_bound(INTAKE_MODEL, key.bound_res_id)
        if intake.mode != MODE_OF_KIND[key.kind]:
            raise IntegrationRefused()
        submission = parse_lead_body(body)
        if submission.get('sales_request') and (key.kind != 'secret' or not intake.allow_sales_requests):
            raise IntegrationRefused()
        _check_email(intake, submission)
        token = submission.pop('human_check_token')
        submission['phone'] = _normalized_phone(submission)
        _check_limits(intake, key, token)
        lead_id = intake._liwan_submit(submission)
        answer = {'status': 'received' if lead_id else 'review'}
        if key.kind == 'secret' and lead_id:
            answer['lead_id'] = lead_id
        return request.make_json_response(answer, status=202)
