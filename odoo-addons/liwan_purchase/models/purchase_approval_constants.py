# Part of Odoo. See LICENSE file for full copyright and licensing details.
KIND = 'purchase_order'
# The reviewer resolver of the process: the company's holders of ``purchase.orders.approve``.
APPROVERS = 'purchase_approvers'
# Context key: the purchase approval service files, withdraws and decides the request, and the engine's decision
# hooks reach the order, only while this token is in the context. The generic Operations actions refuse without it.
APPROVAL_CONTEXT = 'liwan_purchase_approval'
APPROVAL_TOKEN = object()
