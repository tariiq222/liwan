# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Queue agent of the LiwanOS AI. It has no tool yet. The registry belongs to liwan_api, so the application declares
its agent without depending on liwan_ai, which offers it when it is installed."""
from odoo import api, models

QUEUE_AGENT = {
    'key': 'queue',
    'owner': 'liwan_queue',
    'feature_key': 'queue.enabled',
    'name_ar': 'وكيل صفوف الانتظار',
    'name_en': 'Queue agent',
    'description_ar': 'صفوف الانتظار وتذاكرها',
    'description_en': 'Queues and their tickets',
    'instructions_ar': 'أنت وكيل صفوف الانتظار. ليس لديك أدوات لقراءة بيانات الانتظار بعد، فقل ذلك ولا تخمّن أرقامًا.',
    'instructions_en': 'You are the Queue agent. You have no tool that reads queue data yet: say so and never guess numbers.',
    'pages': ['queue'],
    'sensitive_fields': [],
}


class LiwanQueueAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), QUEUE_AGENT)
