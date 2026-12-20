# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from .tenant_export_columns import ADDED
from odoo.addons.liwan_api.models.tenant_export_archive import uncovered_models
from odoo.addons.liwan_api.models.tenant_export_hooks import FEATURES_CONTEXT
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_columns_pinned,
    assert_contribution,
    column,
    datasets_by_key,
    rows_of,
)
from odoo.addons.liwan_hr.models.tenant_export import (
    COMPENSATION_MODELS,
    PRIVATE_HR_MODELS,
    WARNING_MODELS,
)

KEYS = (
    'hr_departments',
    'hr_jobs',
    'hr_employees',
    'hr_leave_types',
    'hr_leaves',
    'hr_leave_allocations',
    'hr_leave_cancellations',
    'hr_warning_types',
    'hr_onboarding_runs',
    'hr_offboarding_runs',
    'hr_leave_settings',
    'hr_shift_settings',
    'hr_warning_settings',
    'hr_expense_categories',
    'hr_expense_settings',
    'hr_expense_claims',
    'hr_expense_lines',
    'hr_custody',
    'hr_custody_returns',
)
FORBIDDEN_PAYROLL_MODELS = frozenset({
    *COMPENSATION_MODELS,
    *PRIVATE_HR_MODELS,
    'hr.payslip',
    'hr.payslip.line',
    'hr.payslip.input',
    'hr.payslip.run',
    'hr.version',
})
FORBIDDEN_EMPLOYEE_COLUMNS = frozenset({
    'bank_account_ids',
    'primary_bank_account_id',
    'is_trusted_bank_account',
    'has_multiple_bank_accounts',
    'salary_distribution',
    'wage',
    'basic_wage',
    'housing_allowance',
    'transport_allowance',
    'other_allowance',
    'iban',
    'bank_id',
    'gosi_number',
    'ssnid',
    'passport_id',
    'identification_id',
    'pin',
    'barcode',
    'private_email',
    'private_phone',
})


