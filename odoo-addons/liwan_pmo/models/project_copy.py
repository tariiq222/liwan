# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Project creation and structure copy for project.project."""
from datetime import date, datetime

from odoo import models
from odoo.exceptions import AccessError, ValidationError

from . import project_project
from .project_constants import POLICY_CREATE_MARKER
from .project_task import PROJECT_COPY_MARKER
from odoo.addons.liwan_api.controllers.common import ApiError


class ProjectProject(models.Model):
    _inherit = 'project.project'

    def _liwan_create_from_policy(self, name, extra=None, user_id=None, date_end=None):
        """Create a project the liwan way: policy check, defaults, default stages.

        The create itself runs in sudo once ``_liwan_can_create`` passed: Odoo's
        ACL reserves project creation to ``project.group_project_manager``, which
        neither a LiwanOS role holding ``pmo.projects.create`` nor the company
        policy that lets every employee create projects grants.
        ``create_uid``/``user_id`` still record the caller. Second documented
        ``sudo()`` in liwan_pmo.

        Required-on-create company settings are enforced here for every
        policy create, including ordinary ORM callers of this helper, even
        when the subsequent ``create`` is elevated. Stock superuser
        ``project.create`` used by install/import fixtures is the documented
        compatibility boundary and is not a caller-controlled exemption.
        """
        if not self._liwan_can_create():
            raise AccessError(self.env._("You are not allowed to create projects."))
        vals = self._liwan_create_vals(name, user_id=user_id, date_end=date_end)
        if extra:
            vals.update(extra)
        self._liwan_check_tool_create_vals(vals)
        env = self.sudo().env
        marker = self.env.cr.precommit.data
        previous = marker.get(POLICY_CREATE_MARKER)
        marker[POLICY_CREATE_MARKER] = True
        try:
            project = env['project.project'].create(vals)
        finally:
            if previous is None:
                marker.pop(POLICY_CREATE_MARKER, None)
            else:
                marker[POLICY_CREATE_MARKER] = previous
        return self.browse(project.id)

    def _liwan_create_vals(self, name, user_id=None, date_end=None):
        stages = self.env['liwan.pmo.settings']._default_stage_vals()
        settings = self.env['liwan.pmo.settings'].get()
        mode = settings['default_completion_approval']
        manager_id = self._liwan_default_manager(mode).id if user_id is None else user_id
        vals = {
            'name': name,
            'user_id': manager_id or False,
            'company_id': self.env.company.id,
            'privacy_visibility': 'employees',
            'allow_milestones': True,
            'liwan_completion_approval': mode,
            'type_ids': [(0, 0, s) for s in stages],
            'liwan_code': self._liwan_next_code(),
        }
        if date_end:
            # Upstream project.create preserves a lone end date. Do not invent
            # a start date; only persist the supplied end.
            vals['date'] = date_end
        return vals

    def _liwan_copy_structure(self, name, start_date, *, end_date=None, serialize=None):
        """Create a new project holding this project's structure; return it.

        Copies stages, milestones, active top-level tasks (stage, milestone,
        planned dates, dependencies, tags) and the type / owning unit /
        dependency setting. Dates move by ``start_date`` minus the source
        start; ``end_date`` sets the copy's end instead of the shifted one, and is
        required (422 on ``end_date``) when the company requires an end date and the
        source has none to shift. ``_liwan_copy_manager`` names the copy's manager.
        Assignees, followers, chatter, state, governance and finance
        are not copied. The source is read with the caller's own access.

        serialize is supplied only by the private Python caller, never accepted
        from an HTTP/RPC payload. Serializing before the population scope is
        cleared lets a caller receive project counts without generic task
        reads. Any failure rolls back the whole copy and clears the scope.
        """
        self.ensure_one()
        source = self._liwan_copy_source()
        project_name = self._liwan_copy_project_name(name)
        start = self._liwan_copy_start_date(start_date)
        tasks, milestones, stages = self._liwan_copy_components(source)
        delta = self._liwan_copy_delta(source, tasks, milestones, start)
        end = self._liwan_copy_end(source, start, end_date, delta)
        extra = self._liwan_copy_extra(source, start, end, stages)
        with source.env.cr.savepoint():
            project = source.env['project.project']._liwan_create_from_policy(
                project_name, extra=extra, user_id=source._liwan_copy_manager().id, date_end=end or None,
            )
            return self._liwan_copy_populate(source, project, tasks, milestones, stages, delta, serialize)

    def _liwan_copy_manager(self):
        """The copy's manager: the caller, or this project's own when the caller may not be it.

        This project's own one is kept only while they can still see it and may decide, and a caller who may not name
        one (vendor support) keeps nobody.
        """
        mode = self.env['liwan.pmo.settings']._core_values()['default_completion_approval']
        manager = self._liwan_default_manager(mode)
        if manager:
            return manager
        own = self.user_id
        service = self.env['liwan.access.service']
        if (
            not service._liwan_may_change_approval_settings()
            or not self._liwan_eligible_user(own) or service._liwan_is_vendor_support(own)
        ):
            return self.env['res.users']
        try:
            self.with_user(own).with_company(self.env.company)._liwan_check_visible_current()
        except AccessError:
            return self.env['res.users']
        return own

    def _liwan_copy_end(self, source, start, end_date, delta):
        end = end_date or self._liwan_copy_shift(source.date, delta, source.env)
        if end and end < start:
            raise ValidationError(source.env._("The copy's end date must be on or after its start date."))
        if not end and source.env['liwan.pmo.settings']._core_values()['require_end_date_on_create']:
            raise ApiError(422, 'invalid', "end_date is required to copy a project that has no end date", field='end_date')
        return end

    def _liwan_copy_source(self):
        """Read the source project under a copy-only context.

        Only language/company/session context survives. Client defaults must
        never seed assignees, parent tasks, followers, activities or schedules.
        """
        source = self.with_context({
            key: value for key, value in self.env.context.items()
            if not key.startswith('default_')
        }, tracking_disable=True, mail_create_nosubscribe=True)
        source._liwan_check_visible_current()
        env = source.env
        if not env['liwan.access.service']._liwan_has_capability(env.user, 'pmo.tasks.read'):
            raise AccessError(env._("You are not allowed to copy this project."))
        if not source._liwan_can_create():
            raise AccessError(env._("You are not allowed to create projects."))
        return source

    def _liwan_copy_project_name(self, name):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 255:
            raise ValidationError(self.env._("name must be a non-empty string of at most 255 characters."))
        return name.strip()

    def _liwan_copy_start_date(self, start_date):
        if isinstance(start_date, str):
            try:
                start = date.fromisoformat(start_date)
            except ValueError as error:
                raise ValidationError(self.env._("start_date must be a valid ISO date.")) from error
            if start.isoformat() != start_date:
                raise ValidationError(self.env._("start_date must use YYYY-MM-DD."))
            return start
        if isinstance(start_date, date) and not isinstance(start_date, datetime):
            return start_date
        raise ValidationError(self.env._("start_date must be a valid ISO date."))

    def _liwan_copy_components(self, source):
        env = source.env
        Task = env['project.task']
        task_domain = [('project_id', '=', source.id), ('parent_id', '=', False), ('active', '=', True)]
        if Task.search_count(task_domain) > project_project.MAX_COPY_TASKS:
            raise ValidationError(env._("A project with more than %(max)s tasks cannot be copied.", max=project_project.MAX_COPY_TASKS))
        planning = source._liwan_tool_enabled('planning')
        if planning and len(source.milestone_ids) > project_project.MAX_COPY_MILESTONES:
            raise ValidationError(env._(
                "A project with more than %(max)s milestones cannot be copied.", max=project_project.MAX_COPY_MILESTONES,
            ))
        tasks = Task.search(task_domain, order='sequence, id')
        milestones = source.milestone_ids.sorted(lambda milestone: (milestone.deadline or date.max, milestone.id)) if planning else env['project.milestone']
        stages = source.type_ids.sorted(lambda stage: (stage.sequence, stage.id))
        return tasks, milestones, stages

    def _liwan_copy_delta(self, source, tasks, milestones, start):
        anchor = source.date_start
        if not anchor:
            planning = source._liwan_tool_enabled('planning')
            candidates = [task.liwan_planned_start for task in tasks if planning and task.liwan_planned_start]
            candidates += [
                task.date_deadline.date() for task in tasks
                if task.date_deadline and (not planning or not task.liwan_planned_start)
            ]
            candidates += [milestone.deadline for milestone in milestones if milestone.deadline]
            anchor = min(candidates) if candidates else None
        return start - anchor if anchor else None

    def _liwan_copy_shift(self, value, delta, env):
        if not value or delta is None:
            return False
        try:
            return value + delta
        except OverflowError as error:
            raise ValidationError(env._("A copied date falls outside the calendar range.")) from error

    def _liwan_copy_extra(self, source, start, end, stages):
        extra = {
            'date_start': start,
            'liwan_success': source.liwan_success,
            'liwan_objective_ids': [(0, 0, {'goal': row.goal, 'metric': row.metric or '', 'target': row.target or '', 'sequence': row.sequence})
                                    for row in source.liwan_objective_ids],
            **{f'liwan_{key}_enabled': bool(source[f'liwan_{key}_enabled'])
               for key, policy in source._liwan_tool_policies().items() if policy == 'optional'},
        }
        if source._liwan_tool_enabled('planning'):
            extra['allow_task_dependencies'] = bool(source.allow_task_dependencies)
        if source._liwan_tool_enabled('governance'):
            extra['liwan_type_id'] = source.liwan_type_id.id or False
            extra['liwan_owning_unit_id'] = source.liwan_owning_unit_id.id or False
        if end:
            extra['date'] = end
        if stages:
            extra['type_ids'] = [
                (0, 0, {'name': stage.name, 'fold': stage.fold, 'sequence': (index + 1) * 10})
                for index, stage in enumerate(stages)
            ]
        return extra

    def _liwan_copy_populate(self, source, project, tasks, milestones, stages, delta, serialize):
        env = source.env
        marker = env.cr.precommit.data
        previous = marker.get(PROJECT_COPY_MARKER)
        marker[PROJECT_COPY_MARKER] = (env.uid, env.company.id, project.id)
        try:
            stage_map = self._liwan_copy_stage_map(project, stages)
            milestone_map = self._liwan_copy_milestones(project, milestones, delta, env)
            task_map = self._liwan_copy_tasks(env, project, tasks, stage_map, milestone_map, delta)
            self._liwan_copy_dependencies(source, tasks, task_map)
            result = serialize(project) if serialize is not None else project
            # Settle stored computations while the narrow scope still owns
            # population, before savepoint release flushes without it.
            env.flush_all()
        finally:
            if previous is None:
                marker.pop(PROJECT_COPY_MARKER, None)
            else:
                marker[PROJECT_COPY_MARKER] = previous
        return result

    def _liwan_copy_stage_map(self, project, stages):
        new_stages = project.type_ids.sorted(lambda stage: (stage.sequence, stage.id))
        return {stage.id: new_stages[index].id for index, stage in enumerate(stages)}

    def _liwan_copy_milestones(self, project, milestones, delta, env):
        milestone_map = {}
        for milestone in milestones:
            milestone_map[milestone.id] = project._liwan_create_milestone(
                milestone.name, deadline=self._liwan_copy_shift(milestone.deadline, delta, env) or None,
            ).id
        return milestone_map

    def _liwan_copy_tasks(self, env, project, tasks, stage_map, milestone_map, delta):
        task_map = {}
        for task in tasks:
            values = {
                'name': task.name,
                'description': task.description,
                'project_id': project.id,
                'stage_id': stage_map.get(task.stage_id.id, False),
                'milestone_id': milestone_map.get(task.milestone_id.id, False),
                'tag_ids': [(6, 0, task.tag_ids.ids)],
                'state': '01_in_progress',
                'user_ids': [(6, 0, [])],
                'parent_id': False,
            }
            if task.date_deadline and (not project._liwan_tool_enabled('planning') or not task.liwan_planned_start) and delta is not None:
                # Deadline-only task: no schedule pair, so the deadline
                # is an ordinary whitelisted create field.
                values['date_deadline'] = self._liwan_copy_shift(task.date_deadline, delta, env)
            new_task = env['project.task']._liwan_create_for_copy(project, values)
            if project._liwan_tool_enabled('planning') and task.liwan_planned_start and task.date_deadline and delta is not None:
                new_task._liwan_set_schedule(
                    self._liwan_copy_shift(task.liwan_planned_start, delta, env),
                    self._liwan_copy_shift(task.date_deadline.date(), delta, env),
                )
            task_map[task.id] = new_task
        return task_map

    def _liwan_copy_dependencies(self, source, tasks, task_map):
        # Stock keeps links when the toggle is turned off; do not copy them.
        for task in (tasks if source.allow_task_dependencies and source._liwan_tool_enabled('planning') else tasks.browse()):
            dependencies = [
                task_map[dependency.id].id for dependency in task.depend_on_ids
                if dependency.id in task_map
            ]
            if dependencies:
                task_map[task.id]._liwan_set_dependencies(dependencies)
