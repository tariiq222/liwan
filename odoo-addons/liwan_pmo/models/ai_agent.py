# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The LiwanOS AI agent and tools of liwan_pmo: named tools over the PMO routes, each with the capability its route checks.
The registries belong to liwan_api, so PMO declares them without depending on liwan_ai, which offers and runs the tools when installed.

Numbers are computed by the routes, never by the model: the finance summary
tool returns the server-side totals as they are. The draft tool writes nothing;
it only shapes the payload the create page opens with (master plan contract ع5).
"""
from odoo import api, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_api.models.ai_tool_registry import clip_text
from odoo.addons.liwan_pmo.models.project_constants import STATUS_VALUES
from odoo.addons.liwan_pmo.serializers.task import STATE_TO_API

TASK_STATES = list(STATE_TO_API.values())
PROJECT_STATUSES = [*sorted(STATUS_VALUES), 'unset']
# What the confirmation card calls each task state: the labels of the task pages (``tasks.state`` in the web locales),
# which tools/test_ai_preview_labels.py keeps equal.
TASK_STATE_LABELS = {
    'in_progress': {'ar': 'قيد التنفيذ', 'en': 'In progress'},
    'changes_requested': {'ar': 'تعديلات مطلوبة', 'en': 'Changes requested'},
    'approved': {'ar': 'معتمد', 'en': 'Approved'},
    'waiting': {'ar': 'بانتظار', 'en': 'Waiting'},
    'done': {'ar': 'منجز', 'en': 'Done'},
    'cancelled': {'ar': 'ملغى', 'en': 'Cancelled'},
}
PAGE = {'type': 'integer', 'minimum': 1, 'maximum': 50}
TEXT = {'type': 'string', 'maxLength': 4000}
DATE = {'type': 'string', 'pattern': r'^\d{4}-\d{2}-\d{2}$'}
PROJECT_ID = {
    'type': 'object',
    'properties': {'project_id': {'type': 'integer', 'minimum': 1}},
    'required': ['project_id'],
    'additionalProperties': False,
}


def _tool(name, kind, capability, description_ar, description_en, **extra):
    return {
        'name': name, 'owner': 'liwan_pmo', 'kind': kind, 'capability': capability,
        'feature_key': 'pmo.enabled', 'description_ar': description_ar, 'description_en': description_en,
        **extra,
    }


PMO_AI_TOOLS = (
    _tool(
        'pmo.list_my_tasks', 'read', 'pmo.tasks.read',
        'يعرض مهام المستخدم الحالي مع حالتها ومواعيدها وهل هي متأخرة',
        "List the current user's tasks with state, deadline and overdue flag",
        route={'method': 'GET', 'path': '/api/v1/tasks'},
        input_schema={
            'type': 'object',
            'properties': {'state': {'type': 'string', 'enum': TASK_STATES}, 'limit': PAGE},
            'additionalProperties': False,
        },
        input_map={'query': {'filter': 'mine', 'state': '$state', 'limit': '$limit'}},
        result_summary=['items[].id', 'items[].name', 'items[].state', 'items[].date_deadline',
                        'items[].is_overdue', 'items[].priority', 'items[].project.id', 'items[].project.name', 'total'],
    ),
    _tool(
        'pmo.list_projects', 'read', 'pmo.projects.read',
        'يعرض المشاريع التي يراها المستخدم مع حالتها ونسبة إنجازها',
        'List the projects visible to the user with status and progress',
        route={'method': 'GET', 'path': '/api/v1/projects'},
        input_schema={
            'type': 'object',
            'properties': {'q': {'type': 'string', 'maxLength': 120}, 'limit': PAGE},
            'additionalProperties': False,
        },
        input_map={'query': {'q': '$q', 'limit': '$limit'}},
        result_summary=['items[].id', 'items[].name', 'items[].status', 'items[].progress',
                        'items[].date_end', 'items[].manager.name', 'items[].task_count', 'total'],
    ),
    _tool(
        'pmo.get_project', 'read', 'pmo.projects.read',
        'يعرض تفاصيل مشروع واحد وميثاقه',
        'Show one project with its charter',
        route={'method': 'GET', 'path': '/api/v1/projects/{project_id}'},
        input_schema=PROJECT_ID,
        input_map={'path': {'project_id': '$project_id'}},
        result_summary=['id', 'name', 'status', 'progress', 'date_start', 'date_end', 'manager.name',
                        'task_count', 'closed_task_count', 'milestone_count', 'charter.code',
                        'objectives[]', 'success_criteria', 'tools', 'charter.rationale', 'charter.scope'],
    ),
    _tool(
        'pmo.get_project_finance_summary', 'read', 'pmo.projects.read',
        'يعرض الميزانية والمصروف والمتبقي لمشروع واحد كما يحسبها النظام',
        "Show one project's budget, spent and remaining as computed by the server",
        route={'method': 'GET', 'path': '/api/v1/projects/{project_id}/finance/summary'},
        input_schema=PROJECT_ID,
        input_map={'path': {'project_id': '$project_id'}},
        result_summary=['planned', 'actual', 'remaining', 'utilization_percent', 'over_budget',
                        'budget_count', 'currency.name', 'currency.symbol'],
    ),
    _tool(
        'pmo.get_portfolio_summary', 'read', 'pmo.projects.read',
        'يعرض ملخص محفظة المشاريع وأعدادها وحالاتها والمهام المتأخرة ومجاميع الميزانيات كما يحسبها النظام',
        'Show the project portfolio summary with counts by status, overdue tasks and budget totals as computed by the server',
        route={'method': 'GET', 'path': '/api/v1/reports/projects/summary'},
        input_schema={
            'type': 'object',
            'properties': {
                'q': {'type': 'string', 'maxLength': 120},
                'status': {'type': 'string', 'enum': PROJECT_STATUSES},
                'mine': {'type': 'string', 'enum': ['true', 'false']},
            },
            'additionalProperties': False,
        },
        input_map={'query': {'q': '$q', 'status': '$status', 'mine': '$mine'}},
        result_summary=[
            'project_count', 'attention_project_count', 'overdue_task_count',
            'status_counts[].status', 'status_counts[].count',
            'totals[].currency.name', 'totals[].project_count', 'totals[].budgeted_project_count',
            'totals[].planned', 'totals[].actual', 'totals[].remaining', 'totals[].over_budget_count',
            'attention[].project.name', 'attention[].overdue_task_count',
        ],
    ),
    _tool(
        'pmo.get_task_counts', 'read', 'pmo.tasks.read',
        'يعرض أعداد المهام الإجمالية والمفتوحة والمتأخرة والمنجزة كما يحسبها النظام',
        'Show task counts (total, open, overdue and done) as computed by the server',
        route={'method': 'GET', 'path': '/api/v1/tasks/summary'},
        input_schema={
            'type': 'object',
            'properties': {
                'filter': {'type': 'string', 'enum': ['mine', 'all']},
                'state': {'type': 'string', 'enum': TASK_STATES},
                'project_id': {'type': 'integer', 'minimum': 1},
            },
            'required': ['filter'],
            'additionalProperties': False,
        },
        input_map={'query': {'filter': '$filter', 'state': '$state', 'project_id': '$project_id'}},
        result_summary=['total', 'open', 'overdue', 'done'],
    ),
    _tool(
        'pmo.update_task_state', 'write_light', 'pmo.tasks.write',
        'ينقل مهمة إلى حالة أخرى بعد تأكيد المستخدم',
        'Move a task to another state after the user confirms',
        route={'method': 'POST', 'path': '/api/v1/tasks/{task_id}/transition'},
        input_schema={
            'type': 'object',
            'properties': {'task_id': {'type': 'integer', 'minimum': 1}, 'state': {'type': 'string', 'enum': TASK_STATES}},
            'required': ['task_id', 'state'],
            'additionalProperties': False,
        },
        input_map={'path': {'task_id': '$task_id'}, 'body': {'state': '$state'}},
        result_summary=['id', 'name', 'state', 'allowed_transitions[]'],
        preview='_liwan_pmo_preview_update_task_state',
    ),
    _tool(
        'pmo.draft_project', 'draft', 'pmo.projects.create',
        'يجهّز مسودة مشروع تُفتح في صفحة الإنشاء الحقيقية؛ المستخدم يراجع ويرسل بنفسه',
        'Prepare a project draft that opens in the real create page; the user reviews and submits',
        draft_target='/projects/new',
        draft_model='project.project',
        preview='_liwan_pmo_preview_draft_project',
        input_schema={
            'type': 'object',
            'properties': {
                'name': {'type': 'string', 'minLength': 1, 'maxLength': 255},
                'description': TEXT,
                'date_start': DATE,
                'date_end': DATE,
                'success_criteria': TEXT,
                'objectives': {
                    'type': 'array',
                    'items': {
                        'type': 'object',
                        'properties': {'goal': {'type': 'string', 'minLength': 1}, 'metric': TEXT, 'target': TEXT},
                        'required': ['goal'],
                        'additionalProperties': False,
                    },
                },
            },
            'required': ['name'],
            'additionalProperties': False,
        },
    ),
)


PMO_AGENT = {
    'key': 'pmo',
    'owner': 'liwan_pmo',
    'feature_key': 'pmo.enabled',
    'name_ar': 'وكيل المشاريع',
    'name_en': 'Projects agent',
    'description_ar': 'المشاريع ومواثيقها ومهامها وحالتها ومواعيدها وميزانياتها',
    'description_en': 'Projects, their charters, tasks, status, deadlines and budgets',
    'instructions_ar': (
        'أنت وكيل المشاريع. قبل تجهيز مسودة مشروع ناقش المستخدم: اسأل سؤالين أو ثلاثة فقط (الغرض، الأهداف، المدة)، '
        'ثم اقترح أهدافًا منظمة ومعيار نجاح واضحًا في بيانات المشروع الأساسية '
        'ولا تطلب من المستخدم كتابة كل الحقول بنفسه. استدعِ أداة المسودة بعد أن تتضح الصورة. '
        'عند الحديث عن الميزانية اعرض أرقام النظام كما هي. '
        'خذ المجاميع والأعداد من أدوات الملخصات كما حسبها النظام.'
    ),
    'instructions_en': (
        'You are the projects agent. Before preparing a project draft, talk it through with the user: ask only two or '
        'three questions (purpose, objectives, timeline), then propose structured objectives and success_criteria '
        'in the core project payload; never ask the user to '
        'write every field. Call the draft tool once the picture is clear. Show budget figures exactly as the system '
        'returns them. Read totals and counts from the summary tools as the system computed them.'
    ),
    'pages': ['pmo', 'project'],
}


class LiwanPmoAiAgent(models.AbstractModel):
    _inherit = 'liwan.ai.agent.registry'

    @api.model
    def _liwan_ai_agent_definitions(self):
        return (*super()._liwan_ai_agent_definitions(), PMO_AGENT)


def _objectives_ar(count):
    """``count`` objectives as Arabic reads them: one, two, 3-10 plural, 11-99 singular accusative, 100 and more singular."""
    if count == 1:
        return 'هدف واحد'
    if count == 2:
        return 'هدفان'
    if count <= 10:
        return f'{count} أهداف'
    return f'{count} هدفًا' if count <= 99 else f'{count} هدف'


class LiwanPmoAiTools(models.AbstractModel):
    _inherit = 'liwan.ai.tool.registry'

    @api.model
    def _liwan_ai_tool_definitions(self):
        return super()._liwan_ai_tool_definitions() + PMO_AI_TOOLS

    @api.model
    def _liwan_pmo_task_card_names(self, task_id):
        """``(task name, project name)`` as the caller may read them, each quoted for a sentence or ``''``: a missing task, one another
        company owns, one the record rules or capabilities hide, and one whose name shows nothing look the same, as on the task
        route (``get_visible_record``). The project is read separately: a task may be readable inside a project that is not."""
        task = self.env['project.task'].browse(task_id).exists()
        if not task:
            return '', ''
        try:
            task.check_access('read')
            if task.company_id and task.company_id not in self.env.companies:
                return '', ''
            name = clip_text(task.name or '')
        except AccessError:
            return '', ''
        project = task.project_id
        try:
            project.check_access('read')
            return name, clip_text(project.name or '')
        except AccessError:
            return name, ''

    @api.model
    def _liwan_pmo_preview_update_task_state(self, tool_input):
        """The card of ``pmo.update_task_state``: the task by its name, number and project, read as the caller, and the state by
        the label the task pages use. A task the caller cannot read, or whose name shows nothing, is named by its number only
        and the sentence says so, revealing nothing."""
        task_id, state = tool_input['task_id'], TASK_STATE_LABELS[tool_input['state']]
        name, project = self._liwan_pmo_task_card_names(task_id)
        if not name:
            return {
                'ar': f"سأغيّر حالة المهمة رقم {task_id} إلى «{state['ar']}» (تعذّر عرض اسمها)",
                'en': f'I will change the status of task #{task_id} to "{state["en"]}" (its name could not be shown)',
            }
        where_ar, where_en = (f'رقم {task_id}، مشروع «{project}»', f'#{task_id}, project "{project}"') if project else (f'رقم {task_id}', f'#{task_id}')
        return {
            'ar': f"سأغيّر حالة المهمة «{name}» ({where_ar}) إلى «{state['ar']}»",
            'en': f'I will change the status of the task "{name}" ({where_en}) to "{state["en"]}"',
        }

    @api.model
    def _liwan_pmo_preview_draft_project(self, tool_input):
        """The card of ``pmo.draft_project``: the name and which parts the draft fills, never their text."""
        name = clip_text(tool_input['name'])
        parts = []
        if tool_input.get('description'):
            parts.append(('الوصف', 'a description'))
        if tool_input.get('date_start'):
            parts.append((f"البداية {tool_input['date_start']}", f"start {tool_input['date_start']}"))
        if tool_input.get('date_end'):
            parts.append((f"النهاية {tool_input['date_end']}", f"end {tool_input['date_end']}"))
        if tool_input.get('success_criteria'):
            parts.append(('معايير النجاح', 'success criteria'))
        objectives = len(tool_input.get('objectives') or ())
        if objectives:
            parts.append((_objectives_ar(objectives), f"{objectives} objective{'s' if objectives > 1 else ''}"))
        head_ar, head_en = (f'مسودة مشروع باسم «{name}»', f'Project draft named "{name}"') if name else (
            'مسودة مشروع بلا اسم قابل للعرض', 'Project draft with no displayable name',
        )
        if not parts:
            return {'ar': head_ar, 'en': head_en}
        return {
            'ar': f"{head_ar}، وفيها: {'، '.join(ar for ar, _en in parts)}",
            'en': f"{head_en}, with: {', '.join(en for _ar, en in parts)}",
        }
