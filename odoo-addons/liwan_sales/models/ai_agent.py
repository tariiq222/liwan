# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Sales agent of the LiwanOS AI and its tools: read tools over existing liwan_sales routes, each with the
capability its route already checks. A field that is sensitive is listed in ``sensitive_fields`` and never appears in a
result summary. The registries belong to liwan_api, so Sales declares its agent without depending on liwan_ai, which offers
and runs the tools when it is installed."""
from odoo import api, models

from odoo.addons.liwan_api.models.ai_tool_registry import (
    DATE_SCHEMA,
    PAGE_SCHEMA,
    read_tool,
)
from odoo.addons.liwan_sales.models.reports_service import DIMENSIONS
from odoo.addons.liwan_sales.serializers.reports import PERIODS

OWNER = 'liwan_sales'
FEATURE = 'sales.enabled'


SALES_AGENT = {
    'key': 'sales',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل المبيعات',
    'name_en': 'Sales agent',
    'description_ar': 'عروض الأسعار والطلبات',
    'description_en': 'The quotations and orders',
    'instructions_ar': (
        'أنت وكيل المبيعات. اقرأ عروض الأسعار والطلبات بالأدوات واعرضها كما أعادها النظام. '
        'لمقارنة فترتين استدعِ أداة الملخص مرة لكل فترة واعرض الرقمين كما أعادهما النظام، ولا تحسب فرقًا أو نسبة مئوية.'
    ),
    'instructions_en': (
        'You are the Sales agent. Read the quotations and orders with your tools and show them as the system returned them. '
        'To compare two periods, call the summary tool once per period and show both figures as returned; never compute a difference or percentage.'
    ),
    'pages': ['sales'],
    'sensitive_fields': [],
}

SALES_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'sales.list_orders', 'sales.read',
        ('يعرض عروض الأسعار والطلبات', 'List the quotations and orders'),
        '/api/v1/sales/orders',
        {'limit': PAGE_SCHEMA},
        {'limit': '$limit'},
        ['items[].id', 'items[].number', 'items[].state', 'total'],
    ),
    read_tool(
        OWNER, FEATURE, 'sales.get_sales_summary', 'sales.reports.read',
        (
            'يعرض ملخص المبيعات: عدد الطلبات والمبالغ قبل الضريبة والإجمالية للطلبات المؤكدة وعروض الأسعار والملغاة في فترة',
            'Show the sales summary: order counts, untaxed and total amounts for confirmed orders, quotations and cancelled ones in a period',
        ),
        '/api/v1/sales/reports/summary',
        {'date_from': DATE_SCHEMA, 'date_to': DATE_SCHEMA},
        {'date_from': '$date_from', 'date_to': '$date_to'},
        [
            'currency.name', 'currency.symbol',
            'confirmed.orders', 'confirmed.amount_untaxed', 'confirmed.amount_total',
            'quotations.orders', 'quotations.amount_untaxed', 'quotations.amount_total',
            'cancelled.orders', 'cancelled.amount_untaxed', 'cancelled.amount_total',
        ],
    ),
    read_tool(
        OWNER, FEATURE, 'sales.get_sales_breakdown', 'sales.reports.read',
        (
            'يعرض تفصيل المبيعات مجمّعًا حسب الفترة أو مندوب المبيعات أو العميل أو المنتج',
            'Show the sales breakdown grouped by period, salesperson, customer or product',
        ),
        '/api/v1/sales/reports/breakdown',
        {
            'by': {'type': 'string', 'enum': list(DIMENSIONS)},
            'period': {'type': 'string', 'enum': list(PERIODS)},
            'date_from': DATE_SCHEMA,
            'date_to': DATE_SCHEMA,
            'limit': PAGE_SCHEMA,
        },
        {'by': '$by', 'period': '$period', 'date_from': '$date_from', 'date_to': '$date_to', 'limit': '$limit'},
        [
            'by', 'period', 'currency.name', 'currency.symbol',
            'items[].label', 'items[].orders', 'items[].quantity',
            'items[].amount_untaxed', 'items[].amount_total', 'total',
        ],
        required=('by',),
    ),
)


class LiwanSalesAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), SALES_AGENT)


class LiwanSalesAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + SALES_AI_TOOLS
