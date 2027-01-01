# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The write guard of the routes a website calls: one order of checks for every application (spec 2027-01-01, section 5.4).

A read route needs nothing from here but ``integration_site``: the auth method has charged the read before the handler
runs. A write route calls ``site_write_guard`` once it has validated the body and before it stores anything.
"""
from odoo import fields
from odoo.http import request

from .human_check import verify_human
from .integration import integration_key
from odoo.addons.liwan_integrations_sa.models.constants import SITE_MODEL
from odoo.addons.liwan_integrations_sa.models.errors import (
    IntegrationRateLimited,
    IntegrationRefused,
)
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    CHARGE_SLOT,
    RATE_LIMITED,
    log_outcome,
    once_per_request,
    site_write_budget,
    visitor_wait,
)


def integration_site():
    """The website of this request's key, in the environment of the key's company; the single refusal for a secret key."""
    site_id = request.env.context[AUTH_CONTEXT].site_id
    if not site_id:
        raise IntegrationRefused()
    return integration_key().env[SITE_MODEL].browse(site_id)


def site_write_guard(token):
    """Let a website's write through, or stop it: the visitor, then the human check of ``token``, then the key.

    429 when the visitor is over the site's limit, or when the visitors that share one count (no row of their own is left
    in the minute) are over the key's: both before the human check, so the calls to Cloudflare stay bounded. 422
    ``human_check`` when the check fails. 429 when the key is over its limit, which only a write that passed the check
    spends, once per request. A secret key is charged by the auth method and has no site: guarding one is a programming
    error.
    """
    auth = request.env.context[AUTH_CONTEXT]
    if not auth.site_id:
        msg = 'only the key of a website is guarded'
        raise TypeError(msg)
    key, site = integration_key(), integration_site()
    _stop_over_limit(key, visitor_wait(key, auth.visitor, site_write_budget(key, site), fields.Datetime.now()))
    verify_human(key, token, site.human_check_connection_id)
    _stop_over_limit(key, once_per_request(CHARGE_SLOT, key.id, key._liwan_charge_request))


def _stop_over_limit(key, wait):
    if wait:
        log_outcome(key.id, RATE_LIMITED)
        raise IntegrationRateLimited(wait)
