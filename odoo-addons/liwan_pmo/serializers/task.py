# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from datetime import datetime, time

import pytz

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.http import request
from odoo.tools import html2plaintext

from odoo.addons.liwan_api.controllers.common import ApiError, parse_number
from odoo.addons.liwan_api.serializers.attachment import dump_attachment
from odoo.addons.liwan_api.serializers.common import iso, ref
from odoo.addons.liwan_pmo.models.project_task import _validate_task_deliverables

STATE_TO_API = {
    '01_in_progress': 'in_progress',
    '02_changes_requested': 'changes_requested',
    '03_approved': 'approved',
    '04_waiting_normal': 'waiting',
    '1_done': 'done',
    '1_canceled': 'cancelled',
}
API_TO_STATE = {v: k for k, v in STATE_TO_API.items()}

EXCERPT_MAX = 140

EMPLOYEE_FIELDS = {'name', 'description', 'date_deadline', 'priority', 'user_ids', 'tag_ids',
                   'personal_stage_type_id', 'stage_id', 'milestone_id', 'deliverables', 'percent_complete'}
MANAGER_FIELDS = EMPLOYEE_FIELDS | {'allocated_hours'}
MAX_ALLOCATED_HOURS = 100_000


def _today(task, today=None):
    """The reader's calendar day.

    `date.today()` is the *server process*' day, so for any user whose timezone
    sits on the other side of midnight from the server every deadline count was
    off by one. Deadlines are UTC instants (see TaskDetails.vue's setDeadline);
    "today" is the requesting user's day.
    """
    return today or fields.Date.context_today(task)


def local_day_start_utc(task, day):
    """The start of calendar `day` in the reader's timezone, as a naive UTC datetime."""
    tz = task.env.tz  # the same zone `fields.Date.context_today` uses (context tz, else the user's)
    local_midnight = tz.localize(datetime.combine(day, time.min))
    return local_midnight.astimezone(pytz.utc).replace(tzinfo=None)


def today_start_utc(task):
    """The start of the reader's calendar day as a naive UTC datetime.

    `date_deadline < today_start_utc(...)` is the domain form of `_days_remaining < 0`:
    a deadline is overdue once its day, in the reader's timezone, is before today.
    """
    return local_day_start_utc(task, _today(task))


def description_excerpt(task):
    """One plain-text line of the task description, at most EXCERPT_MAX characters."""
    text = ' '.join(html2plaintext(task.description or '', include_references=False).split())
    return text if len(text) <= EXCERPT_MAX else text[:EXCERPT_MAX - 1].rstrip() + '…'


def _days_remaining(task, today=None):
    if not task.date_deadline:
        return None
    deadline_day = fields.Date.context_today(task, task.date_deadline)
    return (deadline_day - _today(task, today)).days


def _project_ref(project, *, include_tools=False):
    """{'id', 'name'} for a task's project, with the name resolved in sudo.

    The task itself was already access-checked before dump_task runs; an assignee
    of a task inside a privacy_visibility='followers' project they don't follow is
    still entitled to see that task (and its project's name) via the task's own
    visibility rule. Reading project.display_name in the caller's env instead hits
    project_public_members_rule and turns a legitimate 200 into a 403. Resolving the
    name in sudo here mirrors the Odoo web client, which resolves many2one display
    names in sudo — this is not an access dodge on project data in general, just on
    the name of a project whose task the caller can already read.
    """
    # The already-authorized task also needs internal scalar tool decisions to
    # redact its own DTO when its private project is not independently readable.
    # Reuse this one documented lookup: no company, charter or finance data is
    # returned. The caller checks the task's current company before serialization.
    project_sudo = project.sudo()
    result = {'id': project.id, 'name': project_sudo.display_name}
    if include_tools:
        result['tools'] = {key: project_sudo._liwan_tool_enabled(key) for key in ('planning', 'finance')}
    return result


def _milestone_ref(milestone):
    """{'id', 'name'} for a task's milestone, with the name resolved in sudo.

    Same rationale as `_project_ref`: the task itself was already access-checked
    before dump_task_detail runs, and an assignee of a task inside a
    privacy_visibility='followers' project they don't follow is still entitled
    to see that task's milestone via the task's own visibility rule. Reading
    milestone.display_name in the caller's env instead hits
    milestone_visibility_rule and turns a legitimate 200 into a 403.
    """
    return {'id': milestone.id, 'name': milestone.sudo().display_name}


