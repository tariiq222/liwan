# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The personal tasks agent of the LiwanOS AI and its tools. The registries belong to liwan_api, so Tasks declares them
without depending on liwan_ai, which offers and runs them when it is installed. The tools go over existing liwan_tasks
routes, each with the capability its route already checks; fields that are sensitive never appear in a result summary.
The two write tools run only after the user confirms the sentence their preview returns."""
from odoo import api, models

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.models.ai_tool_registry import (
    DATE_SCHEMA,
    PREVIEW_TEXT_LIMIT,
    QUERY_SCHEMA,
    clip_text,
    read_tool,
)

OWNER = 'liwan_tasks'
FEATURE = 'tasks.enabled'

TASKS_AGENT = {
    'key': 'tasks',
    'owner': OWNER,
    'feature_key': FEATURE,
    'name_ar': 'وكيل مهامي',
    'name_en': 'My tasks agent',
    'description_ar': 'مهام المستخدم الشخصية والمسندة إليه وما تأخر منها',
    'description_en': "The user's personal and assigned tasks and what is overdue",
    'instructions_ar': 'أنت وكيل مهامي. تقرأ مهام المستخدم وملخصها. رتّب ما تعرضه حسب الموعد، واذكر المتأخر أولًا. يمكنك إنشاء مهمة شخصية أو إنهاء مهمة شخصية بعد تأكيد المستخدم.',
    'instructions_en': "You are the my-tasks agent. You read the user's tasks and their summary. Order what you show by deadline and mention overdue tasks first. You can create a personal task or mark one done after the user confirms.",
    'pages': ['tasks'],
}


def _write_tool(name, capability, description, path, input_schema, input_map, summary, preview):
    """The descriptor of a write_light tool over one POST route: ``description`` is ``(arabic, english)``."""
    return {
        'name': name, 'owner': OWNER, 'kind': 'write_light', 'capability': capability, 'feature_key': FEATURE,
        'description_ar': description[0], 'description_en': description[1],
        'route': {'method': 'POST', 'path': path},
        'input_schema': {'type': 'object', **input_schema, 'additionalProperties': False},
        'input_map': input_map,
        'result_summary': summary,
        'preview': preview,
    }


TASKS_AI_TOOLS = (
    read_tool(
        OWNER, FEATURE, 'tasks.list_my_tasks', 'tasks.tasks.read',
        ('يعرض مهام المستخدم مع موعدها وأولويتها ومصدرها', "List the user's tasks with deadline, priority and source"),
        '/api/v1/my-tasks',
        {'closed': {'type': 'string', 'enum': ['0', '1']}, 'sort': {'type': 'string', 'enum': ['deadline', 'created', 'name']}, 'q': QUERY_SCHEMA, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50}},
        {'closed': '$closed', 'sort': '$sort', 'q': '$q', 'limit': '$limit'},
        ['items[].id', 'items[].name', 'items[].state', 'items[].priority', 'items[].date_deadline', 'items[].source', 'items[].project.name', 'total'],
    ),
    read_tool(
        OWNER, FEATURE, 'tasks.get_my_summary', 'tasks.tasks.read',
        ('يعرض عدد مهام المستخدم المفتوحة والمتأخرة والمنجزة', "Count the user's open, overdue and done tasks"),
        '/api/v1/my-tasks/summary',
        {},
        {},
        ['total', 'open', 'overdue', 'done'],
    ),
    _write_tool(
        'tasks.create_task', 'tasks.tasks.create',
        ('ينشئ مهمة شخصية للمستخدم بعد تأكيده', 'Create a personal task for the user after they confirm'),
        '/api/v1/my-tasks',
        {
            # The name is no longer than the card shows, so the user confirms all of it.
            'properties': {'name': {'type': 'string', 'minLength': 1, 'maxLength': PREVIEW_TEXT_LIMIT}, 'date_deadline': DATE_SCHEMA},
            'required': ['name'],
        },
        {'body': {'name': '$name', 'date_deadline': '$date_deadline'}},
        ['id', 'name', 'state', 'date_deadline', 'priority'],
        '_liwan_tasks_preview_create_task',
    ),
    _write_tool(
        'tasks.complete_task', 'tasks.tasks.write',
        ('ينهي مهمة شخصية مفتوحة (مصدرها personal) بعد تأكيد المستخدم', 'Mark an open personal task (source personal) done after the user confirms'),
        '/api/v1/my-tasks/{task_id}/done',
        {'properties': {'task_id': {'type': 'integer', 'minimum': 1}}, 'required': ['task_id']},
        {'path': {'task_id': '$task_id'}},
        ['id', 'name', 'state'],
        '_liwan_tasks_preview_complete_task',
    ),
)


class LiwanTasksAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), TASKS_AGENT)


class LiwanTasksAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + TASKS_AI_TOOLS

    @api.model
    def _liwan_tasks_preview_create_task(self, tool_input):
        """The card of ``tasks.create_task``: the name and, when given, the deadline; the two inputs the tool sends."""
        name = clip_text(tool_input['name'])
        ar, en = (f'سأنشئ مهمة شخصية باسم «{name}»', f'I will create a personal task named "{name}"') if name else (
            'سأنشئ مهمة شخصية بلا اسم قابل للعرض', 'I will create a personal task with no displayable name',
        )
        if tool_input.get('date_deadline'):
            deadline = clip_text(tool_input['date_deadline'])
            ar, en = f'{ar}، موعدها {deadline}', f'{en}, due {deadline}'
        return {'ar': ar, 'en': en}

    @api.model
    def _liwan_tasks_preview_complete_task(self, tool_input):
        """The card of ``tasks.complete_task``: the task by its name and number, read as the caller through the task detail's own
        lookup. A task that lookup refuses (missing, unreadable, of another company, not a personal one), or whose name shows
        nothing, is named by its number only and the sentence says so, revealing nothing."""
        task_id = tool_input['task_id']
        try:
            name = clip_text(self.env['liwan.my.task.service']._get_personal(task_id).name)
        except ApiError:
            name = ''
        if not name:
            return {
                'ar': f'سأنهي المهمة رقم {task_id} وتصبح منجزة (تعذّر عرض اسمها)',
                'en': f'I will mark task #{task_id} as done (its name could not be shown)',
            }
        return {
            'ar': f'سأنهي المهمة «{name}» (رقم {task_id}) وتصبح منجزة',
            'en': f'I will mark the task "{name}" (#{task_id}) as done',
        }
