# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Queue agent of the LiwanOS AI and its read tool, over the board route and the capability that route checks. The
registries belong to liwan_api, so the application declares its agent without depending on liwan_ai, which offers it when
it is installed. ``display_label`` may name a visitor, so it is sensitive and never reaches a model provider."""
from odoo import api, models

from .access_service import BOARD_READ
from odoo.addons.liwan_api.models.ai_tool_registry import read_tool

OWNER = 'liwan_queue'
FEATURE = 'queue.enabled'

QUEUE_AGENT = {
    'key': 'queue',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل صفوف الانتظار',
    'name_en': 'Queue agent',
    'description_ar': 'صفوف الانتظار وتذاكرها',
    'description_en': 'Queues and their tickets',
    'instructions_ar': (
        'أنت وكيل صفوف الانتظار. تقرأ حالة الفرع الآن: المنتظرون في كل خدمة وأطول انتظار ونقاط الخدمة. '
        'خذ الأعداد من الأداة كما حسبها النظام ولا تخمّن أرقامًا. '
        'إصدار التذاكر ونداؤها يتم من صفحات صفوف الانتظار.'
    ),
    'instructions_en': (
        'You are the Queue agent. You read the branch as it is now: who waits for each service, the longest wait and the '
        'service points. Take the counts from the tool as the system computed them and never guess numbers. '
        'Tickets are issued and called on the queue pages.'
    ),
    'pages': ['queue'],
    'sensitive_fields': ['display_label'],
}

QUEUE_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'queue.board', BOARD_READ,
        ('يعرض حالة صفوف الانتظار الآن: عدد المنتظرين وأطول انتظار بالثواني لكل خدمة، ونقاط الخدمة وتذاكرها الحالية',
         'Show the queues now: the waiting count and longest wait in seconds per service, and each service point with its ticket'),
        '/api/v1/queue/board',
        {},
        {},
        ['day', 'server_time',
         'queues[].queue.name_ar', 'queues[].queue.name_en', 'queues[].issuing_open', 'queues[].waiting',
         'queues[].longest_wait_seconds', 'queues[].next[].number',
         'points[].label', 'points[].operator.name', 'points[].opened_at', 'points[].current.number'],
    ),
)


class LiwanQueueAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), QUEUE_AGENT)


class LiwanQueueAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + QUEUE_AI_TOOLS