class TaskPageCounts(dict):
    """The `task_counts` map of one page; it also remembers what the caller may do per project.

    `access` maps a project id to the capability answers of that project, so a page
    resolves them once per project (and once per task state for the transitions), not per row."""

    def __init__(self, *args):
        super().__init__(*args)
        self.access = {}


def _task_access(task, memo):
    """Page permission flags per project, with transitions resolved per project and task state.

    The DTO flags keep the first task's answers for its project. A new state's transitions use that
    task's own permission hooks, which extensions may specialize. Every task of a page is already readable by the caller.
    A task without a project is its own group. The project id is read without project read access,
    unlike the task's company, which a private project's task may not expose."""
    group = memo.setdefault(task.project_id.id or -task.id, {'transitions': {}})
    if task.state not in group['transitions']:
        can_write = task._liwan_can_write()
        can_approve = task._liwan_can_decide_state()
        group.setdefault('can_write', can_write)
        group.setdefault('can_approve', can_approve)
        group['transitions'][task.state] = task._liwan_allowed_transitions(
            can_write=can_write, can_approve=can_approve,
        )
    return group['can_write'], group['can_approve'], list(group['transitions'][task.state])


def task_counts(tasks):
    """{task_id: {'subtask_count', 'subtask_done_count', 'attachment_count'}} for `tasks`, as a `TaskPageCounts`.

    A constant number of queries however many tasks are given. The counts follow the
    detail payload's own rules, in the caller's environment: subtasks are `child_ids`
    (so what the caller may not read is not counted), `subtask_done_count` is the
    subtasks that are done (a cancelled one is not), and attachments are those of
    `_liwan_task_attachments()` (direct binary files, never chatter files or links).
    """
    env = tasks.env
    counts = TaskPageCounts({t_id: {'subtask_count': 0, 'subtask_done_count': 0, 'attachment_count': 0} for t_id in tasks.ids})
    child_groups = env['project.task']._read_group(
        [('parent_id', 'in', tasks.ids), ('recurring_task', '=', False),
         '|', ('parent_id.is_template', '=', True), ('is_template', '=', False)],
        ['parent_id', 'state'], ['__count'],
    )
    for parent, state, count in child_groups:
        counts[parent.id]['subtask_count'] += count
        if state == API_TO_STATE['done']:
            counts[parent.id]['subtask_done_count'] += count
    candidates = env['ir.attachment'].search_fetch(
        [('res_model', '=', 'project.task'), ('res_id', 'in', tasks.ids),
         ('type', '=', 'binary'), ('url', '=', False)],
        ['res_id'],
    )
    by_task = {}
    for attachment in candidates:
        by_task.setdefault(attachment.res_id, set()).add(attachment.id)
    # Chatter files are excluded exactly as `_liwan_task_attachments` does; only tasks that
    # have a candidate file need their messages, and the loop shares one prefetch.
    for task in tasks.browse(by_task):
        counts[task.id]['attachment_count'] = len(by_task[task.id] - set(task.message_ids.attachment_ids.ids))
    return counts


def dump_task(task, today=None, counts=None):
    """The list shape of one task. `counts` is a `task_counts` result covering `task`;
    list callers pass it for the whole page, a single dump computes its own."""
    today = _today(task, today)
    days = _days_remaining(task, today)
    stage = task.personal_stage_type_id
    counts = task_counts(task) if counts is None else counts
    # The project ref is built first on purpose: it reads the project in sudo, which fills the cache the
    # access answers read afterwards (a private project is not readable by its task's assignee).
    project = _project_ref(task.project_id) if task.project_id else None
    can_write, can_approve, allowed_transitions = _task_access(task, counts.access)
    return {
        'id': task.id,
        'name': task.name,
        'project': project,
        'description_excerpt': description_excerpt(task),
        'state': STATE_TO_API[task.state],
        'priority': task.priority,
        'date_deadline': iso(task.date_deadline),
        'days_remaining': days,
        'is_overdue': bool(days is not None and days < 0 and not task.is_closed),
        'is_closed': task.is_closed,
        'personal_stage': ref(stage, label='display_name') if stage else None,
        # The *project* stage (kanban column on the project screen); personal_stage
        # is the user's private column on مهامي.
        'stage': ref(task.stage_id, label='display_name') if task.stage_id else None,
        'assignees': [ref(u, label='display_name') for u in task.user_ids],
        'tags': [{'id': t.id, 'name': t.name, 'color': t.color} for t in task.tag_ids],
        'can_write': can_write,
        'can_approve': can_approve,
        'allowed_transitions': allowed_transitions,
        **counts[task.id],
    }


