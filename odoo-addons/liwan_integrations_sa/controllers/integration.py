# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The guard of the /api/v1/integration/* routes that applications build on (spec section 9).

An application declares a machine route with ``integration_route`` instead of ``http.route``; the auth method
(``models/ir_http.py``) has already checked the key, its scope, its origin and the features before the handler runs::

    from odoo.addons.liwan_integrations_sa.controllers.integration import (
        charge_publishable_key, integration_client_requests, integration_key, integration_route,
    )

    class LeadIntake(http.Controller):

        @integration_route('/api/v1/integration/crm/leads', scope='crm.leads.create', methods=['POST'], cors=True)
        def create_lead(self, **body):
            key = integration_key()
            intake = key._liwan_require_bound('crm.lead.intake', key.bound_res_id)
            ...  # the intake's human check and, for a publishable key, its per-client limit
            #      against ``integration_client_requests()`` (this minute's requests of the client, this one included;
            #      None for a client counted in the shared overflow row, which the per-client limit leaves out)
            if key.kind == 'publishable':
                charge_publishable_key(key)
            ...
            return request.make_json_response({'status': 'received'}, status=202)

The handler runs inside ``api_handler`` (its errors are the usual 422/403 answers) as the technical user, in the
key's company alone. ``IntegrationRefused`` (raised by ``_liwan_require_bound``, or by the handler itself for a
record it must not touch) answers the single refusal, and so does any other 404 that leaves the handler: a refusal
is never worded by the handler or translated into the caller's language.
"""
import functools

from werkzeug.exceptions import NotFound

from odoo import http
from odoo.http import Response, request

from odoo.addons.liwan_api.controllers.common import api_handler, error_response
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_AUTH
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRateLimited
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    CHARGE_SLOT,
    CORS_ROUTING,
    PREFLIGHT,
    RATE_LIMITED,
    REFUSED,
    SCOPE_ROUTING,
    log_outcome,
    once_per_request,
    refusal_response,
)

ALLOWED_HEADERS = 'Authorization, Content-Type'
EXPOSED_HEADERS = 'Retry-After'


def _auth():
    return request.env.context[AUTH_CONTEXT]


def integration_key():
    """The authenticated key of this request, in the environment of its company."""
    auth = _auth()
    return request.env['liwan.integration.key'].with_context(allowed_company_ids=[auth.company_id]).browse(auth.key_id)


def integration_client_requests():
    """This minute's requests of the publishable key's client bucket, this request included, as counted by the auth
    method (a replay-safe single statement, never a stale read).

    None when the client was counted in the shared overflow row (more than ``SITE_WRITE_VISITOR_ROWS_MAX`` distinct clients
    in the minute): that count belongs to no client, so the route's per-client limit does not apply to it and the
    human check and the key's own limit cover that client.
    """
    visitor = _auth().visitor
    if visitor is None:
        return 0
    return None if visitor.shared else visitor.requests


def charge_publishable_key(key):
    """Charge a publishable key's per-minute limit; call it once the route's human check has passed (spec section 12).

    The auth method charges a secret key itself and only counts a publishable key's client, so failed human checks
    cannot use up a form's limit. Over the limit, the route answers 429 ``rate_limited`` with ``Retry-After``.
    A secret key is charged by the auth method, so charging one here is a programming error.
    """
    if key.kind != 'publishable':
        msg = 'only a publishable key is charged by its route'
        raise TypeError(msg)
    wait = once_per_request(CHARGE_SLOT, key.id, key._liwan_charge_request)
    if wait:
        log_outcome(key.id, RATE_LIMITED)
        raise IntegrationRateLimited(wait)


def _with_cors(response, origin, *, preflight_methods=None):
    headers = response.headers
    headers['Access-Control-Allow-Origin'] = origin
    headers['Vary'] = 'Origin'
    if preflight_methods:
        headers['Access-Control-Allow-Methods'] = ', '.join(preflight_methods)
        headers['Access-Control-Allow-Headers'] = ALLOWED_HEADERS
    else:
        headers['Access-Control-Expose-Headers'] = EXPOSED_HEADERS
    return response


def _rate_limited(retry_after):
    response = error_response(429, 'rate_limited', 'too many requests for this key; retry later')
    response.headers['Retry-After'] = str(retry_after)
    return response


def integration_route(route, *, scope, methods, cors=False):
    """``http.route`` for a machine route of scope ``scope`` under /api/v1/integration/.

    ``type='json2'``, ``auth='integration_key'``, ``save_session=False``. ``cors=True`` (routes that accept
    publishable keys only) also routes ``OPTIONS`` here, answers the preflight of an allowlisted origin, and adds the
    CORS headers to every answer but the refusal.
    """
    def decorator(func):
        handler = api_handler(func)

        @functools.wraps(func)
        def endpoint(self, *args, **kwargs):
            auth = _auth()
            if auth.outcome == REFUSED:
                return refusal_response()
            if auth.outcome == PREFLIGHT:
                return _with_cors(request.make_response('', status=204), auth.origin, preflight_methods=methods)
            if auth.outcome == RATE_LIMITED:
                response = _rate_limited(auth.retry_after)
            else:
                try:
                    response = handler(self, *args, **kwargs)
                except NotFound:
                    log_outcome(auth.key_id, REFUSED)
                    return refusal_response()
                except IntegrationRateLimited as limited:
                    response = _rate_limited(limited.retry_after)
                if not isinstance(response, Response):
                    response = request.make_json_response(response)
            # A 404 is the refusal whatever raised it: the same fixed body and headers, never the handler's wording.
            if response.status_code == 404:
                log_outcome(auth.key_id, REFUSED)
                return refusal_response()
            if cors and auth.origin:
                _with_cors(response, auth.origin)
            return response

        route_methods = [*methods, 'OPTIONS'] if cors else list(methods)
        return http.route(
            route, type='json2', auth=INTEGRATION_AUTH, methods=route_methods, save_session=False, readonly=False,
            **{SCOPE_ROUTING: scope, CORS_ROUTING: cors},
        )(endpoint)
    return decorator
