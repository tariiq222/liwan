# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The finance (read only) agent of the LiwanOS AI and its tools: read tools over existing liwan_finance routes, each with the
capability its route already checks. Fields that are sensitive never appear in a result summary. The registries belong to
liwan_api, so Finance declares its agent without depending on liwan_ai, which offers and runs the tools when it is installed."""
from odoo import api, models

from odoo.addons.liwan_api.models.ai_tool_registry import (
    DATE_SCHEMA,
    PAGE_SCHEMA,
    QUERY_SCHEMA,
    read_tool,
)
from odoo.addons.liwan_finance.models.account_payment_cheque import CHEQUE_STATES
from odoo.addons.liwan_finance.models.finance_settings import CHOICE_KEYS, MODULE_KEYS
from odoo.addons.liwan_finance.models.statement_report import AGED_BUCKET_NAMES

OWNER = 'liwan_finance'
FEATURE = 'finance.enabled'
INVOICE_MOVE_TYPES = ['out_invoice', 'out_refund', 'in_invoice', 'in_refund']


FINANCE_AGENT = {
    'key': 'finance',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل المالية',
    'name_en': 'Finance agent',
    'description_ar': 'الفواتير والدفعات ومبالغها المستحقة، للقراءة فقط',
    'description_en': 'Invoices, payments and amounts due, read only',
    'instructions_ar': (
        'أنت وكيل المالية وتقرأ فقط. اعرض المبالغ والعملات كما أعادها النظام دون جمع أو حساب، واذكر الفترة التي قرأتها. '
        'لمقارنة فترتين استدعِ أداة الملخص مرة لكل فترة واعرض الرقمين كما أعادهما النظام، ولا تحسب فرقًا أو نسبة مئوية.'
    ),
    'instructions_en': (
        'You are the finance agent and you only read. Show amounts and currencies exactly as the system returned them, without adding or computing, and state the period you read. '
        'To compare two periods, call the summary tool once per period and show both figures as returned; never compute a difference or percentage.'
    ),
    'pages': ['finance'],
    'sensitive_fields': ['partner_bank_id'],
}


FINANCE_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'finance.list_invoices', 'finance.invoices.read',
        ('يعرض الفواتير مع حالتها ومبالغها والمتبقي منها', 'List invoices with state, amounts and amount due'),
        '/api/v1/finance/invoices',
        {'move_type': {'type': 'string', 'enum': INVOICE_MOVE_TYPES}, 'state': {'type': 'string', 'enum': ['draft', 'posted', 'cancel']}, 'date_from': DATE_SCHEMA, 'date_to': DATE_SCHEMA, 'q': QUERY_SCHEMA, 'limit': PAGE_SCHEMA},
        {'move_type': '$move_type', 'state': '$state', 'date_from': '$date_from', 'date_to': '$date_to', 'q': '$q', 'limit': '$limit'},
        ['items[].id', 'items[].name', 'items[].move_type', 'items[].state', 'items[].payment_state', 'items[].partner.name', 'items[].invoice_date', 'items[].invoice_date_due', 'items[].currency', 'items[].amount_total', 'items[].amount_residual', 'total'],
    ),
    read_tool(
        OWNER, FEATURE, 'finance.list_payments', 'finance.payments.read',
        ('يعرض الدفعات الواردة والصادرة مع مبالغها', 'List incoming and outgoing payments with their amounts'),
        '/api/v1/finance/payments',
        {'payment_type': {'type': 'string', 'enum': ['inbound', 'outbound']}, 'date_from': DATE_SCHEMA, 'date_to': DATE_SCHEMA, 'q': QUERY_SCHEMA, 'limit': PAGE_SCHEMA},
        {'payment_type': '$payment_type', 'date_from': '$date_from', 'date_to': '$date_to', 'q': '$q', 'limit': '$limit'},
        ['items[].id', 'items[].name', 'items[].payment_type', 'items[].state', 'items[].partner.name', 'items[].date', 'items[].currency', 'items[].amount', 'total'],
    ),
    read_tool(
        OWNER, FEATURE, 'finance.list_cheques', 'finance.payments.read',
        ('يعرض الشيكات الواردة والصادرة وحالة تسويتها', 'List incoming and outgoing cheques and their clearing status'),
        '/api/v1/finance/cheques',
        {'cheque_status': {'type': 'string', 'enum': list(CHEQUE_STATES)}, 'date_from': DATE_SCHEMA, 'date_to': DATE_SCHEMA, 'limit': PAGE_SCHEMA},
        {'cheque_status': '$cheque_status', 'date_from': '$date_from', 'date_to': '$date_to', 'limit': '$limit'},
        ['items[].id', 'items[].payment_type', 'items[].cheque_status', 'items[].date', 'items[].maturity_date',
         'items[].currency', 'items[].amount', 'total'],
    ),
    read_tool(
        OWNER, FEATURE, 'finance.get_settings', 'finance.setup.read',
        (
            'يعرض أقسام المالية المفعّلة لهذه الشركة وغير المفعّلة وسياسات الفترة المقفلة وإعدادات حد الائتمان واحتساب الشيكات غير المحصّلة وإعادة تقييم العملات ونطاق المطابقة التلقائية للكشوف البنكية والقيود المتكررة',
            'Show Finance sections, locked-period policies, credit limit settings (including whether uncollected customer cheques count), FX revaluation method and reversal policy, the bank auto-match scope, and recurring entry lock behavior',
        ),
        '/api/v1/finance/settings', {}, {},
        [
            *(f'modules.{key}' for key in MODULE_KEYS), *CHOICE_KEYS,
            'credit_limit_mode', 'account_default_credit_limit',
            'approved_invoice_max_age_days', 'policy', 'policy_inherited',
        ],
    ),
    read_tool(
        OWNER, FEATURE, 'finance.list_fx_revaluations', 'finance.currency.read',
        ('يعرض عمليات إعادة تقييم العملات وأرباحها وخسائرها', 'List currency revaluations with gains and losses'),
        '/api/v1/finance/fx-revaluations', {'limit': PAGE_SCHEMA}, {'limit': '$limit'},
        ['items[].id', 'items[].date', 'items[].state', 'items[].gain', 'items[].loss', 'items[].stale', 'total'],
    ),
    read_tool(
        OWNER, FEATURE, 'finance.get_receivables_aging', 'finance.statements.read',
        (
            'يعرض أعمار الذمم المدينة أو الدائنة في تاريخ محدد مجمّعة حسب فترات الاستحقاق ولكل حساب دون تفصيل الأطراف',
            'Show aged receivable or payable balances as of a date, grouped by aging buckets in totals and per account without per-partner rows',
        ),
        '/api/v1/finance/reports/aged-partner-balance',
        {'date_to': DATE_SCHEMA, 'kind': {'type': 'string', 'enum': ['receivable', 'payable']}},
        {'date_to': '$date_to', 'kind': '$kind'},
        [
            'date_to', 'kind', 'currency',
            *(f'totals.{bucket}' for bucket in AGED_BUCKET_NAMES), 'totals.total',
            'accounts[].account.code', 'accounts[].account.name',
            *(f'accounts[].{bucket}' for bucket in AGED_BUCKET_NAMES), 'accounts[].total',
        ],
        required=('date_to',),
    ),
    read_tool(
        OWNER, FEATURE, 'finance.get_invoice_counts', 'finance.invoices.read',
        (
            'يعرض عدد الفواتير الإجمالي وعددها حسب الحالة (مسودة، مرحّلة، ملغاة) مع إمكانية التصفية بالنوع والفترة',
            'Count invoices in total and by state (draft, posted, cancel), optionally filtered by type and period',
        ),
        '/api/v1/finance/invoices/summary',
        {'move_type': {'type': 'string', 'enum': INVOICE_MOVE_TYPES}, 'date_from': DATE_SCHEMA, 'date_to': DATE_SCHEMA},
        {'move_type': '$move_type', 'date_from': '$date_from', 'date_to': '$date_to'},
        ['total', 'draft', 'posted', 'cancel'],
    ),
)


class LiwanFinanceAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), FINANCE_AGENT)


class LiwanFinanceAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + FINANCE_AI_TOOLS
