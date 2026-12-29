# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import re
from functools import partial
from time import monotonic

from werkzeug.exceptions import (
    Forbidden,
    NotFound,
    RequestEntityTooLarge,
    Unauthorized,
    abort,
)

from odoo import models
from odoo.exceptions import AccessDenied
from odoo.http import SessionExpiredException, request

from .demo_policy import (
    MAX_REQUEST_BYTES,
    machine_callback,
    request_allowed,
    route_feature_gate,
)
from .support_broker_client import TIMEOUT

# Nobody uses Odoo's web client or its generic RPC: the Nuxt app talks to /api/v1
# and to the few stock routes listed below. Stock endpoints such as
# /web/dataset/call_kw, /json/2 and /doc skip the per-capability gates of /api/v1,
# so every request, signed in (session or API key) or not, reaches nothing outside
# this allowlist; everything else is a 404. Mirror of deploy/shared/guard.mjs.

# Routes that stay open to a session the tenant lifecycle would otherwise log out.
SESSION_ALLOWLIST = frozenset({
    '/web/session/authenticate',
    '/web/session/destroy',
    '/web/health',
})
# Static files and the image routes, also exempt from that logout.
SESSION_PREFIXES = (
    '/web/assets/',
    '/web/static/',
    '/web/image',
)
# Credentials travel in the body of these routes (auth='none'); they are closed
# before any other rule. This guard runs per database: a request whose Host selects none is
# served by Odoo's database-free router before it, which is built from ``server_wide_modules``
# alone, so stock ``rpc`` is kept out of that list (deploy/stack/odoo.conf.template) and these
# paths are absent altogether; the per-database routes stock ``rpc`` installs still land here.
RPC_PREFIXES = ('/xmlrpc', '/jsonrpc')
# LiwanOS's own Odoo routes: /api/v1 and the customer-commercial stub (R5 exception).
API_PREFIXES = ('/api/v1/', '/api/commercial/v1/')
# Odoo routes the Nuxt app calls itself (login state, bus version probe, logo, the websocket handshake). The other
# /websocket/... routes of stock bus serve notifications over HTTP and are not among them.
OPEN_ROUTES = frozenset({
    *SESSION_ALLOWLIST,
    '/web/session/get_session_info',
    '/web/binary/company_logo',
    '/websocket',
})
# Open prefixes: LiwanOS's own routes and Odoo's static assets, never their unminified debug build.
OPEN_PREFIXES = (*API_PREFIXES, '/web/assets/', '/web/static/')
DEBUG_ASSETS_PREFIX = '/web/assets/debug/'
# The exact image URLs the app builds: employee avatar (no query) and company
# favicon (a version key only), as in the shared edge.
AVATAR_PATH = re.compile(r'^/web/image/hr\.employee/[1-9][0-9]{0,9}/avatar_128$')
FAVICON_PATH = re.compile(r'^/web/image/res\.company/[1-9][0-9]{0,9}/logo/32x32$')
# The UI language (the web app's ``liwan-locale`` cookie, sent by the Nuxt proxy) selects the language of
# the server text of one /api/v1 request. Only these two values are honoured; the stored user language
# and the session are never written.
UI_LOCALE_HEADER = 'X-Liwan-Ui-Locale'
SUPPORT_VISIT_KEY = 'liwan_support_visit'
UI_LOCALES = {'ar': 'ar_001', 'en': 'en_US'}
# The favicon version is the 12-hex content hash of the logo (``_logo_version`` in liwan_api), never a write time.
VERSION_VALUE = re.compile(r'^[a-f0-9]{12}$')
BEARER_HEADER = re.compile(r'^bearer\s+(.+)$', re.IGNORECASE)
# Attachments are never served by Odoo's /web/content: each owning application streams
# its own files from /api/v1/.../attachments/<id>/download after its capability check.
LOGO_QUERY_KEYS = frozenset({'company', 'v'})
_logger = logging.getLogger(__name__)


