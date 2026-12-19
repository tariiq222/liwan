# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Purchasing agent of the LiwanOS AI and its tools: read tools over existing liwan_purchase routes, each with the
capability its route already checks. A field that is sensitive is listed in ``sensitive_fields`` and never appears in a
result summary. The registries belong to liwan_api, so the application declares its agent without depending on
liwan_ai, which offers and runs the tools when it is installed."""
from odoo import api, models

from .access_service import READ
from odoo.addons.liwan_api.models.ai_tool_registry import PAGE_SCHEMA, read_tool

OWNER = 'liwan_purchase'
FEATURE = 'purchase.enabled'

PURCHASE_AGENT = {
    'key': 'purchase',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل المشتريات',
    'name_en': 'Purchasing agent',
    'description_ar': 'أوامر الشراء واستلامها',
    'description_en': 'The purchase orders and their receipt',
    'instructions_ar': 'أنت وكيل المشتريات. اقرأ أوامر الشراء بالأدوات واعرضها كما أعادها النظام.',
    'instructions_en': 'You are the Purchasing agent. Read the purchase orders with your tools and show them as the system returned them.',
    'pages': ['purchase'],
    'sensitive_fields': [],
}

# The list route and its serializer belong to the order service (models/purchase_order.py, serializers/order.py).
PURCHASE_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'purchase.list_orders', READ,
        ('يعرض أوامر الشراء', 'List the purchase orders'),
        '/api/v1/purchase/orders',
        {'limit': PAGE_SCHEMA},
        {'limit': '$limit'},
        ['items[].number', 'items[].vendor.name', 'items[].state', 'items[].amount_total', 'items[].currency.name', 'total'],
    ),
)


class LiwanPurchaseAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), PURCHASE_AGENT)


class LiwanPurchaseAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + PURCHASE_AI_TOOLS