def task_attachments_route(task_id):
    return f'/api/v1/tasks/{task_id}/attachments'


def dump_task_attachment(attachment, task_id):
    """The shared attachment shape plus ``size``, the decoded byte count."""
    return {**dump_attachment(attachment, task_attachments_route(task_id)), 'size': attachment.file_size}


def _can_write_percent(task, method):
    """The percent complete is editable on an open task the caller may write while the company counts progress `manual` and `pmo.evm` is writable."""
    return (
        method == 'manual'
        and not task.is_closed
        and bool(task._liwan_can_write())
        and task.env['liwan.entitlement.service']._liwan_feature_write('pmo.evm')
    )


def dump_task_detail(task, today=None):
    today = _today(task, today)
    counts = task_counts(task | task.child_ids)
    data = dump_task(task, today, counts)
    tool_flags = _project_ref(task.project_id, include_tools=True)['tools'] if task.project_id else {}
    planning = tool_flags.get('planning', False)
    evm = bool(planning and tool_flags.get('finance', False) and task.env['liwan.entitlement.service']._liwan_feature_read('pmo.evm'))
    method = task.env['liwan.pmo.settings'].evm_progress_method() if evm else None
    start = task.date_assign or task.create_date
    cycle = (task.date_end - start).days if task.is_closed and task.date_end and start else None
    dependencies = task.env['project.task'].search([
        ('id', 'in', task.depend_on_ids.ids if planning else []),
        ('company_id', 'in', task.env.companies.ids),
        ('project_id', '=', task.project_id.id),
        ('project_id.active', '=', True),
        ('project_id.company_id', 'in', task.env.companies.ids),
    ])
    data.update({
        'description_html': task.description or '',
        'deliverables': task.liwan_deliverables or [],
        'allocated_hours': task.allocated_hours,
        'age_days': (today - task.create_date.date()).days,
        'cycle_days': cycle,
        'subtasks': [dump_task(t, today, counts) for t in task.child_ids],
        'depends_on': [{'id': t.id, 'name': t.name, 'state': STATE_TO_API[t.state]} for t in dependencies],
        'attachments': [dump_task_attachment(a, task.id) for a in task._liwan_task_attachments()],
        'allowed_actions': [
            'read',
            *(['write'] if task._liwan_can_write() else []),
            *(['archive'] if task._liwan_can_archive() else []),
            *(['approve'] if task._liwan_can_decide_state() else []),
            *(['request_completion'] if task._liwan_can_request_completion() else []),
            *(['accept_completion', 'return_completion'] if task._liwan_can_decide_completion() else []),
            *(['withdraw_completion'] if task._liwan_can_withdraw_completion() else []),
            *(['write_percent'] if _can_write_percent(task, method) else []),
        ],
        'planning_enabled': planning,
        'can_read_project': bool(
            task.project_id
            and task.env['liwan.access.service']._liwan_has_capability(task.env.user, 'pmo.projects.read')
            and task.project_id.has_access('read'),
        ),
        'can_manage_dependencies': bool(planning and task._liwan_can_manage_dependencies()),
        'created_at': iso(task.create_date),
        'updated_at': iso(task.write_date, timespec='microseconds'),
        'planned_start': fields.Date.to_string(task.liwan_planned_start) if planning and task.liwan_planned_start else None,
        'milestone': _milestone_ref(task.milestone_id) if planning and task.milestone_id else None,
        'completion_pending': bool(task.liwan_completion_pending),
        'completion_revision': task.liwan_completion_revision or 0,
        'completion_return_note': task.liwan_completion_return_note or None,
        'completion_policy': task.project_id.liwan_completion_approval if task.project_id else 'none',
        'completion_approver': ref(task._liwan_completion_reviewer(), label='display_name') if task._liwan_completion_reviewer() else None,
        'completion_blocked_reason': task._liwan_completion_blocked_reason(),
        'progress_method': method,
        'percent_complete': task._liwan_percent(method) if evm else None,
    })
    return data


