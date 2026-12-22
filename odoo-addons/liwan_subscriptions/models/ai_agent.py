# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Subscriptions agent of the LiwanOS AI and its tools: read tools over existing liwan_subscriptions routes, each with the
capability its route already checks. A field that is sensitive is listed in ``sensitive_fields`` and never appears in a
result summary. The registries belong to liwan_api, so the application declares its agent without depending on
liwan_ai, which offers and runs the tools when it is installed."""
from odoo import api, models

from .access_service import READ
from odoo.addons.liwan_api.models.ai_tool_registry import PAGE_SCHEMA, read_tool

OWNER = 'liwan_subscriptions'
FEATURE = 'subscriptions.enabled'

SUBSCRIPTIONS_AGENT = {
    'key': 'subscriptions',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل الاشتراكات',
    'name_en': 'Subscriptions agent',
    'description_ar': 'اشتراكات العملاء وحالتها',
    'description_en': 'The customers\' subscriptions and their state',
    'instructions_ar': 'أنت وكيل الاشتراكات. اقرأ الاشتراكات بالأدوات واعرضها كما أعادها النظام.',
    'instructions_en': 'You are the Subscriptions agent. Read the subscriptions with your tools and show them as the system returned them.',
    'pages': ['subscriptions'],
    'sensitive_fields': [],
}

SUBSCRIPTIONS_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'subscriptions.list_subscriptions', READ,
        ('يعرض اشتراكات العملاء', 'List the customers\' subscriptions'),
        '/api/v1/subscriptions',
        {'limit': PAGE_SCHEMA},
        {'limit': '$limit'},
        ['items[].id', 'items[].reference', 'items[].status', 'total'],
    ),
)


class LiwanSubscriptionsAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), SUBSCRIPTIONS_AGENT)


class LiwanSubscriptionsAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + SUBSCRIPTIONS_AI_TOOLS
