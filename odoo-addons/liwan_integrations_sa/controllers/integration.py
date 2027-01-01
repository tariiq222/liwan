# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The guard of the /api/v1/integration/* routes that applications build on (spec section 9).

An application declares a machine route with ``integration_route`` instead of ``http.route``; the auth method
(``models/ir_http.py``) has already checked the key, its scope, its origin and the features before the handler runs::

    from odoo.addons.liwan_integrations_sa.controllers.integration import integration_route
    from odoo.addons.liwan_integrations_sa.controllers.site_guard import integration_site, site_write_guard

    class DeskSite(http.Controller):

        @integration_route('/api/v1/integration/desk/topics', scope='desk.topics.read', methods=['GET'], cors=True)
        def list_topics(self, **_):
            site = integration_site()  # the auth method has charged the read
            ...
            return {'items': items, 'total': total}

        @integration_route('/api/v1/integration/desk/tickets', scope='desk.tickets.create', methods=['POST'], cors=True)
        def create_ticket(self, **body):
            token = ...  # validate the body first
            site_write_guard(token)  # the visitor, the human check, then the key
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
    NO_STORE,
    PREFLIGHT,
    RATE_LIMITED,
    READ_METHODS,
    READS_ROUTING,
    REFUSED,
    SCOPE_ROUTING,
    log_outcome,
    once_per_request,
    refusal_response,
)

ALLOWED_HEADERS = 'Authorization, Content-Type'
EXPOSED_HEADERS = 'Retry-After'
# What a website reads may stay in its visitor's own browser for a minute, never in a shared cache: that would outlive
# unpublishing it.
READ_CACHE_CONTROL = 'private, max-age=60'
READ_VARY = 'Origin, Authorization'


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
    response.headers['Cache-Control'] = NO_STORE
    return response


def integration_route(route, *, scope, methods, cors=False, cache=True):
    """``http.route`` for a machine route of scope ``scope`` under /api/v1/integration/.

    ``type='json2'``, ``auth='integration_key'``, ``save_session=False``. ``cors=True`` (routes that accept
    publishable keys only) also routes ``OPTIONS`` here, answers the preflight of an allowlisted origin, and adds the
    CORS headers to every answer but the refusal. Such a route declares reads (``GET``, ``HEAD``) or writes, never both: a
    preflight names the URL only, and a read is answered in a tenant that may no longer write. A 200 of its reads may be
    kept by the visitor's browser for a minute; ``cache=False`` forbids that, for answers that go stale at once.
    """
    reads = READ_METHODS.issuperset(methods)
    if cors and not reads and not READ_METHODS.isdisjoint(methods):
        msg = f'{route}: a route of websites declares reads or writes, never both'
        raise ValueError(msg)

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
            if cors and reads and response.status_code == 200:
                response.headers['Cache-Control'] = READ_CACHE_CONTROL if cache else NO_STORE
                response.headers['Vary'] = READ_VARY
            return response

        route_methods = [*methods, 'OPTIONS'] if cors else list(methods)
        return http.route(
            route, type='json2', auth=INTEGRATION_AUTH, methods=route_methods, save_session=False, readonly=False,
            **{SCOPE_ROUTING: scope, CORS_ROUTING: cors, READS_ROUTING: reads},
        )(endpoint)
    return decorator
