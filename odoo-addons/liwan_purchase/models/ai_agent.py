# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Purchasing agent of the LiwanOS AI and its tools: read tools over existing liwan_purchase routes, each with the
capability its route already checks. A field that is sensitive is listed in ``sensitive_fields`` and never appears in a
result summary. The registries belong to liwan_api, so the application declares its agent without depending on
liwan_ai, which offers and runs the tools when it is installed."""
from odoo import api, models

from odoo.addons.liwan_api.models.ai_tool_registry import PAGE_SCHEMA, read_tool

OWNER = 'liwan_purchase'
FEATURE = 'purchase.enabled'

PURCHASE_AGENT = {
    'key': 'purchase',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل المشتريات',
    'name_en': 'Purchasing agent',
    'description_ar': 'سجلات المشتريات',
    'description_en': 'The Purchasing records',
    'instructions_ar': 'أنت وكيل المشتريات. اقرأ السجلات بالأدوات واعرضها كما أعادها النظام.',
    'instructions_en': 'You are the Purchasing agent. Read the records with your tools and show them as the system returned them.',
    'pages': ['purchase'],
    'sensitive_fields': [],
}

PURCHASE_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'purchase.list_records', 'purchase.records.read',
        ('يعرض سجلات المشتريات', 'List the Purchasing records'),
        '/api/v1/purchase/records',
        {'limit': PAGE_SCHEMA},
        {'limit': '$limit'},
        ['items[].id', 'items[].name', 'total'],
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
