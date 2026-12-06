# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""``Idempotency-Key`` for the routes that create a document or a payment: a retry returns the first answer, nothing is created twice."""
import functools
import hashlib
import json
import re

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError, _pin_current_company

HEADER = 'Idempotency-Key'
KEY = re.compile(r'[A-Za-z0-9_.:-]{8,128}', re.ASCII)


def _request_hash():
    body = json.dumps(request.get_json_data(), sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(body.encode()).hexdigest()


def delivery_forbidden():
    return ApiError(403, 'forbidden', request.env._('You do not have permission to do this'))


def require_delivery_capability(companies, capability):
    service = request.env['liwan.access.service']
    if not companies or any(
        not service._liwan_has_capability(request.env.user, capability, company=company) for company in companies
    ):
        raise delivery_forbidden()


def find_invoice_write_source(find, capability):
    """Keep the normal write lookup; distinguish readable sources lacking the action's grant."""
    try:
        invoices = find()
    except (ApiError, MissingError) as unavailable:
        context = request.env.context
        try:
            # Classify the refusal with the ordinary invoice read scope. Restore the write scope before any mutation.
            _pin_current_company(((('finance.invoices.read',), 'all', 'contextual_read'),))
            try:
                invoices = find()
            except (ApiError, MissingError):
                # An unavailable source keeps the route's original input error.
                raise unavailable from None
            require_delivery_capability(invoices.company_id, capability)
        finally:
            request.update_env(context=context)
        raise
    require_delivery_capability(invoices.company_id, capability)
    return invoices


def delivery_id(payload):
    record_id = payload.get('id') if isinstance(payload, dict) else None
    if type(record_id) is not int or record_id <= 0:
        raise delivery_forbidden()
    return record_id


def created_response(serializer, record):
    try:
        body = serializer(record)
    except (AccessError, MissingError):
        raise delivery_forbidden() from None
    return request.make_json_response(body, status=201)


def _response_text(result):
    return result.get_data(as_text=True) if hasattr(result, 'get_data') else json.dumps(result)


def _checked_body(text, guard, args, kwargs):
    try:
        body = json.loads(text) if text else ''
        if guard is not None:
            guard(body, *args, **kwargs)
    except (AccessError, ApiError, MissingError, ValueError):
        if guard is not None:
            raise delivery_forbidden() from None
        raise
    return body


def idempotent(func=None, *, guard=None):
    """Replay the stored answer of a request that repeats an ``Idempotency-Key``.

    The route declares its capability gate outside this decorator. Branch writes also declare a
    read-only guard for their result and source records on first delivery and matched replay.
    The key is claimed before the route runs and the answer is stored after it, in the route's own
    transaction: a refused or failed request leaves no key, so it can be sent again corrected. The
    same key with another route, user or body is 422 ``idempotency_key_reused``; two requests with
    one key racing each other are 409 ``duplicate_request`` for the loser.
    """
    if func is None:
        return functools.partial(idempotent, guard=guard)

    @functools.wraps(func)
    def wrapper(controller, /, *args, **kwargs):
        key = request.httprequest.headers.get(HEADER)
        if key is None:
            result = func(controller, *args, **kwargs)
            if guard is not None:
                _checked_body(_response_text(result), guard, args, kwargs)
            return result
        if not KEY.fullmatch(key):
            raise ApiError(422, 'invalid', f'{HEADER} must be 8 to 128 letters, digits or _ . : -', field=HEADER)
        Store = request.env['liwan.finance.idempotency']
        Store._liwan_purge()
        digest = _request_hash()
        stored = Store.search([('company_id', '=', request.env.company.id), ('key', '=', key)], limit=1)
        if stored:
            same = (stored.method, stored.path, stored.user_id, stored.request_hash) == (
                request.httprequest.method, request.httprequest.path, request.env.user, digest,
            )
            if not same:
                raise ApiError(422, 'idempotency_key_reused', f'this {HEADER} was used for another request')
            status = stored.status
            body = _checked_body(stored.body, guard, args, kwargs)
            return body if status == 200 else request.make_json_response(body, status=status)
        try:
            with request.env.cr.savepoint():
                claim = Store.create({
                    'company_id': request.env.company.id, 'key': key, 'method': request.httprequest.method,
                    'path': request.httprequest.path, 'user_id': request.env.user.id, 'request_hash': digest,
                })
        except IntegrityError:
            raise ApiError(409, 'duplicate_request', 'a request with this key is being processed') from None
        result = func(controller, *args, **kwargs)
        status = getattr(result, 'status_code', 200)
        text = _response_text(result)
        if guard is not None:
            _checked_body(text, guard, args, kwargs)
        claim.write({'status': status, 'body': text})
        return result
    return wrapper
