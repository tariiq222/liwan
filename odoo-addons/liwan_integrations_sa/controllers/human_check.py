# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The human check (Cloudflare Turnstile) a route of a publishable key runs before it charges the key."""
import logging
from urllib.parse import urlsplit

from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.models.client_address import client_address
from odoo.addons.liwan_integrations_sa.models.constants import HUMAN_CHECK_USE
from odoo.addons.liwan_integrations_sa.models.ir_http import once_per_request
from odoo.addons.liwan_integrations_sa.providers import turnstile
from odoo.addons.liwan_integrations_sa.providers.errors import ProviderError

_logger = logging.getLogger(__name__)

# Request slot (``once_per_request``): Odoo replays a whole request after a serialization failure, and a token is
# accepted by Cloudflare once, so a replay reuses the verdict.
HUMAN_CHECK_SLOT = 'liwan_integration_human_check'


def _human_verdict(key, token, connection):
    """Whether Cloudflare accepts ``token`` for a host the key allows.

    Fails closed: no token, no usable Turnstile connection, an unreachable Cloudflare, a refused secret or any
    other failure of the check all fail.
    """
    if not token or not connection:
        return False
    try:
        secret = connection._liwan_access(HUMAN_CHECK_USE).get('secret_key')
    except UserError:
        return False
    if not secret:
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


def verify_human(key, token, connection):
    """422 ``human_check`` unless the check passes on ``connection``; asked once per request, replays included."""
    if not once_per_request(HUMAN_CHECK_SLOT, key.id, lambda: _human_verdict(key, token, connection)):
        raise ApiError(422, 'invalid', 'the human check failed', field='human_check')