def _parse_deadline(value, key):
    """Coerce an ISO 8601 *UTC* deadline into a naive UTC datetime.

    Deadlines are UTC instants, so the only accepted shapes are `...Z` (what
    the client sends) and a bare `YYYY-MM-DD[ HH:MM:SS]`. An offset-bearing
    string ("2030-01-15T09:00:00+03:00") is rejected rather than silently
    truncated to the wrong instant. Every failure mode here — a non-string, a
    malformed string, an offset — used to escape `api_handler` as a raw
    ValueError/AttributeError and surface as a 500.
    """
    if not value:
        return False
    if not isinstance(value, str):
        raise ApiError(422, 'invalid', "date_deadline must be an ISO 8601 UTC datetime string", field=key)
    text = value.strip().replace('T', ' ')
    if text.endswith('Z'):
        text = text[:-1]
    # Date.prototype.toISOString() always emits milliseconds; Odoo's
    # to_datetime does not accept them. Anything else left over (notably a
    # '+03:00' offset) still fails below, which is the point.
    text = re.sub(r'\.\d+$', '', text)
    try:
        return fields.Datetime.to_datetime(text)
    except (TypeError, ValueError) as e:
        raise ApiError(422, 'invalid', "date_deadline must be an ISO 8601 UTC datetime string", field=key) from e


def _parse_personal_stage(value, key):
    """Coerce + authorise a personal stage id.

    `personal_stage_type_id`'s `domain="[('user_id','=',uid)]"` is a UI-only
    hint: nothing in the ORM stops a direct PATCH from pointing the field at
    another user's personal stage, so the ownership check has to live here.
    """
    if not value:
        return False
    try:
        stage_id = int(value)
    except (TypeError, ValueError) as e:
        raise ApiError(422, 'invalid', "personal_stage_type_id must be a personal stage id", field=key) from e
    stage = request.env['project.task.type'].with_context(active_test=False).search([
        ('id', '=', stage_id), ('user_id', '=', request.env.uid),
    ], limit=1)
    if not stage:
        raise ApiError(422, 'invalid', "personal_stage_type_id must be one of your own personal stages", field=key)
    return stage.id


def _parse_stage(task, value, key):
    """Coerce + authorise a project stage id: it must be one of the task's project's stages.

    Searched in the caller's own environment with the project in the domain: a foreign
    *personal* stage id (user_id set, no project_ids), hidden by `task_type_visibility_rule`,
    is simply not found, so it answers the contracted 422 instead of an AccessError (403, an
    existence oracle). `task` was already access-checked before parse_task_vals runs.
    """
    try:
        stage_id = int(value)
    except (TypeError, ValueError) as e:
        raise ApiError(422, 'invalid', "stage_id must be one of the project's stage ids", field=key) from e
    stage = request.env['project.task.type'].with_context(active_test=False).search([
        ('id', '=', stage_id), ('project_ids', 'in', task.project_id.ids),
    ], limit=1)
    if not stage:
        raise ApiError(422, 'invalid', "stage_id must be one of the project's stage ids", field=key)
    return stage.id


def _parse_milestone(task, value, key):
    if task.project_id:
        task.project_id._liwan_check_tool('planning')
    """Coerce + authorise a milestone id: it must belong to the task's own project.

    Browsed in sudo: a milestone belonging to another,
    unreadable project (e.g. `privacy_visibility='followers'`) passes `exists()`
    (raw SQL, ignores ir.rule) but then reading `milestone.project_id` in the
    caller's own env hits `milestone_visibility_rule` and raises AccessError
    instead of the contracted 422 — an existence oracle to boot. The
    `milestone.project_id != task.project_id` membership test is the real
    authorization here; `task` was already access-checked before parse_task_vals runs.
    """
    if value is None or value is False:
        return False
    try:
        milestone_id = int(value)
    except (TypeError, ValueError) as e:
        raise ApiError(422, 'invalid', "milestone_id must be one of the project's milestones", field=key) from e
    milestone = request.env['project.milestone'].sudo().browse(milestone_id).exists()
    if not milestone or milestone.project_id != task.project_id:
        raise ApiError(422, 'invalid', "milestone_id must be one of the project's milestones", field=key)
    return milestone.id


