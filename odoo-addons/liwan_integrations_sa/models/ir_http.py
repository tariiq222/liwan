# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The ``integration_key`` auth method of the /api/v1/integration/* routes (spec section 9, owner decision F).

A route declares it through ``controllers/integration.py`` (``integration_route``), which records the route's scope
in its routing. ``_authenticate`` hands such a route to ``_auth_method_integration_key`` without looking at any
session: the request runs as the technical user of this addon, whose only authority is its group's ACL rows, in the
company of the key alone. No step elevates the environment.

The method never raises a refusal. It decides once, after doing the same lookups on every path, and leaves the
decision in the request context (``AUTH_CONTEXT``); the route wrapper answers it, so every refusal leaves through the
one ``refusal_response``. The usage counters are written on a short cursor of their own (``integration_key.py``).

Odoo's request retry replays the whole request, ``_authenticate`` included, after that cursor has committed. The result
of each counter write is therefore kept for the request (``once_per_request``) and a replay reuses it, so one request
is charged once.
"""
import hmac
import logging
import os
import re
from dataclasses import dataclass

from odoo import fields, models
from odoo.exceptions import ConcurrencyError
from odoo.http import request
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from .constants import (
    BUDGET_READS,
    BUDGET_REQUESTS,
    FEATURE,
    INTEGRATION_AUTH,
    INTEGRATION_USER,
    SITE_COMPONENT_MODEL,
    SITE_MODEL,
    SITE_READ_KEY_LIMIT,
    SITE_READ_VISITOR_LIMIT,
    SITE_READ_VISITOR_ROWS_MAX,
    SITE_WRITE_VISITOR_ROWS_MAX,
    SITES_FEATURE,
)
from .errors import IntegrationRefused
from .integration_key import binding_probe, hash_value
from .integration_key_usage import Budget, VisitorCount, client_bucket
from odoo.addons.liwan_api.controllers.common import WORKING_COMPANY_KEY
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# Every authenticated use and every refusal, with the key id (or ``none``), the path and the outcome class. Never
# the value, its hash or the Authorization header.
_audit = logging.getLogger('odoo.addons.liwan_integrations_sa.integration_audit')

# Routing keys set by ``integration_route``; Odoo keeps unknown routing keys on the endpoint.
SCOPE_ROUTING = 'liwan_integration_scope'
CORS_ROUTING = 'liwan_integration_cors'
# Whether every declared method of the route is a read. A preflight is decided by it, never by the method the browser
# announces: the web tier drops ``Access-Control-Request-Method``.
READS_ROUTING = 'liwan_integration_reads'
# Context keys: the route's declaration during authentication, then the decision.
ROUTE_CONTEXT = 'liwan_integration_route'
AUTH_CONTEXT = 'liwan_integration_auth'
# The scheme name in any case, then exactly one space; the hashed value is everything after it.
BEARER = re.compile(r'^bearer (.+)$', re.IGNORECASE | re.DOTALL)
# Slots of ``request.httprequest.environ`` (which survives a retry) that keep a counter result for the request.
USE_SLOT = 'liwan_integration_use'
CHARGE_SLOT = 'liwan_integration_charge'
READ_METHODS = frozenset({'GET', 'HEAD'})
# The visitor's address as the edge set it and the shared stack's guard relays it on the hop to Odoo.
CLIENT_ADDRESS_HEADER = 'X-Liwan-Client-Ip'
# The shared stack's Odoo container sets this variable to ``shared`` (``liwan_shared_dbselect`` reads it the same way; this
# addon does not depend on that one, so it reads the variable itself).
TENANCY_MODE_ENV = 'LIWAN_TENANCY_MODE'
SHARED_TENANCY = 'shared'
NOT_FOUND_MESSAGE = 'Record does not exist'
NO_STORE = 'no-store'
# Every website's reads have the same limits; they never spend the writes' budget (``site_write_budget``).
READ_BUDGET = Budget(BUDGET_READS, SITE_READ_VISITOR_LIMIT, SITE_READ_KEY_LIMIT, SITE_READ_VISITOR_ROWS_MAX)
# Failures Odoo's request retry replays: never turned into a refusal.
REPLAYED = (*PG_CONCURRENCY_EXCEPTIONS_TO_RETRY, ConcurrencyError)
KEY_MODEL = 'liwan.integration.key'
DECISION_FIELDS = ['active', 'value_hash', 'kind', 'scopes', 'allowed_origins', 'bound_model', 'bound_res_id', 'company_id']

OK = 'ok'
REFUSED = 'refused'
RATE_LIMITED = 'rate_limited'
PREFLIGHT = 'preflight'


@dataclass(frozen=True)
class IntegrationAuth:
    """The decision of one request: its outcome and, once a key is accepted, the key, its company and the origin."""
    outcome: str
    key_id: int = 0
    company_id: int = 0
    # The allowlisted origin a CORS answer echoes; empty for a secret key.
    origin: str = ''
    retry_after: int = 0
    # A publishable key: this minute's count of its visitor; None for a secret key or an address that is no client.
    visitor: VisitorCount | None = None
    # Non-secret binding of the authenticated route; JSON/context dictionaries never constitute decisions.
    customer_id: int = 0
    scope: str = ''
    # The website of a publishable key; 0 for a secret key.
    site_id: int = 0


REFUSAL = IntegrationAuth(REFUSED)


def refusal_response():
    """The single refusal: the same 404, body and headers for every refused request (spec section 9)."""
    return request.make_json_response(
        {'code': 'not_found', 'message': NOT_FOUND_MESSAGE}, status=404,
        headers={'Cache-Control': NO_STORE},
    )


def site_write_budget(key, site):
    """The budget of ``key``'s writes: the visitor limit of its website ``site`` (empty for a secret key) and its own limit."""
    return Budget(BUDGET_REQUESTS, site.visitor_limit_per_minute, key.rate_limit_per_minute, SITE_WRITE_VISITOR_ROWS_MAX)


