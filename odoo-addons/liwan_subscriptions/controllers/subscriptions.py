# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    get_visible_record,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_subscriptions.models.access_service import (
    ACTIVATE,
    END,
    MANAGE,
    READ,
)
from odoo.addons.liwan_subscriptions.serializers.parsing import (
    parse_create,
    parse_cycle,
    parse_edit,
    parse_founding_end,
    parse_reason,
    parse_set_lines,
    parse_settle,
)
from odoo.addons.liwan_subscriptions.serializers.subscription import (
    dump_log_row,
    dump_subscription,
    dump_subscriptions,
    parse_filters,
)

MODEL = 'liwan.subscription'
BASE = '/api/v1/subscriptions'
ITEM = f'{BASE}/<int:subscription_id>'
FEATURE = 'subscriptions.enabled'


def _subscription(subscription_id):
    return get_visible_record(MODEL, subscription_id)


class SubscriptionsController(http.Controller):

    @http.route(BASE, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(READ)
    def list_subscriptions(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = parse_filters(args)
        Subscription = request.env[MODEL]
        found = Subscription.search(domain, limit=limit, offset=offset)
        return {'items': dump_subscriptions(found), 'total': Subscription.search_count(domain)}

    @http.route(ITEM, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(READ)
    def get_subscription(self, subscription_id, **_):
        return dump_subscription(_subscription(subscription_id))

    @http.route(f'{ITEM}/log', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(READ)
    def read_log(self, subscription_id, **_):
        limit, offset = parse_page(request.httprequest.args)
        subscription = _subscription(subscription_id)
        Log = request.env['liwan.subscription.log']
        domain = [('subscription_id', '=', subscription.id)]
        rows = Log.search(domain, order='id desc', limit=limit, offset=offset)
        return {'items': [dump_log_row(row) for row in rows], 'total': Log.search_count(domain)}

    @http.route(BASE, type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def create_subscription(self, **payload):
        return dump_subscription(request.env[MODEL]._liwan_create_subscription(parse_create(payload)))

    @http.route(ITEM, type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def edit_subscription(self, subscription_id, **payload):
        values, reason = parse_edit(payload)
        return dump_subscription(_subscription(subscription_id)._liwan_edit(values, reason))

    @http.route(f'{ITEM}/lines', type='json2', auth='user', methods=['PUT'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def set_lines(self, subscription_id, **payload):
        lines, reason, revision, reviewed = parse_set_lines(payload)
        return dump_subscription(_subscription(subscription_id)._liwan_set_lines(
            lines, reason, expected_revision=revision, expected_lines=reviewed,
        ))

    @http.route(f'{ITEM}/cycle', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def change_cycle(self, subscription_id, **payload):
        cycle, prices, reason = parse_cycle(payload)
        return dump_subscription(_subscription(subscription_id)._liwan_change_cycle(cycle, prices, reason))

    @http.route(f'{ITEM}/founding-end', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def set_founding_end(self, subscription_id, **payload):
        new_date, reason = parse_founding_end(payload)
        return dump_subscription(_subscription(subscription_id)._liwan_set_founding_end(new_date, reason))

    @http.route(f'{ITEM}/renewal/stop', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def stop_renewal(self, subscription_id, **payload):
        return dump_subscription(_subscription(subscription_id)._liwan_stop_renewal(parse_reason(payload)))

    @http.route(f'{ITEM}/renewal/resume', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def resume_renewal(self, subscription_id, **payload):
        return dump_subscription(_subscription(subscription_id)._liwan_resume_renewal(parse_reason(payload)))

    @http.route(f'{ITEM}/activate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(ACTIVATE)
    def activate(self, subscription_id, **payload):
        start, end, reason = parse_settle(payload)
        return dump_subscription(_subscription(subscription_id)._liwan_manual_settle(reason, 'activate', start, end))

    @http.route(f'{ITEM}/cover', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(ACTIVATE)
    def cover(self, subscription_id, **payload):
        start, end, reason = parse_settle(payload)
        return dump_subscription(_subscription(subscription_id)._liwan_manual_settle(reason, 'cover', start, end))

    @http.route(f'{ITEM}/end', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(END)
    def end(self, subscription_id, **payload):
        return dump_subscription(_subscription(subscription_id)._liwan_end(parse_reason(payload)))