def _parse_percent_complete(value, key, task):
    """A whole percent 0..100 of an open task, accepted only while the company counts progress `manual` and the feature is writable."""
    task._liwan_check_percent_tools()
    if request.env['liwan.pmo.settings'].evm_progress_method() != 'manual' or not request.env['liwan.entitlement.service']._liwan_feature_write('pmo.evm'):
        raise ApiError(422, 'invalid', "percent_complete is only editable when the company's progress method is manual", field=key)
    if task.is_closed:
        raise ApiError(422, 'invalid', "percent_complete of a closed task is fixed: done counts 100% and cancelled 0%", field=key)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ApiError(422, 'invalid', "percent_complete must be a whole number between 0 and 100", field=key)
    return value


def _parse_user_ids(value, key, task):
    """Coerce + authorise an assignee list: active internal users of the current company.

    The shape check alone accepted any existing integer, so another company's user, an
    archived one or a portal contact could be assigned. Ids are deduped and resolved through
    the people directory (active, `share=False`, member of the current company) in the
    caller's own environment; one unresolved id rejects the whole list rather than being
    dropped silently. Only ids the task does not hold yet are resolved: an assignee who was
    archived or left the company after being assigned stays on a list the client sends back
    unchanged. `isinstance(True, int)` is True in Python, so bools are excluded explicitly —
    `[True]` used to pass as the id 1.
    """
    if not isinstance(value, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in value):
        raise ApiError(422, 'invalid', f"{key} must be a list of ids", field=key)
    ids = list(dict.fromkeys(value))
    added = [user_id for user_id in ids if user_id not in task.user_ids.ids]
    if len(request.env['liwan.directory']._liwan_people(added)) != len(added):
        raise ApiError(422, 'invalid', f"{key} must be active people of this company", field=key)
    return ids


def parse_task_vals(payload, can_manage, task):
    """Whitelist + coerce a PATCH payload for ``task`` into ORM vals. Raises ApiError(422)."""
    allowed = MANAGER_FIELDS if can_manage else EMPLOYEE_FIELDS
    vals = {}
    for key, value in payload.items():
        if key not in allowed:
            raise ApiError(422, 'unknown_field', f"field {key!r} is not writable", field=key)
        if key == 'date_deadline':
            vals[key] = _parse_deadline(value, key)
        elif key == 'priority':
            if value not in ('0', '1', '2', '3'):
                raise ApiError(422, 'invalid', "priority must be one of '0'..'3'", field=key)
            vals[key] = value
        elif key == 'user_ids':
            vals[key] = [(6, 0, _parse_user_ids(value, key, task))]
        elif key == 'tag_ids':
            if not isinstance(value, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in value):
                raise ApiError(422, 'invalid', "tag_ids must be a list of ids", field=key)
            tags = request.env['project.tags'].browse(value).exists()
            if len(tags) != len(set(value)):
                raise ApiError(422, 'invalid', "unknown tag id", field=key)
            vals[key] = [(6, 0, tags.ids)]
        elif key == 'personal_stage_type_id':
            vals[key] = _parse_personal_stage(value, key)
        elif key == 'stage_id':
            vals[key] = _parse_stage(task, value, key)
        elif key == 'milestone_id':
            vals[key] = _parse_milestone(task, value, key)
        elif key == 'allocated_hours':
            vals[key] = 0.0 if value is None else parse_number(value, key, maximum=MAX_ALLOCATED_HOURS)
        elif key == 'name':
            if not isinstance(value, str) or not value.strip():
                raise ApiError(422, 'invalid', "name must not be empty", field=key)
            vals[key] = value.strip()
        elif key == 'description':
            if not isinstance(value, str):
                raise ApiError(422, 'invalid', "description must be a string", field=key)
            vals[key] = value
        elif key == 'percent_complete':
            vals['liwan_percent_complete'] = _parse_percent_complete(value, key, task)
        elif key == 'deliverables':
            if not isinstance(value, list):
                raise ApiError(422, 'invalid', "deliverables must be a list", field=key)
            try:
                vals['liwan_deliverables'] = _validate_task_deliverables(value, request.env)
            except ValidationError as error:
                raise ApiError(422, 'invalid', str(error), field=key) from error
        else:
            # Every allowed key has a branch above; a key added without one must fail loudly.
            raise NotImplementedError(f'no parser for task field {key!r}')
    return vals
