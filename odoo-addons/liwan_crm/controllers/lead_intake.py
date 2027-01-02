# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""CRM lead receivers and readiness under ``/api/v1/integration/crm/leads`` (spec section 12).

The order of the checks is the abuse defence: the guard authenticates, the intake must match the key, the body is
validated, and only then do the limits and the human check run, so a failed check reaches no counter but the per-client one
(or the intake's overflow budget, for a client the key's counters can no longer tell apart), and neither the store nor dedup.
"""
from odoo import fields, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_crm.models.crm_lead_intake_bucket import (
    INTAKE,
    OVERFLOW,
    SECONDS_PER_MINUTE,
)
from odoo.addons.liwan_crm.models.integration_registry import (
    INTAKE_MODEL,
    LEADS_CREATE_SCOPE,
)
from odoo.addons.liwan_crm.serializers.free_mail import is_business_email
from odoo.addons.liwan_crm.serializers.intake import parse_lead_body
from odoo.addons.liwan_integrations_sa.controllers.human_check import verify_human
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

# The intake mode each kind of key may post to; any other pairing is the single refusal.
MODE_OF_KIND = {'publishable': 'web_form', 'secret': 'server'}

# Request slots (``once_per_request``): Odoo replays a whole request after a serialization failure, and the intake's
# counters (committed on their own cursor) may not be spent a second time by a replay.
INTAKE_CHARGE_SLOT = 'liwan_crm_intake_charge'
OVERFLOW_CHARGE_SLOT = 'liwan_crm_overflow_charge'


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
        verify_human(key, token, request.env[INTAKE_MODEL]._liwan_turnstile_connection())
        charge_publishable_key(key)
    _charge(INTAKE_CHARGE_SLOT, key, intake, INTAKE)


def _require_demo_intake(key, intake):
    """Live receiver checks shared by readiness and each demo write; never trust a past readiness result."""
    if (
        key.kind != 'secret' or key.scopes != [LEADS_CREATE_SCOPE]
        or intake.company_id != key.company_id or intake.company_id != request.env.company
        or not intake.active or intake.mode != 'server' or not intake.allow_sales_requests
        or intake.dedup != 'email_or_phone' or intake.submission_purpose not in ('registration', 'quote')
    ):
        raise IntegrationRefused()


def _receive_lead(body, *, demo):
    key = integration_key()
    intake = key._liwan_require_bound(INTAKE_MODEL, key.bound_res_id)
    if demo:
        _require_demo_intake(key, intake)
    if intake.mode != MODE_OF_KIND[key.kind]:
        raise IntegrationRefused()
    submission = parse_lead_body(body)
    purpose = 'quote' if submission.get('sales_request') else 'registration'
    if intake.submission_purpose not in ('any', purpose):
        raise IntegrationRefused()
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


class CrmLeadIntakeController(http.Controller):

    @integration_route('/api/v1/integration/crm/leads', scope=LEADS_CREATE_SCOPE, methods=['POST'], cors=True)
    def create_lead(self, **body):
        return _receive_lead(body, demo=False)

    @integration_route('/api/v1/integration/crm/leads/demo', scope=LEADS_CREATE_SCOPE, methods=['POST'])
    def create_demo_lead(self, **body):
        return _receive_lead(body, demo=True)

    @integration_route('/api/v1/integration/crm/leads/readiness', scope=LEADS_CREATE_SCOPE, methods=['POST'])
    def readiness(self, **body):
        try:
            payload = request.get_json_data()
        except ValueError:
            raise IntegrationRefused() from None
        if body or type(payload) is not dict or payload:
            raise IntegrationRefused()
        key = integration_key()
        intake = key._liwan_require_bound(INTAKE_MODEL, key.bound_res_id)
        _require_demo_intake(key, intake)
        return {
            'company_id': intake.company_id.id,
            'intake_id': intake.id,
            'submission_purpose': intake.submission_purpose,
        }
