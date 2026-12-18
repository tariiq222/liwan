# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Inventory agent of the LiwanOS AI and its tools: read tools over existing liwan_inventory routes, each with the
capability its route already checks. A field that is sensitive is listed in ``sensitive_fields`` and never appears in a
result summary. The registries belong to liwan_api, so the application declares its agent without depending on
liwan_ai, which offers and runs the tools when it is installed."""
from odoo import api, models

from odoo.addons.liwan_api.models.ai_tool_registry import PAGE_SCHEMA, read_tool

OWNER = 'liwan_inventory'
FEATURE = 'inventory.enabled'

INVENTORY_AGENT = {
    'key': 'inventory',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل المخزون',
    'name_en': 'Inventory agent',
    'description_ar': 'سجلات المخزون',
    'description_en': 'The Inventory records',
    'instructions_ar': 'أنت وكيل المخزون. اقرأ السجلات بالأدوات واعرضها كما أعادها النظام.',
    'instructions_en': 'You are the Inventory agent. Read the records with your tools and show them as the system returned them.',
    'pages': ['inventory'],
    'sensitive_fields': [],
}

INVENTORY_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'inventory.list_records', 'inventory.records.read',
        ('يعرض سجلات المخزون', 'List the Inventory records'),
        '/api/v1/inventory/records',
        {'limit': PAGE_SCHEMA},
        {'limit': '$limit'},
        ['items[].id', 'items[].name', 'total'],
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
