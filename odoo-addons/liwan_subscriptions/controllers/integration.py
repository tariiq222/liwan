# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The machine routes of Subscriptions under /api/v1/integration/ (spec section 10, owner decision F).

They authenticate by integration key alone (``integration_route``): the guard of ``liwan_integrations_sa`` has already
checked the key, its scope and the feature, and answers every refusal with its single 404. The handlers run as the
machine identity inside the key's company, with only the ACL rows ``security/ir.model.access.csv`` gives its group, and
use no elevation. The write-backs and the pull are written by ``models/subscription_integration.py``.
"""
import math
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from odoo import fields, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError, requires_feature
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused
from odoo.addons.liwan_subscriptions.models.subscription import DELIVERY_STATES
from odoo.addons.liwan_subscriptions.serializers.snapshot import dump_snapshot

MODEL = 'liwan.subscription'
BASE = '/api/v1/integration/subscriptions'
ITEM = f'{BASE}/<int:subscription_id>'
FEATURE = 'subscriptions.enabled'
SCOPE_READ = 'subscriptions.read'
SCOPE_DELIVERY = 'subscriptions.delivery.write'
SCOPE_USAGE = 'subscriptions.usage.write'

# The limits of the zod schemas (``SUBSCRIPTION_LIMITS``): keep them equal.
REASON_MAX = 500
PULL_PAGE_MAX = 200
PULL_PAGE_DEFAULT = 100
# A report dated further ahead than this is a wrong clock on the caller's side, never a later truth.
CLOCK_SKEW = timedelta(seconds=300)
# ``z.iso.datetime()``: a UTC instant written with ``Z``, seconds required, any number of fraction digits (dropped).
UTC_TIMESTAMP = re.compile(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?Z$')
DIGITS = re.compile(r'^\d+$')


def _refuse(field, message):
    raise ApiError(422, 'invalid', message, field=field)


def _text(value, field, message):
    """``value`` when it is text the database can store (no NUL, no lone surrogate), else 422 on ``field``."""
    if not isinstance(value, str) or '\x00' in value or any('\ud800' <= char <= '\udfff' for char in value):
        _refuse(field, message)
    return value


def _refuse_unknown(payload, allowed):
    unknown = sorted(set(payload) - set(allowed))
    if unknown:
        _refuse(unknown[0], f'field {unknown[0]!r} is not accepted')


def _timestamp(value, field):
    """A UTC ``Z`` timestamp as the naive UTC datetime Odoo stores."""
    match = UTC_TIMESTAMP.match(value) if isinstance(value, str) else None
    if not match:
        _refuse(field, f'{field} must be a UTC timestamp such as 2030-01-15T10:30:00Z')
    try:
        # To the second, as Odoo stores a datetime: two reports of one second are one instant.
        return datetime.strptime(match.group(1), '%Y-%m-%dT%H:%M:%S')
    except ValueError:
        _refuse(field, f'{field} must be a UTC timestamp such as 2030-01-15T10:30:00Z')


def _reported_at(payload):
    if 'reported_at' not in payload:
        _refuse('reported_at', 'reported_at is required')
    reported_at = _timestamp(payload['reported_at'], 'reported_at')
    if reported_at - fields.Datetime.now() > CLOCK_SKEW:
        _refuse('reported_at', 'reported_at is too far ahead of the server clock')
    return reported_at


def _https_url(value, field):
    message = f'{field} must be an https URL'
    if not _text(value, field, message).isprintable() or ' ' in value:
        _refuse(field, message)
    try:
        parts = urlsplit(value)
    except ValueError:
        _refuse(field, message)
    if parts.scheme != 'https' or not parts.hostname:
        _refuse(field, message)
    return value


def _number(value, field):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
        _refuse(field, f'{field} must be a number of at least 0')
    return value


def parse_delivery(payload):
    """``(state, reported_at, reason, workspace_url)`` of a delivery write."""
    _refuse_unknown(payload, ('state', 'reason', 'workspace_url', 'reported_at'))
    if payload.get('state') not in DELIVERY_STATES:
        _refuse('state', f'state must be one of {DELIVERY_STATES}')
    reason = payload.get('reason')
    if 'reason' in payload:
        message = f'reason must be text of at most {REASON_MAX} characters'
        if len(_text(reason, 'reason', message)) > REASON_MAX:
            _refuse('reason', message)
    workspace_url = payload.get('workspace_url')
    if 'workspace_url' in payload:
        workspace_url = _https_url(workspace_url, 'workspace_url')
    return payload['state'], _reported_at(payload), reason, workspace_url


def parse_usage(payload):
    """``(lines, reported_at)`` of a usage write; each line is ``{'product_code', 'used'}`` and a ``limit`` when sent."""
    _refuse_unknown(payload, ('lines', 'reported_at'))
    items = payload.get('lines')
    if not isinstance(items, list):
        _refuse('lines', 'lines must be a list')
    lines = []
    for item in items:
        if not isinstance(item, dict):
            _refuse('lines', 'a line must be an object')
        _refuse_unknown(item, ('product_code', 'used', 'limit'))
        code = _text(item.get('product_code'), 'lines', 'product_code must be text')
        if not code:
            _refuse('lines', 'product_code must be text')
        if 'used' not in item:
            _refuse('lines', 'used is required')
        line = {'product_code': code, 'used': _number(item['used'], 'lines')}
        if 'limit' in item:
            line['limit'] = _number(item['limit'], 'lines')
        lines.append(line)
    return lines, _reported_at(payload)


def parse_pull(args):
    """``(updated_since, after_id, limit)`` of the keyset pull; the query is strict like the zod schema."""
    _refuse_unknown(args, ('updated_since', 'after_id', 'limit'))
    if 'updated_since' not in args:
        _refuse('updated_since', 'updated_since is required')
    updated_since = _timestamp(args['updated_since'], 'updated_since')
    after_id = args.get('after_id', '0')
    if not DIGITS.match(after_id):
        _refuse('after_id', 'after_id must be an integer of at least 0')
    limit = args.get('limit', str(PULL_PAGE_DEFAULT))
    if not DIGITS.match(limit) or not 1 <= int(limit) <= PULL_PAGE_MAX:
        _refuse('limit', f'limit must be an integer from 1 to {PULL_PAGE_MAX}')
    return updated_since, int(after_id), int(limit)


def _refuse_bound_key():
    """The subscriptions scopes take no bound record: a key that carries one is outside what these routes serve. Judged
    before the body or the query is read, so such a key learns nothing from it."""
    if integration_key().bound_model:
        raise IntegrationRefused()


def _subscription(subscription_id):
    """The subscription of this company the key writes, or the single refusal."""
    subscription = request.env[MODEL].search([('id', '=', subscription_id)], limit=1)
    if not subscription:
        raise IntegrationRefused()
    return subscription


class SubscriptionsIntegrationController(http.Controller):

    @integration_route(f'{ITEM}/delivery', scope=SCOPE_DELIVERY, methods=['PUT'])
    @requires_feature(FEATURE, operation='write')
    def write_delivery(self, subscription_id, **payload):
        _refuse_bound_key()
        state, reported_at, reason, workspace_url = parse_delivery(payload)
        return _subscription(subscription_id)._liwan_apply_delivery(
            state, reported_at, reason=reason, workspace_url=workspace_url,
        )

    @integration_route(f'{ITEM}/usage', scope=SCOPE_USAGE, methods=['PUT'])
    @requires_feature(FEATURE, operation='write')
    def write_usage(self, subscription_id, **payload):
        _refuse_bound_key()
        lines, reported_at = parse_usage(payload)
        return _subscription(subscription_id)._liwan_apply_usage(lines, reported_at)

    @integration_route(BASE, scope=SCOPE_READ, methods=['GET'])
    @requires_feature(FEATURE, operation='read')
    def pull_subscriptions(self, **_):
        _refuse_bound_key()
        updated_since, after_id, limit = parse_pull(request.httprequest.args)
        found, total = request.env[MODEL]._liwan_pull_snapshots(updated_since, after_id, limit)
        return {'items': [dump_snapshot(subscription) for subscription in found], 'total': total}
