# Part of Odoo. See LICENSE file for full copyright and licensing details.
from werkzeug.exceptions import NotFound, TooManyRequests

from odoo.exceptions import UserError


class ReconnectRequired(UserError):
    """The stored grant is refused by the provider or lacks the access a use needs: the administrator must connect the account again."""


class IntegrationRefused(NotFound):
    """The single refusal of an /api/v1/integration/* route (spec section 9).

    Raised by a route or by ``_liwan_require_bound`` when a record is outside the key's binding. It is an
    ``HTTPException`` so ``api_handler`` passes it through (after rolling its savepoint back); the route wrapper
    of ``controllers/integration.py`` answers it with the same 404 as every refused authentication.
    """


class IntegrationRateLimited(TooManyRequests):
    """A key over its per-minute limit, raised by a route that charges a publishable key after its human check.

    Like ``IntegrationRefused`` it passes through ``api_handler``; the route wrapper answers 429 ``rate_limited``
    with ``Retry-After``.
    """

    def __init__(self, retry_after):
        super().__init__()
        self.retry_after = retry_after
