# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What every route under ``/api/v1/public/queue`` shares: no session, a secret in the body, one refusal.

A handler runs in this order: ``api_handler``, ``public_refusals``, ``requires_feature``, the lookup by
``liwan.queue.guest``, ``charge``, then the work inside ``answered``. Where a secret is asked for, the body is judged only
in that work: a refusal of it before the lookup would tell a caller without the secret which features are on.
"""
import functools

from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError, error_response
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# One device's requests a minute on the shared public counter (``liwan.api.public.limit``): it polls every 3 seconds.
DEVICE_COUNTER = 'queue.device'
DEVICE_LIMIT = 120


def public_refusals(func):
    """Answer a closed feature with the 404 of a wrong secret: the caller learns nothing about the tenant's plan.

    A rule refusal of the work itself never gets here: ``answered`` gives it its own status.
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except LiwanAccessRule as error:
            raise MissingError(request.env._('Record does not exist')) from error
    return wrapper


def charge(record, scope, limit):
    """Count this request against the minute budget SCOPE of RECORD; 429 past LIMIT.

    Call it only once the record's own secret opened it, so nobody else can spend the budget.
    """
    if request.env['liwan.api.public.limit']._liwan_count_read(scope, record.id) > limit:
        raise ApiError(429, 'rate_limited', 'too many requests; wait a minute')


def answered(operation):
    """Run a public route's work in its own savepoint and answer its refusal instead of raising it.

    ``api_handler`` rolls the whole request back when a route raises, the charge with it: a holder who keeps asking for
    what is refused would never spend the budget. The work still rolls back as one; a defect still propagates.
    """
    @functools.wraps(operation)
    def wrapper(*args, **kwargs):
        try:
            with request.env.cr.savepoint():
                return operation(*args, **kwargs)
        except (ApiError, LiwanAccessRule) as error:
            return error_response(error.status, error.code, error.message, error.field, error.details)
        except MissingError:
            return error_response(404, 'not_found', request.env._('Record does not exist'))
    return wrapper


def body_token(payload):
    """The token of the request body; anything but text is the empty token, which opens nothing."""
    token = payload.get('token')
    return token if isinstance(token, str) else ''


def open_service(queues, queue_id):
    """The service QUEUE_ID, one of QUEUES, while it issues tickets: 404 when it is none of them, 409 outside its hours."""
    queue = queues.filtered(lambda service: service.id == queue_id)
    if not queue:
        raise ApiError(404, 'not_found', request.env._('This service does not exist.'), field='queue_id')
    if not queue.env['liwan.queue.hours']._liwan_issuing_open(queue):
        raise ApiError(409, 'conflict', request.env._('This service is not issuing tickets now.'), field='queue_id')
    return queue