# A bearer token authenticates a request on no route by default: an application that has a machine caller registers its
# one exact path by extending ``_liwan_bearer_routes`` and decides the user in ``_liwan_bearer_user_id``. Every other route with
# ``auth='bearer'`` (Odoo's own ``/json/2`` among them) is a 404 before the token is even looked at.


def _query_keys(httprequest):
    return set(httprequest.args)


def _may_reach(httprequest):
    path = httprequest.path
    keys = _query_keys(httprequest)
    if AVATAR_PATH.match(path):
        return not keys
    if FAVICON_PATH.match(path):
        values = httprequest.args.getlist('v')
        return keys == {'v'} and len(values) == 1 and bool(VERSION_VALUE.match(values[0]))
    if path == '/web/binary/company_logo':
        return keys <= LOGO_QUERY_KEYS
    if path.startswith(DEBUG_ASSETS_PREFIX):
        return False
    return path in OPEN_ROUTES or path.startswith(OPEN_PREFIXES)


def _guard_closes(httprequest):
    """True for a path the guard does not open: the RPC prefixes and anything ``_may_reach`` refuses."""
    return httprequest.path.startswith(RPC_PREFIXES) or not _may_reach(httprequest)


def _support_logout_readonly(original, controller, rule, args):
    # Marked support sessions need durable logout bookkeeping on the primary.
    # Ordinary sessions retain the owning route's bool or dynamic callback.
    if request and request.session.get(SUPPORT_VISIT_KEY):
        return False
    return original(controller, rule, args) if callable(original) else original


class LiwanPlatformIrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def _generate_routing_rules(self, modules, converters):
        # Stock destroy is readonly, but a support logout commits its visit end.
        # Use a copy: stock aliases can share the original routing dictionary.
        for url, endpoint in super()._generate_routing_rules(modules, converters):
            if url == '/web/session/destroy':
                endpoint.routing = {
                    **endpoint.routing,
                    'readonly': partial(_support_logout_readonly, endpoint.routing.get('readonly', False)),
                }
            yield url, endpoint

    @classmethod
    def _liwan_bearer_routes(cls):
        """The exact paths a bearer token may reach; an application adds its own through ``super()``."""
        return frozenset()

    @classmethod
    def _liwan_bearer_user_id(cls, token):
        """The user id a bearer ``token`` speaks for on the current registered route, or ``None``; an application answers through ``super()``."""

    @classmethod
    def _liwan_bearer_unauthorized(cls):
        """The JSON 401 the web app reads for a missing, malformed, unrecognised or archived-account bearer token."""
        response = request.make_json_response({'code': 'unauthorized', 'message': 'A valid bearer token is required.'}, status=401)
        return Unauthorized(response=response)

    @classmethod
    def _auth_method_bearer(cls):
        """Authenticate a registered bearer route through the application that registered it, never through Odoo's API-key table.

        Odoo's own check stores keys as hashes in ``res_users_apikeys``, which a derived credential cannot be installed into
        without SQL on an Odoo table (R9). The application that owns the route decides which user a token speaks for. Stateless
        like stock: the session is never saved. A missing, malformed or unrecognised token is the JSON 401 the web app reads.
        """
        header = request.httprequest.headers.get('Authorization') or ''
        match = BEARER_HEADER.match(header)
        uid = cls._liwan_bearer_user_id(match.group(1)) if match else None
        if not uid:
            raise cls._liwan_bearer_unauthorized()
        if request.env.uid and request.env.uid != uid:
            message = 'Session user does not match the bearer token.'
            raise AccessDenied(message)
        request.update_env(user=uid)
        request.session.can_save = False
        # Like stock, an archived account speaks for nobody.
        if not request.env.user.active:
            raise cls._liwan_bearer_unauthorized()
        cls._auth_method_user()

    @classmethod
    def _auth_method_user(cls):
        """Answer 401 ``session_required`` on /api/v1 without a session; stock Odoo answers 403.

        The web app reads 401 as "sign in again" and 403 as "not allowed", so a visitor with
        no (or an ended) session must never look like a refused signed-in user.
        """
        try:
            super()._auth_method_user()
        except SessionExpiredException:
            if not request.httprequest.path.startswith(API_PREFIXES):
                raise
            response = request.make_json_response(
                {'code': 'session_required', 'message': 'A valid session is required.'}, status=401,
            )
            raise Unauthorized(response=response) from None

    @classmethod
    def _match(cls, path_info):
        """Match no route at all for a path the guard does not open, so it answers a bare 404.

        Odoo calls this hook once per request, before it picks a dispatcher or authenticates. Deciding here
        keeps the answer the same for every caller and every route type: a ``jsonrpc`` route would answer
        a refused request with HTTP 200 and the traceback in ``error.data.debug``, ``auth='user'`` would
        raise ``SessionExpiredException`` for a visitor, and a wrong ``Content-Type`` would answer 415 and
        name the route. An unmatched path takes ``_serve_fallback``, which refuses it as well.

        The decision is about the request being served, never ``path_info``: other callers (``http_routing``
        building a URL for another language) pass a different URL, and the gate stays per request. Outside a
        request there is nothing to decide. The manifest dependency on ``http_routing`` places this override
        above its ``_match``, which would otherwise redirect a closed path by language before the guard runs.
        """
        if request and _guard_closes(request.httprequest):
            raise NotFound()
        if request and request.session.get(SUPPORT_VISIT_KEY):
            # Before routing reads from the request's possibly replicated RO
            # cursor, settle support authority on an independent primary cursor.
            cls._liwan_check_support_session()
        return super()._match(path_info)

    @classmethod
    def _liwan_check_support_session(cls):
        """Revalidate before dispatch, including stock and readonly endpoints."""
        if getattr(request, '_liwan_support_checked', False):
            return
        request._liwan_support_checked = True
        request._liwan_support_audit = None
        entry_id = request.session.get(SUPPORT_VISIT_KEY)
        visits = request.env['liwan.support.visit']._liwan_operator_visits()
        if not entry_id:
            worker = visits.env.ref('liwan_platform.support_account', raise_if_not_found=False)
            is_worker = bool(worker and request.session.uid == worker.id)
            # A configured broker must have no password/session fallback for its
            # shared worker account. Ordinary customer and unconfigured flows stay native.
            try:
                configured_worker = is_worker and bool(visits._liwan_broker_config())
            except ValueError:
                configured_worker = is_worker
            if not configured_worker:
                return
        request._liwan_support_entry = entry_id
        request._liwan_support_deadline = monotonic() + TIMEOUT
        try:
            allowed = bool(entry_id) and visits._liwan_session_visit(entry_id, request.session.uid, bind_audit=True, deadline=request._liwan_support_deadline)
        except Exception:  # noqa: BLE001 -- failure at the private gate grants no request and reveals no provider data.
            _logger.warning('support_session_check_unavailable')
            allowed = False
        if allowed:
            return
        request.session.logout(keep_db=True)
        request.update_env(user=None, su=False)
        response = request.make_json_response({'code': 'session_required', 'message': 'A valid session is required.'}, status=401)
        # A response abort is handled by _serve_db with post_dispatch, saving
        # the hard-rotated logged-out cookie even when refusal precedes routing.
        abort(response)

    @classmethod
    def _post_logout(cls):
        entry_id = getattr(request, '_liwan_support_entry', None)
        request._liwan_support_entry = None
        request._liwan_support_audit = None
        if entry_id:
            # logout clears the native session before calling this hook, so the
            # authenticated request records the id before stock authentication.
            visits = request.env['liwan.support.visit']._liwan_operator_visits()
            try:
                visits._liwan_session_visit(entry_id, None, close=True, deadline=getattr(request, '_liwan_support_deadline', monotonic()))
            except Exception:  # noqa: BLE001 -- native logout must still rotate/delete the session when its database is unavailable.
                _logger.warning('support_session_termination_unavailable')
        return super()._post_logout()

    @classmethod
    def _authenticate_explicit(cls, auth):
        cls._liwan_check_support_session()
        # Bearer: exact match only (no prefix, no trailing slash, no other case). A foreign path never reaches the key check.
        if auth == 'bearer' and request.httprequest.path not in cls._liwan_bearer_routes():
            raise NotFound()
        super()._authenticate_explicit(auth)
        user = request.env.user
        has_user = bool(user) and not user._is_public()
        path = request.httprequest.path
        exempt = path in SESSION_ALLOWLIST or path.startswith(SESSION_PREFIXES + API_PREFIXES)
        if has_user and not exempt:
            service = request.env['liwan.entitlement.service']
            if service._liwan_session_forbidden(user):
                request.session.logout(keep_db=True)
                raise AccessDenied()

    @classmethod
    def _serve_fallback(cls):
        """Serve nothing on a path the guard closes, and answer an unmatched /api/v1 path with the JSON 404.

        A closed path that matches a route lands here after ``_match`` refused it. Stock Odoo would look up a
        binary attachment whose ``url`` is that path (with ``sudo()``), so a closed path never reaches it.

        Stock Odoo renders its HTML error page when the ``<int:...>`` converter rejects an id, before
        ``api_handler`` can run. The web app reads the body ``code``, so an API path never gets HTML.
        """
        if _guard_closes(request.httprequest):
            return None
        cls._liwan_check_support_session()
        response = super()._serve_fallback()
        if response is None and request.httprequest.path.startswith(API_PREFIXES):
            return request.make_json_response({'code': 'not_found', 'message': 'Record does not exist'}, status=404)
        return response

    @classmethod
    def _pre_dispatch(cls, rule, args):
        super()._pre_dispatch(rule, args)
        httprequest = request.httprequest
        if (httprequest.path.startswith(API_PREFIXES)
                and not request.env['liwan.entitlement.service']._liwan_external_comms_allowed()):
            endpoint = rule.endpoint.func if hasattr(rule.endpoint, 'func') else rule.endpoint
            operation, keys, match = route_feature_gate(endpoint)
            service = request.env['liwan.entitlement.service']
            checks = [service._liwan_feature_write(key) for key in keys]
            feature_closed = operation == 'write' and bool(checks) and (
                not any(checks) if match == 'any' else not all(checks)
            )
            auth = rule.endpoint.routing.get('auth')
            machine = machine_callback(auth, rule.rule)
            allowed = machine or request_allowed(
                httprequest.path, httprequest.method,
                restricted=request.env['liwan.access.service']._liwan_demo_visitor(),
                feature_closed=feature_closed, reading=operation == 'read',
            )
            if not allowed:
                _logger.info('demo operation refused category=request')
                response = request.make_json_response(
                    {'code': 'demo_operation_disabled', 'message': request.env._('This operation is unavailable in a demo.')}, status=403,
                )
                raise Forbidden(response=response)
            if not machine:
                httprequest.max_content_length = min(httprequest.max_content_length or MAX_REQUEST_BYTES, MAX_REQUEST_BYTES)
            if not machine and (httprequest.content_length or 0) > MAX_REQUEST_BYTES:
                _logger.info('demo operation refused category=request_size')
                response = request.make_json_response(
                    {'code': 'demo_request_too_large', 'message': request.env._('The demo request is too large.')}, status=413,
                )
                raise RequestEntityTooLarge(response=response)
        if not httprequest.path.startswith(API_PREFIXES):
            return
        code = UI_LOCALES.get((httprequest.headers.get(UI_LOCALE_HEADER) or '').strip().lower())
        installed = {lang for lang, _name in request.env['res.lang'].get_installed()}
        if code in installed:
            request.update_context(lang=code)
