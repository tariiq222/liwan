# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import Counter
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_pmo.serializers.task import (
    API_TO_STATE,
    _project_ref,
    _task_access,
)


@tagged('post_install', '-at_install', 'liwan')
class TestTaskTransitionProjection(TransactionCase):
    """Page projection reuses its permission answers without changing state policy."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = new_test_user(cls.env, login='projection_employee', groups='liwan_core.group_employee')
        cls.owner = new_test_user(cls.env, login='projection_owner', groups='liwan_core.group_employee')
        cls.manager = new_test_user(
            cls.env, login='projection_manager', groups='liwan_core.group_employee,project.group_project_manager',
        )
        cls.reader = new_test_user(cls.env, login='projection_reader', groups='base.group_user')
        cls.approver = new_test_user(cls.env, login='projection_approver', groups='base.group_user')
        for user, extra_keys in ((cls.reader, []), (cls.approver, ['pmo.tasks.approve'])):
            role = cls.env['liwan.access.role'].create({
                'name_ar': f'Projection {user.login}', 'company_id': cls.env.company.id,
                'permission_ids': [(6, 0, cls.env['liwan.access.permission'].search([
                    ('key', 'in', ['pmo.projects.read', 'pmo.tasks.read', *extra_keys]),
                ]).ids)],
            })
            cls.env['liwan.access.assignment'].create({
                'user_id': user.id, 'role_id': role.id, 'company_id': cls.env.company.id,
            })
        cls.projects = cls.env['project.project'].create([
            {
                'name': f'Transition projection {index}', 'company_id': cls.env.company.id,
                'user_id': cls.owner.id, 'privacy_visibility': 'followers' if index == 1 else 'employees',
                'liwan_completion_approval': 'none',
            }
            for index in range(12)
        ])
        cls.tasks = cls.env['project.task'].create([
            {
                'name': f'{project.name} {state}', 'project_id': project.id,
                'user_ids': [(4, cls.employee.id)],
            }
            for project in cls.projects
            for state in API_TO_STATE.values()
        ])
        # Set states after stock stage/state computation, then enable the
        # approval policy. Existing completed work remains completed when a
        # project starts requiring approval; creating it under that policy is refused.
        cls.env.flush_all()
        for state in API_TO_STATE.values():
            cls.tasks.filtered(lambda task: task.name.endswith(f' {state}')).write({'state': state})
        cls.projects[2].write({'liwan_completion_approval': 'project_manager'})

    def _expected(self, task, can_write, can_approve):
        """Independent wire predicate, including the original fixed ordering."""
        states = ['in_progress', 'changes_requested', 'approved', 'waiting', 'done', 'cancelled']
        if not can_write:
            states = ['changes_requested', 'approved'] if can_approve else []
        elif not can_approve:
            states = ['in_progress', 'waiting', 'done', 'cancelled']
        if task.project_id.id == self.projects[2].id:
            states = [state for state in states if state != 'done']
        return [state for state in states if API_TO_STATE[state] != task.state]

    def test_exact_outputs_for_employee_manager_owner_and_custom_grants(self):
        for project in self.projects:
            self.assertEqual(
                set(self.tasks.filtered(lambda task: task.project_id == project).mapped('state')),
                set(API_TO_STATE.values()),
            )
        for user, can_write, can_approve in (
            (self.employee, True, False), (self.manager, True, True),
            (self.owner, True, True), (self.reader, False, False), (self.approver, False, True),
        ):
            memo = {}
            # The private project is intentionally unreadable to these users;
            # the assigned employee reaches it through a readable task only.
            tasks = self.tasks if user in (self.employee, self.manager, self.owner) else self.tasks.filtered(
                lambda task: task.project_id != self.projects[1],
            )
            for task in tasks.with_user(user):
                with self.subTest(user=user.login, task=task.id, state=task.state):
                    task.check_access('read')
                    _project_ref(task.project_id)  # Same order as dump_task, including the private project.
                    self.assertEqual(_task_access(task, memo), (
                        can_write, can_approve, self._expected(task, can_write, can_approve),
                    ))

    def test_private_project_stays_unreadable_while_assigned_task_is_projected(self):
        project = self.projects[1].with_user(self.employee)
        self.assertFalse(project.has_access('read'))
        tasks = self.tasks.filtered(lambda task: task.project_id == project).with_user(self.employee)
        memo = {}
        for task in tasks:
            task.check_access('read')
            _project_ref(task.project_id)
            self.assertEqual(_task_access(task, memo), (True, False, self._expected(task, True, False)))
        self.assertFalse(project.has_access('read'))

    def test_each_permission_hook_is_resolved_once_per_project_and_state(self):
        model = type(self.env['project.task'])
        write, approve = model._liwan_can_write, model._liwan_can_decide_state
        calls = Counter()

        def can_write(task):
            calls['write'] += 1
            return write(task)

        def can_approve(task):
            calls['approve'] += 1
            return approve(task)

        for project_count in (1, 12):
            tasks = self.tasks.filtered(lambda task: task.project_id in self.projects[:project_count]).with_user(self.employee)
            memo = {}
            calls.clear()
            with patch.object(model, '_liwan_can_write', can_write), patch.object(model, '_liwan_can_decide_state', can_approve):
                for task in tasks:
                    _project_ref(task.project_id)
                    _task_access(task, memo)
            decisions = project_count * len(API_TO_STATE)
            self.assertEqual(calls, {'write': decisions, 'approve': decisions})

    def test_manager_existence_queries_are_not_duplicated_for_first_state(self):
        model = type(self.env['project.task'])
        search_count = model.search_count
        for project_count in (1, 12):
            tasks = self.tasks.filtered(lambda task: task.project_id in self.projects[:project_count]).with_user(self.employee)
            # Warm fields and record-rule construction; keep the actual ORM
            # contextual manager searches and their SQL in the measured body.
            for task in tasks:
                _project_ref(task.project_id)
                task._liwan_can_write()
                task._liwan_can_decide_state()
                task._liwan_completion_required()
            self.env.flush_all()
            calls = []

            def count(records, *args, **kwargs):
                calls.append(records.ids)
                return search_count(records, *args, **kwargs)

            before = self.cr.sql_log_count
            with patch.object(model, 'search_count', count):
                memo = {}
                for task in tasks:
                    _task_access(task, memo)
            queries = self.cr.sql_log_count - before
            decisions = project_count * len(API_TO_STATE)
            self.assertEqual(len(calls), decisions)
            self.assertGreaterEqual(queries, decisions)
            self.assertLessEqual(queries, decisions + 1)

    def test_homogeneous_page_resolves_each_permission_once_for_twenty_five_projects(self):
        projects = self.projects | self.env['project.project'].create([
            {'name': f'Homogeneous projection {index}', 'company_id': self.env.company.id, 'user_id': self.owner.id}
            for index in range(13)
        ])
        tasks = self.env['project.task'].create([
            {
                'name': f'Homogeneous task {project.id}', 'project_id': project.id,
                'user_ids': [(4, self.employee.id)],
            }
            for project in projects
        ]).with_user(self.employee)
        model = type(tasks)
        write, approve = model._liwan_can_write, model._liwan_can_decide_state
        calls = Counter()

        def can_write(task):
            calls['write'] += 1
            return write(task)

        def can_approve(task):
            calls['approve'] += 1
            return approve(task)

        memo = {}
        with patch.object(model, '_liwan_can_write', can_write), patch.object(model, '_liwan_can_decide_state', can_approve):
            for task in tasks:
                _project_ref(task.project_id)
                _task_access(task, memo)
                _task_access(task, memo)
        self.assertEqual(calls, {'write': 25, 'approve': 25})

    def test_distinct_states_use_their_own_hooks_while_dto_flags_keep_first_task(self):
        model = type(self.env['project.task'])
        first, second = self.tasks[:2].with_user(self.manager)
        self.assertEqual(first.project_id, second.project_id)
        self.assertNotEqual(first.state, second.state)
        for first_flags, second_flags in (
            ((True, False), (False, False)), ((False, False), (True, False)),
            ((True, False), (True, True)), ((True, True), (True, False)),
        ):
            flags = {first.id: first_flags, second.id: second_flags}
            with self.subTest(first=first_flags, second=second_flags), patch.object(
                model, '_liwan_can_write', lambda task: flags[task.id][0],
            ), patch.object(model, '_liwan_can_decide_state', lambda task: flags[task.id][1]):
                memo = {}
                first_result = _task_access(first, memo)
                self.assertEqual(first_result, (*first_flags, self._expected(first, *first_flags)))
                self.assertEqual(_task_access(second, memo), (
                    *first_flags, self._expected(second, *second_flags),
                ))
                # An already projected state keeps its first answer, matching
                # the previous page memo even if a hook later changes.
                flags[first.id] = second_flags
                self.assertEqual(_task_access(first, memo), first_result)

    def test_projection_uses_overridden_permission_hooks_and_copies_memoized_lists(self):
        model = type(self.env['project.task'])
        task = self.tasks[0].with_user(self.manager)
        for write, approve in ((False, False), (False, True), (True, False), (True, True)):
            with self.subTest(write=write, approve=approve), patch.object(
                model, '_liwan_can_write', lambda _task: write,
            ), patch.object(model, '_liwan_can_decide_state', lambda _task: approve):
                memo = {}
                result = _task_access(task, memo)
                expected = self._expected(task, write, approve)
                self.assertEqual(result, (write, approve, expected))
                result[2].clear()
                self.assertEqual(_task_access(task, memo), (write, approve, expected))

    def test_transition_projection_accepts_explicit_flags_without_resolving_again(self):
        model = type(self.env['project.task'])
        task = self.tasks[0].with_user(self.employee)

        def unexpected(_task):
            self.fail('Transition projection resolved a permission that its caller already supplied')

        with patch.object(model, '_liwan_can_write', unexpected), patch.object(model, '_liwan_can_decide_state', unexpected):
            for write, approve in ((False, False), (False, True), (True, False), (True, True)):
                self.assertEqual(
                    task._liwan_allowed_transitions(can_write=write, can_approve=approve),
                    self._expected(task, write, approve),
                )
