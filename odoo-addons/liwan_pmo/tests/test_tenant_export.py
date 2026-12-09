# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'pmo_projects',
    'pmo_stages',
    'pmo_milestones',
    'pmo_project_tasks',
    'pmo_objectives',
    'pmo_baselines',
    'pmo_baseline_tasks',
    'pmo_changes',
    'pmo_stakeholders',
    'pmo_raci',
    'pmo_registers',
    'pmo_finance_entries',
    'pmo_project_types',
    'pmo_owning_units',
    'pmo_change_categories',
)
FORBIDDEN_TIMESHEET_COLUMNS = frozenset({
    'allocated_hours',
    'effective_hours',
    'remaining_hours',
    'subtask_effective_hours',
    'total_hours_spent',
    'timesheet_ids',
})


@tagged('post_install', '-at_install', 'liwan')
class TestPmoTenantExport(TransactionCase):

    def test_pmo_projects_milestones_tasks_and_charters_are_exported(self):
        branch = self.env['res.company'].create({'name': 'Export PMO branch'})
        project = self.env['project.project'].create({
            'name': 'Export PMO Project',
            'company_id': branch.id,
            'liwan_scope': 'Deliver clean export',
        })
        milestone = self.env['project.milestone'].create({
            'name': 'Export Milestone',
            'project_id': project.id,
        })
        task = self.env['project.task'].create({
            'name': 'Export PMO Task',
            'project_id': project.id,
            'company_id': branch.id,
        })
        personal_task = self.env['project.task'].create({
            'name': 'Export Personal Task',
            'project_id': False,
            'company_id': branch.id,
        })
        objective = self.env['liwan.project.objective'].with_company(branch).create({
            'project_id': project.id,
            'goal': 'Complete delivery on time',
        })
        datasets = assert_contribution(self, KEYS, required={
            'pmo_projects': ('id', 'name', 'company_id', 'liwan_charter_state', 'liwan_scope', 'liwan_deliverables'),
            'pmo_stages': ('id', 'name', 'sequence'),
            'pmo_milestones': ('id', 'project_id', 'name', 'deadline', 'liwan_deliverables'),
            'pmo_project_tasks': ('id', 'project_id', 'name', 'stage_id', 'state', 'liwan_deliverables'),
            'pmo_objectives': ('id', 'project_id', 'goal'),
        })
        self.assertIn(project.id, column(datasets['pmo_projects'], rows_of(datasets['pmo_projects']), 'id'))
        self.assertIn(milestone.id, column(datasets['pmo_milestones'], rows_of(datasets['pmo_milestones']), 'id'))
        pmo_task_ids = column(datasets['pmo_project_tasks'], rows_of(datasets['pmo_project_tasks']), 'id')
        self.assertIn(task.id, pmo_task_ids)
        self.assertNotIn(personal_task.id, pmo_task_ids)
        self.assertIn(objective.id, column(datasets['pmo_objectives'], rows_of(datasets['pmo_objectives']), 'id'))
        self.assertTrue(datasets['pmo_projects']['files'])
        self.assertIsNone(datasets['pmo_project_tasks']['files'])
        self.assertTrue(datasets['pmo_project_tasks']['filter']['scope'])

    def test_no_timesheet_models_or_columns_are_exported(self):
        datasets = assert_contribution(self, KEYS)
        for key in KEYS:
            dataset = datasets[key]
            self.assertNotIn('account.analytic.line', dataset['models'])
            overlap = FORBIDDEN_TIMESHEET_COLUMNS.intersection(dataset['header'])
            self.assertFalse(overlap, f'{key} exported timesheet columns: {sorted(overlap)}')