@tagged('post_install', '-at_install', 'liwan')
class TestHrTenantExport(TransactionCase):

    def test_the_columns_this_addon_adds_to_the_export_are_pinned(self):
        assert_columns_pinned(self, ADDED, added=True)

    def test_non_payroll_hr_datasets_are_exported_across_companies(self):
        branch = self.env['res.company'].create({'name': 'Export HR branch'})
        department = self.env['hr.department'].create({'name': 'Export HR Dept', 'company_id': branch.id})
        job = self.env['hr.job'].create({'name': 'Export HR Role', 'company_id': branch.id, 'department_id': department.id})
        employee = self.env['hr.employee'].create({
            'name': 'Export HR Employee',
            'company_id': branch.id,
            'department_id': department.id,
            'job_id': job.id,
            'work_email': 'export.hr@example.test',
        })
        leave_type = self.env['hr.leave.type'].create({
            'name': 'Export Annual Leave',
            'company_id': branch.id,
            'requires_allocation': False,
        })
        datasets = assert_contribution(self, KEYS, required={
            'hr_departments': ('id', 'name', 'company_id', 'manager_id'),
            'hr_jobs': ('id', 'name', 'company_id', 'department_id'),
            'hr_employees': ('id', 'name', 'company_id', 'department_id', 'job_id', 'work_email'),
            'hr_leave_types': ('id', 'name', 'company_id', 'requires_allocation'),
            'hr_leaves': ('id', 'employee_id', 'holiday_status_id', 'state', 'number_of_days'),
            'hr_leave_allocations': ('id', 'employee_id', 'holiday_status_id', 'number_of_days'),
        })
        self.assertIn(department.id, column(datasets['hr_departments'], rows_of(datasets['hr_departments']), 'id'))
        self.assertIn(job.id, column(datasets['hr_jobs'], rows_of(datasets['hr_jobs']), 'id'))
        self.assertIn(employee.id, column(datasets['hr_employees'], rows_of(datasets['hr_employees']), 'id'))
        self.assertIn(leave_type.id, column(datasets['hr_leave_types'], rows_of(datasets['hr_leave_types']), 'id'))

    def test_onboarding_and_offboarding_runs_are_each_exported_by_their_own_read_gate(self):
        """The routes check ``hr.onboarding`` and ``hr.offboarding`` apart, so the export does too: one dataset each."""
        employee = self.env['hr.employee'].create({'name': 'Export lifecycle employee'})
        runs = {}
        for purpose in ('onboarding', 'offboarding'):
            plan = self.env['mail.activity.plan'].create({
                'name': f'Export {purpose} plan', 'res_model': 'hr.employee', 'hr_purpose': purpose,
                'company_id': employee.company_id.id,
            })
            runs[purpose] = self.env['liwan.hr.plan.run'].create({
                'employee_id': employee.id, 'plan_id': plan.id, 'plan_date': '2026-12-01',
            })
        datasets = datasets_by_key(self.env)
        for purpose, other in (('onboarding', 'offboarding'), ('offboarding', 'onboarding')):
            dataset = datasets[f'hr_{purpose}_runs']
            ids = column(dataset, rows_of(dataset), 'id')
            self.assertIn(runs[purpose].id, ids)
            self.assertNotIn(runs[other].id, ids)
        hooks = self.env['liwan.tenant.export.hooks']
        features = {**hooks._liwan_export_features(), 'hr.enabled': True, 'hr.onboarding': True, 'hr.offboarding': False}
        fixed = hooks.with_context(**{FEATURES_CONTEXT: features})
        self.assertTrue(fixed._liwan_export_dataset_open(datasets['hr_onboarding_runs']))
        self.assertFalse(fixed._liwan_export_dataset_open(datasets['hr_offboarding_runs']))

    def test_payroll_compensation_bank_and_eos_data_are_strictly_excluded(self):
        datasets = assert_contribution(self, KEYS)
        hr_datasets = [dataset for dataset in datasets.values() if dataset['app'] == 'hr']
        self.assertTrue(hr_datasets)
        for dataset in hr_datasets:
            self.assertFalse(
                FORBIDDEN_PAYROLL_MODELS.intersection(dataset['models']),
                f'{dataset["key"]} must not export payroll/compensation models: {dataset["models"]}',
            )
            overlap = FORBIDDEN_EMPLOYEE_COLUMNS.intersection(dataset['header'])
            self.assertFalse(overlap, f'{dataset["key"]} must not export sensitive columns: {sorted(overlap)}')
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        for model_name in COMPENSATION_MODELS:
            self.assertEqual(technical[model_name], 'compensation', model_name)
        for model_name in PRIVATE_HR_MODELS:
            self.assertEqual(technical[model_name], 'private_hr', model_name)
        self.assertEqual(technical['liwan.hr.audit.event'], 'log')
        self.assertEqual(technical['liwan.hr.audit.change'], 'log')

        covered = {model for dataset in datasets.values() for model in dataset['models']}
        hr_uncovered = next(
            (group['models'] for group in uncovered_models(self.env, covered, technical) if group['owner'] == 'liwan_hr'),
            [],
        )
        not_covered = [item['model'] for item in hr_uncovered if item['reason'] == 'not_covered']
        self.assertEqual(not_covered, [], f'liwan_hr models left not_covered: {not_covered}')

    def test_disciplinary_warnings_and_insurance_are_listed_as_private_hr_not_exported(self):
        datasets = assert_contribution(self, KEYS)
        exported = {model for dataset in datasets.values() for model in dataset['models']}
        self.assertEqual(WARNING_MODELS, ('liwan.hr.warning',))
        self.assertFalse(exported.intersection(PRIVATE_HR_MODELS), sorted(exported.intersection(PRIVATE_HR_MODELS)))
        self.assertNotIn('hr_warnings', datasets)
        # Warning types and the warning settings are configuration, not disciplinary records: they stay exported.
        self.assertIn('liwan.hr.warning.type', exported)
        self.assertIn('liwan.hr.warning.settings', exported)
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        listed = {
            item['model']: item
            for group in uncovered_models(self.env, exported, technical)
            for item in group['models']
        }
        for model_name in PRIVATE_HR_MODELS:
            self.assertEqual(listed[model_name]['reason'], 'private_hr', model_name)
            self.assertIn('warnings', listed[model_name]['text'], model_name)
