# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_purchase.controllers.settings import dump_current
from odoo.addons.liwan_purchase.models.access_service import (
    ORDERS_APPROVE,
    ORDERS_MANAGE,
    SETTINGS_MANAGE,
)
from odoo.addons.liwan_purchase.serializers.approval import parse_reject
from odoo.addons.liwan_purchase.serializers.orders import dump_order, parse_action

ORDER = '/api/v1/purchase/orders/<int:order_id>'


def _service():
    return request.env['liwan.purchase.approval.service']


def _detail(order):
    return dump_order(order, request.env.user)


class PurchaseApprovalController(http.Controller):

    @http.route(f'{ORDER}/submit-approval', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(ORDERS_MANAGE)
    def submit_approval(self, order_id, **payload):
        return _detail(_service()._liwan_submit(order_id, parse_action(payload)))

    @http.route(f'{ORDER}/approval/withdraw', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(ORDERS_MANAGE)
    def withdraw_approval(self, order_id, **payload):
        return _detail(_service()._liwan_withdraw(order_id, parse_action(payload)))

    @http.route(f'{ORDER}/approval/approve', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(ORDERS_APPROVE)
    def approve_order(self, order_id, **payload):
        return _detail(_service()._liwan_approve(order_id, parse_action(payload)))

    @http.route(f'{ORDER}/approval/reject', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(ORDERS_APPROVE)
    def reject_order(self, order_id, **payload):
        revision, comment = parse_reject(payload)
        return _detail(_service()._liwan_reject(order_id, revision, comment))

    @http.route('/api/v1/purchase/settings/approval/default-process', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_default_process(self, **payload):
        if payload:
            field = sorted(payload)[0]
            raise ApiError(422, 'invalid', f'field {field!r} is not accepted', field=field)
        request.env['liwan.purchase.settings']._liwan_current()._liwan_create_default_process()
        return dump_current()
