# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Healthcare agent of the LiwanOS AI. It has no tool and no knowledge source, and none may be added: health data
reaches no model provider (owner decision 2026-11-05). Its ``sensitive_capabilities`` are the guard: the AI registries refuse a
tool or a source behind any capability of this application, whichever addon declares it. It declares no ``sensitive_fields``:
those are blocked for every application, so a clinical field gets a specific name on the platform list instead."""
from odoo import api, models

from .access_service import PERMISSIONS

HEALTHCARE_AGENT = {
    'key': 'healthcare',
    'owner': 'liwan_healthcare',
    'feature_key': 'healthcare.enabled',
    'name_ar': 'وكيل الرعاية الصحية',
    'name_en': 'Healthcare agent',
    'description_ar': 'لا يقرأ بيانات المرضى ولا سجلاتهم',
    'description_en': 'Reads no patient data and no patient records',
    'instructions_ar': 'أنت وكيل الرعاية الصحية. لا تصل إلى بيانات المرضى ولا سجلاتهم، فوجّه من يسأل عنها إلى صفحة الرعاية الصحية.',
    'instructions_en': (
        'You are the Healthcare agent. You have no access to patients or their records: send anyone who asks about them '
        'to the Healthcare page.'
    ),
    'pages': ['healthcare'],
    # Every resource of the application. The registry takes a dotted prefix only, so the bare application id is not one;
    # computed from the capabilities, so a new resource cannot be forgotten.
    'sensitive_capabilities': sorted({key.rpartition('.')[0] for key in PERMISSIONS}),
}


class LiwanHealthcareAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), HEALTHCARE_AGENT)
