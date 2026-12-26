# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The HR agent and its self-service job profile tool. The registries belong to liwan_api, so HR declares its agent without
depending on liwan_ai, which offers and runs the tools when it is installed."""
from odoo import api, models

from odoo.addons.liwan_api.models.ai_tool_registry import read_tool

OWNER = 'liwan_hr'
FEATURE = 'hr.enabled'

# What the agent says about leave, only while the tenant holds the leave module.
LEAVE_TEXTS = {
    'description_ar': ' والإرشاد إلى صفحة الموارد البشرية للإجازات',
    'description_en': ' and directions to the HR page for leave',
    'instructions_ar': 'وجّه المستخدم إلى صفحة الموارد البشرية لعرض طلبات الإجازة وأرصدتها أو تقديم طلب. ',
    'instructions_en': 'Direct the user to the HR page to view leave requests and balances or to submit a request. ',
}


def hr_agent(*, leave):
    """The HR agent's descriptor; ``leave`` says whether it may send the user to the leave pages."""
    texts = LEAVE_TEXTS if leave else dict.fromkeys(LEAVE_TEXTS, '')
    return {
        'key': 'hr',
        'owner': OWNER,
        'feature_key': FEATURE,
        'name_ar': 'وكيل الموارد البشرية',
        'name_en': 'HR agent',
        'description_ar': f"الملف الوظيفي للمستخدم{texts['description_ar']}",
        'description_en': f"The user's job profile{texts['description_en']}",
        'instructions_ar': (
            'أنت وكيل الموارد البشرية. أجب فقط عن الملف الوظيفي للمستخدم نفسه. '
            f"{texts['instructions_ar']}"
            'لا تتحدث عن رواتب أحد أو بياناته الخاصة.'
        ),
        'instructions_en': (
            "You are the HR agent. Answer only about the user's own job profile. "
            f"{texts['instructions_en']}"
            "Never discuss anyone's pay or private data."
        ),
        'pages': ['hr'],
        'sensitive_fields': ['contract', 'nationality', 'birthday'],
        # Payroll, warnings and medical insurance records never reach a model, whatever tool or source asks.
        'sensitive_capabilities': ['hr.payroll', 'hr.warnings', 'hr.insurance'],
    }


HR_AI_TOOLS = (
    # Leave type names may disclose sensitive information, so leave data stays in HR.
    read_tool(
        OWNER, FEATURE, 'hr.get_my_profile', 'hr.employees.read',
        ('يعرض المسمى الوظيفي والقسم والمدير للمستخدم', "Show the user's job title, department and manager"),
        '/api/v1/hr/me',
        {},
        {},
        ['id', 'name', 'job_title', 'department.name', 'manager.name'],
    ),
)


class LiwanHrAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        leave = self.env['liwan.entitlement.service']._liwan_leave_readable()
        return (*super()._liwan_ai_agent_definitions(), hr_agent(leave=leave))


class LiwanHrAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + HR_AI_TOOLS
