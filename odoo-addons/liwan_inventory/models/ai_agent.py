# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Inventory agent of the LiwanOS AI and its tools: read tools over existing liwan_inventory routes, each with the
capability its route already checks. A field that is sensitive is listed in ``sensitive_fields`` and never appears in a
result summary; the stock carries no cost. The registries belong to liwan_api, so the application declares its agent
without depending on liwan_ai, which offers and runs the tools when it is installed."""
from odoo import api, models

from .access_service import STOCK_READ
from odoo.addons.liwan_api.models.ai_tool_registry import PAGE_SCHEMA, read_tool

OWNER = 'liwan_inventory'
FEATURE = 'inventory.enabled'

INVENTORY_AGENT = {
    'key': 'inventory',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل المخزون',
    'name_en': 'Inventory agent',
    'description_ar': 'المخزون والكميات في المستودعات',
    'description_en': 'The stock on hand in the warehouses',
    'instructions_ar': 'أنت وكيل المخزون. اقرأ الكميات بالأدوات واعرضها كما أعادها النظام.',
    'instructions_en': 'You are the Inventory agent. Read the stock with your tools and show it as the system returned it.',
    'pages': ['inventory'],
    'sensitive_fields': [],
}

INVENTORY_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'inventory.list_stock', STOCK_READ,
        ('يعرض كميات المخزون الحالية', 'List the stock on hand'),
        '/api/v1/inventory/stock',
        {'limit': PAGE_SCHEMA},
        {'limit': '$limit'},
        ['items[].product.name', 'items[].location.name', 'items[].quantity', 'items[].available', 'total'],
    ),
)


class LiwanInventoryAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), INVENTORY_AGENT)


class LiwanInventoryAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + INVENTORY_AI_TOOLS
