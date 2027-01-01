# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The lead route of integration keys: ``POST /api/v1/integration/crm/leads`` (spec section 12).

The order of the checks is the abuse defence: the auth method accepts the key, the key leads to its intake (the bound one of
a secret key, the one behind the named form of a website), the body is validated, and only then does the website's guard run
(the visitor, the human check, the key) and after it the intake's own limit. A failed human check so reaches no counter but
the visitor's, and neither the store nor dedup.
"""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_crm.models.crm_site_form import DEFAULT_FORM
from odoo.addons.liwan_crm.models.integration_registry import (
    INTAKE_MODEL,
    LEADS_CREATE_SCOPE,
)
from odoo.addons.liwan_crm.serializers.free_mail import is_business_email
from odoo.addons.liwan_crm.serializers.intake import parse_lead_body
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.controllers.site_guard import (
    integration_site,
    site_write_guard,
)
from odoo.addons.liwan_integrations_sa.models.errors import (
    IntegrationRateLimited,
    IntegrationRefused,
)
from odoo.addons.liwan_integrations_sa.models.ir_http import once_per_request

# Request slot (``once_per_request``): Odoo replays a whole request after a serialization failure, and the intake's counter
# (committed on its own cursor) may not be spent a second time by a replay.
INTAKE_CHARGE_SLOT = 'liwan_crm_intake_charge'


def _take_intake(key, body):
    """The intake this request posts to, or the single refusal; the form a website names is taken out of ``body``.

    A secret key posts to the server intake it is bound to and names no form.
    """
    if key.kind == 'publishable':
        return integration_site()._liwan_crm_form_intake(body.pop('form', DEFAULT_FORM))
    intake = key._liwan_require_bound(INTAKE_MODEL, key.bound_res_id)
    if intake.mode != 'server' or 'form' in body:
        raise IntegrationRefused()
    return intake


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


def _charge_intake(key, intake):
    """429 when the intake's own limit is spent; charged once per request, replays included."""
    bucket = request.env['liwan.crm.lead.intake.bucket']
    wait = once_per_request(INTAKE_CHARGE_SLOT, key.id, lambda: bucket._liwan_charge(intake))
    if wait:
        raise IntegrationRateLimited(wait)


class CrmLeadIntakeController(http.Controller):

    @integration_route('/api/v1/integration/crm/leads', scope=LEADS_CREATE_SCOPE, methods=['POST'], cors=True)
    def create_lead(self, **body):
        key = integration_key()
        intake = _take_intake(key, body)
        submission = parse_lead_body(body)
        if submission.get('sales_request') and (key.kind != 'secret' or not intake.allow_sales_requests):
            raise IntegrationRefused()
        _check_email(intake, submission)
        token = submission.pop('human_check_token')
        submission['phone'] = _normalized_phone(submission)
        if key.kind == 'publishable':
            site_write_guard(token)
        _charge_intake(key, intake)
        lead_id = intake._liwan_submit(submission)
        answer = {'status': 'received' if lead_id else 'review'}
        if key.kind == 'secret' and lead_id:
            answer['lead_id'] = lead_id
        return request.make_json_response(answer, status=202)