def visitor_wait(key, visitor, budget, now):
    """The seconds ``visitor`` (a ``VisitorCount``) waits when it is over its limit of ``budget``, else 0.

    Visitors counted in the shared row have the key's limit between them. Without a client address there is no visitor to
    limit, and the key's own limit still covers the request; the shared stack refuses such a request before this.
    """
    if visitor is None:
        return 0
    return key._liwan_wait(visitor.requests, budget.key_limit if visitor.shared else budget.visitor_limit, now)


def bearer_token(header):
    """The token of an ``Authorization: Bearer <token>`` header, or the empty string."""
    match = BEARER.match(header or '')
    return match.group(1) if match else ''


def through_guard():
    """Whether this Odoo runs on the shared stack, where every request comes through the platform's guard.

    The deployment decides it, never the request: a direct caller can send any ``Host`` or header it likes, so nothing
    in the request can say a guard was passed. Where it is not ``shared`` the header is never read.
    """
    return os.environ.get(TENANCY_MODE_ENV) == SHARED_TENANCY


def client_address():
    """The client address of this request, or the empty string when it has none.

    On the shared stack it is the ``X-Liwan-Client-Ip`` header: the edge (Caddy) sets it from the socket peer, and the
    guard relays a valid IP it receives from its trusted peer. Only a plain address counts; a missing or malformed one
    leaves no client (the caller refuses a publishable key then, as one shared bucket would let anyone use up every
    other client's limit). On every other deployment (dedicated, development) it is ``REMOTE_ADDR``, with Odoo's
    ``proxy_mode`` set by the operator so that the proxy's ``X-Forwarded-For`` applies, and the header is ignored
    whatever the request claims. That address is also the platform's own for the sign-in throttle
    (``liwan.login.throttle._liwan_origin``).
    """
    httprequest = request.httprequest
    if not through_guard():
        return httprequest.environ.get('REMOTE_ADDR') or ''
    address = httprequest.headers.get(CLIENT_ADDRESS_HEADER) or ''
    return address if client_bucket(address) else ''


def once_per_request(slot, key_id, count):
    """The result of ``count()`` for this key and this HTTP request: run once, then reused by every replay."""
    done = request.httprequest.environ.setdefault(slot, {})
    if key_id not in done:
        done[key_id] = count()
    return done[key_id]


def log_outcome(key_id, outcome, error=None):
    if error is None:
        _audit.info('integration key=%s path=%s outcome=%s', key_id or 'none', request.httprequest.path, outcome)
    else:
        _audit.warning(
            'integration key=%s path=%s outcome=%s error=%s',
            key_id or 'none', request.httprequest.path, outcome, type(error).__name__,
        )


class LiwanIntegrationsIrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _authenticate(cls, endpoint):
        """Authenticate an integration route by its key alone; every other route goes the stock way."""
        routing = endpoint.routing
        if routing.get('auth') != INTEGRATION_AUTH:
            return super()._authenticate(endpoint)
        request.update_context(**{ROUTE_CONTEXT: (
            routing.get(SCOPE_ROUTING) or '', bool(routing.get(CORS_ROUTING)), bool(routing.get(READS_ROUTING)),
        )})
        return cls._auth_method_integration_key()

    @classmethod
    def _auth_method_integration_key(cls):
        """Run the request as the technical user and decide it from the key, the scope, the origin and the features.

        Stateless: the session is never saved. Any failure of the decision but one Odoo replays is the single refusal,
        logged with the key id and the exception class only.
        """
        request.session.can_save = False
        scope, cors, reads = request.env.context.get(ROUTE_CONTEXT) or ('', False, False)
        request.update_env(user=request.env['ir.model.data']._xmlid_to_res_id(INTEGRATION_USER))
        if not scope:
            # A route that declares auth='integration_key' without ``integration_route`` has no scope: nothing reaches it.
            raise IntegrationRefused(response=refusal_response())
        preflight = cors and request.httprequest.method == 'OPTIONS'
        key = request.env[KEY_MODEL]
        try:
            with request.env.cr.savepoint():
                if preflight:
                    decision = cls._liwan_integration_preflight(scope, write=not reads)
                else:
                    key = cls._liwan_integration_lookup()
                    decision = cls._liwan_integration_request(scope, key)
        except REPLAYED:
            raise
        except Exception as error:  # noqa: BLE001 - every other failure is the single refusal, logged by class only
            log_outcome(key.id, REFUSED, error)
            decision = REFUSAL
        cls._liwan_integration_pin(decision)

    @classmethod
    def _liwan_integration_pin(cls, decision):
        """Record the decision and run an accepted request in the key's company alone.

        ``api_handler`` pins every request to the working company of its session; for this stateless request that
        company is the key's, set in the request's own session object, which is never saved.
        """
        request.update_context(**{AUTH_CONTEXT: decision})
        if decision.company_id:
            request.session[WORKING_COMPANY_KEY] = decision.company_id
            request.update_context(allowed_company_ids=[decision.company_id])

    @classmethod
    def _liwan_integration_lookup(cls):
        """The one indexed lookup by the hash of the presented value (an empty recordset when none matches)."""
        digest = hash_value(bearer_token(request.httprequest.headers.get('Authorization')))
        # One query that also fetches every field the decision reads, so a known key costs no query more than an
        # unknown one. A disabled key is found too (``active_test`` off) and refused on ``active``: its refusal logs
        # its id at the same cost as any other.
        key = request.env[KEY_MODEL].with_context(active_test=False).search_fetch(
            [('value_hash', '=', digest)], DECISION_FIELDS, limit=1,
        )
        return key if hmac.compare_digest(key.value_hash or '', digest) else request.env[KEY_MODEL]

    @classmethod
    def _liwan_integration_open(cls, definition, *, write):
        """The tenant may run the request, and the service's and the scope owner's features are open."""
        env = request.env
        service = env['liwan.entitlement.service']
        try:
            service._liwan_assert_lifecycle(write=write)
            lifecycle = True
        except LiwanAccessRule:
            lifecycle = False
        integrations = service._liwan_feature_write(FEATURE) if write else service._liwan_feature_read(FEATURE)
        owner = bool(definition) and env['liwan.integration.registry']._liwan_key_scope_open(definition, write=write)
        return lifecycle and integrations and owner

    @classmethod
    def _liwan_integration_sites_open(cls, definition):
        """The tenant's policy includes, now, the websites and the scope owner's feature: what the key of a website needs
        besides ``_liwan_integration_open``.

        A website stops at once when either is switched off. The reads that a switched-off feature keeps open are for the
        tenant's own people and systems, never for the public.
        """
        service = request.env['liwan.entitlement.service']
        sites = service._liwan_feature_included(SITES_FEATURE)
        owner = bool(definition) and service._liwan_feature_included(definition['feature'])
        return sites and owner

    @classmethod
    def _liwan_integration_bound(cls, key):
        """The binding probe, run on every path with the same query: against the key's bound record when it has one,
        else against the key model itself (one search by id, company and active either way)."""
        if key.bound_model:
            return bool(binding_probe(request.env, key.bound_model, key.bound_res_id, key.company_id.id))
        binding_probe(request.env, KEY_MODEL, key.id or 0, key.company_id.id or 0)
        return bool(key)

    @classmethod
    def _liwan_integration_sites(cls, scope, keys):
        """The ids of the websites among the bound records of ``keys`` with a component that lists ``scope`` switched on.

        One search on every path: when none of ``keys`` belongs to a website (a secret, an unknown or a missing key) it
        looks for the components of website 0, which finds nothing at the same cost.
        """
        components = request.env['liwan.integration.registry']._liwan_site_scope_components(scope)
        site_ids = [key.bound_res_id for key in keys if key.bound_model == SITE_MODEL]
        rows = request.env[SITE_COMPONENT_MODEL].search_fetch([('site_id', 'in', site_ids or [0])], ['site_id', 'component'])
        return {row.site_id.id for row in rows if row.component in components}

    @classmethod
    def _liwan_integration_holds(cls, scope, key, sites):
        """A website's key holds ``scope`` while its site is one of ``sites`` (``_liwan_integration_sites``); a secret key
        holds the scopes it was given at create."""
        if key.kind == 'publishable':
            return key.bound_model == SITE_MODEL and key.bound_res_id in sites
        return scope in (key.scopes or [])

    @classmethod
    def _liwan_integration_request(cls, scope, key):
        """Every check on every path, then the decision. Only an accepted request writes (its usage counters)."""
        httprequest = request.httprequest
        definition = request.env['liwan.integration.registry']._liwan_key_scope_map().get(scope)
        origin = httprequest.headers.get('Origin') or ''
        publishable = key.kind == 'publishable'
        origin_allowed = origin in (key.allowed_origins or [])
        holds_scope = cls._liwan_integration_holds(scope, key, cls._liwan_integration_sites(scope, key))
        write = httprequest.method not in READ_METHODS
        is_open = cls._liwan_integration_open(definition, write=write)
        sites_open = cls._liwan_integration_sites_open(definition)
        bound = cls._liwan_integration_bound(key)
        # Read on every path, as the other inputs are. Through the guard a publishable key's client must be known.
        client = client_address()
        client_known = bool(client) or not through_guard()
        if not (
            key and key.active and holds_scope and (origin_allowed or not publishable) and is_open and bound
            and ((sites_open and client_known) or not publishable)
        ):
            log_outcome(key.id, REFUSED)
            return REFUSAL
        # The counters commit at once, so a replay of this request (Odoo's retry runs this method again) must not
        # write them again: it reuses the first result.
        wait, visitor = once_per_request(USE_SLOT, key.id, lambda: cls._liwan_integration_count(key, client, write=write))
        if wait:
            log_outcome(key.id, RATE_LIMITED)
            return IntegrationAuth(
                RATE_LIMITED, key.id, key.company_id.id, origin if publishable else '', retry_after=wait,
            )
        log_outcome(key.id, OK)
        return IntegrationAuth(
            OK, key.id, key.company_id.id, origin if publishable else '', visitor=visitor,
            customer_id=key.customer_id.id or 0, scope=scope, site_id=key.bound_res_id if publishable else 0,
        )

    @classmethod
    def _liwan_integration_count(cls, key, client, *, write):
        """Write the counters of an accepted request and return ``(wait, visitor)``: the seconds to wait when it is over a
        limit, else 0, and the ``VisitorCount`` of a website's visitor.

        A secret key is charged. A website's write only has its visitor counted: the route judges that count and charges
        the key after its human check (``controllers/site_guard.py``). A website's read is judged here, the visitor before
        the key, so a visitor over its limit does not spend the reads of the others.
        """
        now = fields.Datetime.now()
        publishable = key.kind == 'publishable'
        site = request.env[SITE_MODEL].browse(key.bound_res_id if publishable else None)
        reads = publishable and not write
        budget = READ_BUDGET if reads else site_write_budget(key, site)
        wait, visitor = key._liwan_record_use(
            now, budget=budget, charge=not publishable, client_ip=client if publishable else None,
        )
        if reads:
            wait = visitor_wait(key, visitor, budget, now) or key._liwan_charge_request(budget.name, budget.key_limit, now)
        return wait, visitor

    @classmethod
    def _liwan_integration_preflight(cls, scope, *, write):
        """A CORS preflight carries no key: it is answered for an origin allowlisted on the active publishable key of an
        open website with a component of the route's scope switched on, whose owning feature is open, and refused
        otherwise."""
        env = request.env
        origin = request.httprequest.headers.get('Origin') or ''
        definition = env['liwan.integration.registry']._liwan_key_scope_map().get(scope)
        # Every check runs, on every path, whatever an earlier one found; a tenant with no publishable key runs the
        # binding probe once against the key model, as an unknown key does.
        is_open = cls._liwan_integration_open(definition, write=write)
        sites_open = cls._liwan_integration_sites_open(definition)
        keys = env[KEY_MODEL].search_fetch([('kind', '=', 'publishable')], DECISION_FIELDS)
        sites = cls._liwan_integration_sites(scope, keys)
        verdicts = [
            (cls._liwan_integration_holds(scope, key, sites) and origin in (key.allowed_origins or []), cls._liwan_integration_bound(key))
            for key in keys
        ] or [(False, cls._liwan_integration_bound(env[KEY_MODEL]))]
        if not (is_open and sites_open and any(allowed and bound for allowed, bound in verdicts)):
            log_outcome(0, REFUSED)
            return REFUSAL
        log_outcome(0, PREFLIGHT)
        return IntegrationAuth(PREFLIGHT, origin=origin)
