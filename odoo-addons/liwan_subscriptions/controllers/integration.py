# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The machine routes of Subscriptions under /api/v1/integration/ (spec section 10, owner decision F).

They authenticate by integration key alone (``integration_route``): the guard of ``liwan_integrations_sa`` has already
checked the key, its scope and the feature, and answers every refusal with its single 404. The handlers run as the
machine identity inside the key's company, with only the ACL rows ``security/ir.model.access.csv`` gives its group, and
use no elevation. The write-backs and the pull are written by ``models/subscription_integration.py``.
"""
import math
from datetime import timedelta
from urllib.parse import urlsplit

from odoo import fields, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError, requires_feature
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_integrations_sa.controllers.integration import integration_route
from odoo.addons.liwan_integrations_sa.controllers.pull import (
    parse_pull_query,
    parse_utc_timestamp,
    refuse_bound_key,
    refuse_unknown_fields,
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
SCOPE_FOUNDING = 'subscriptions.founding.execute'

# The limit of the zod schemas (``SUBSCRIPTION_LIMITS``): keep them equal.
REASON_MAX = 500
# A report dated further ahead than this is a wrong clock on the caller's side, never a later truth.
CLOCK_SKEW = timedelta(seconds=300)


def _refuse(field, message):
    raise ApiError(422, 'invalid', message, field=field)


def _text(value, field, message):
    """``value`` when it is text the database can store (no NUL, no lone surrogate), else 422 on ``field``."""
    if not isinstance(value, str) or '\x00' in value or any('\ud800' <= char <= '\udfff' for char in value):
        _refuse(field, message)
    return value


def _reported_at(payload):
    if 'reported_at' not in payload:
        _refuse('reported_at', 'reported_at is required')
    reported_at = parse_utc_timestamp(payload['reported_at'], 'reported_at')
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
    refuse_unknown_fields(payload, ('state', 'reason', 'workspace_url', 'reported_at'))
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
    refuse_unknown_fields(payload, ('lines', 'reported_at'))
    items = payload.get('lines')
    if not isinstance(items, list):
        _refuse('lines', 'lines must be a list')
    lines = []
    for item in items:
        if not isinstance(item, dict):
            _refuse('lines', 'a line must be an object')
        refuse_unknown_fields(item, ('product_code', 'used', 'limit'))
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


def _subscription(subscription_id):
    """The subscription of this company the request names, or the single refusal."""
    subscription = request.env[MODEL].search([('id', '=', subscription_id)], limit=1)
    if not subscription:
        raise IntegrationRefused()
    return subscription


class SubscriptionsIntegrationController(http.Controller):

    @integration_route(f'{ITEM}/founding-execution', scope=SCOPE_FOUNDING, methods=['POST'])
    @requires_feature(FEATURE, operation='write')
    def write_founding_execution(self, subscription_id, **payload):
        refuse_bound_key()
        try:
            answer = _subscription(subscription_id)._liwan_founding_execution(payload)
        except ValueError as error:
            raise ApiError(422, 'invalid', 'invalid founding execution request') from error
        return request.make_json_response(answer, headers=[('Cache-Control', 'no-store')])

    @integration_route(f'{ITEM}/founding-retry-eligibility', scope=SCOPE_READ, methods=['GET'])
    @requires_feature(FEATURE, operation='read')
    def read_founding_retry_eligibility(self, subscription_id, **_):
        refuse_bound_key()
        subscription = _subscription(subscription_id)
        decision = subscription._liwan_founding_retry_eligibility()
        return request.make_json_response({
            'subscription_id': subscription.id, 'revision': subscription.revision,
            'allowed': decision['allowed'], 'reason': decision['reason'],
            'checked_at': iso(decision['checked_at']), 'retry_before': iso(decision['retry_before']),
        }, headers=[('Cache-Control', 'no-store')])

    @integration_route(f'{ITEM}/delivery', scope=SCOPE_DELIVERY, methods=['PUT'])
    @requires_feature(FEATURE, operation='write')
    def write_delivery(self, subscription_id, **payload):
        refuse_bound_key()
        state, reported_at, reason, workspace_url = parse_delivery(payload)
        return _subscription(subscription_id)._liwan_apply_delivery(
            state, reported_at, reason=reason, workspace_url=workspace_url,
        )

    @integration_route(f'{ITEM}/usage', scope=SCOPE_USAGE, methods=['PUT'])
    @requires_feature(FEATURE, operation='write')
    def write_usage(self, subscription_id, **payload):
        refuse_bound_key()
        lines, reported_at = parse_usage(payload)
        return _subscription(subscription_id)._liwan_apply_usage(lines, reported_at)

    @integration_route(f'{ITEM}/logo', scope=SCOPE_READ, methods=['GET'])
    @requires_feature(FEATURE, operation='read')
    def read_logo(self, subscription_id, **_):
        refuse_bound_key()
        logo = _subscription(subscription_id)._liwan_logo()
        if not logo:
            raise IntegrationRefused()
        content_type, content = logo
        return request.make_response(content, headers=[
            ('Content-Type', content_type), ('Content-Length', len(content)),
            ('X-Content-Type-Options', 'nosniff'), ('Cache-Control', 'no-store'),
        ])

    @integration_route(BASE, scope=SCOPE_READ, methods=['GET'])
    @requires_feature(FEATURE, operation='read')
    def pull_subscriptions(self, **_):
        refuse_bound_key()
        updated_since, after_id, limit = parse_pull_query(request.httprequest.args)
        found, total = request.env[MODEL]._liwan_pull_snapshots(updated_since, after_id, limit)
        return {'items': [dump_snapshot(subscription) for subscription in found], 'total': total}
