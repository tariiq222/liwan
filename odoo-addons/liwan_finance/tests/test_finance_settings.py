# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import OUTSIDER_LOGIN, OUTSIDER_PASSWORD
from .oca_common import ASSETS, LiwanFinanceOcaCase
from .write_common import PASSWORD
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.models import finance_settings
from odoo.addons.liwan_finance.models.finance_presets import SECTOR_PRESETS
from odoo.addons.liwan_finance.models.finance_settings import (
    CHOICE_DEFAULTS,
    CHOICE_KEYS,
    MODULE_DEFAULTS,
    MODULE_KEYS,
)
from odoo.addons.liwan_finance.models.tenant_export import SETTINGS_FIELDS
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SETTINGS = '/api/v1/finance/settings'
PRESETS = f'{SETTINGS}/presets'
SECTIONS = '/api/v1/finance/sections'
INVOICES = '/api/v1/finance/invoices'
READER_LOGIN = 'finance_settings_reader'
INVOICES_READER_LOGIN = 'finance_sections_invoices_reader'
MANAGER_ONLY_LOGIN = 'finance_settings_manager'
BRANCH_MANAGER_LOGIN = 'finance_settings_branch_manager'
BOTH_MANAGER_LOGIN = 'finance_settings_both_manager'
SETUP_KEYS = ('finance.setup.read', 'finance.setup.manage')


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceSettings(LiwanFinanceOcaCase):
    """The per-company switches of the optional Finance sections: defaults, writes, rights, switch-off rules, audit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.reader = cls.user_with(READER_LOGIN, ['finance.setup.read'])
        cls.depreciation_profile = cls.asset_profile(cls.company)
        usd = cls.env.ref('base.USD')
        usd.active = True
        cls.env['res.currency.rate'].create({
            'currency_id': usd.id, 'name': '2026-10-01', 'rate': 1 / 3.75, 'company_id': cls.company.id,
        })

    # --- helpers ---------------------------------------------------------------------------------------

    def row(self, company=None):
        return self.env['liwan.finance.settings'].search([('company_id', '=', (company or self.company).id)])

    def read(self):
        result = self.api('GET', SETTINGS)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def write(self, modules, revision=None):
        return self.api('PATCH', SETTINGS, json={'modules': modules, 'revision': revision or self.read()['revision']})

    def write_ok(self, modules):
        result = self.write(modules)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def events(self, company=None):
        return self.env['liwan.finance.audit.event'].search([
            ('company_id', '=', (company or self.company).id), ('action', '=', 'finance_settings_changed'),
        ], order='id')

    def grantee(self, login, granted, member=None):
        """A user who works in ``member`` companies and holds the setup capabilities in ``granted`` only."""
        member = member or granted
        user = new_test_user(
            self.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=member[0].id, company_ids=[Command.set(sum(member, self.env['res.company']).ids)],
        )
        permissions = self.env['liwan.access.permission'].search([('key', 'in', list(SETUP_KEYS))])
        for company in granted:
            role = self.env['liwan.access.role'].with_company(company)._liwan_access_create({
                'key': f'{login}_{company.id}', 'name_ar': login, 'permission_ids': [Command.set(permissions.ids)],
            })
            self.env['liwan.access.assignment']._liwan_access_create({
                'user_id': user.id, 'role_id': role.id, 'company_id': company.id,
            })
        return user

    def branch_of(self, parent, name='Finance Settings Branch'):
        return self.env['res.company'].create({'name': name, 'parent_id': parent.id})

    def switch_to(self, company):
        result = self.api('POST', '/api/v1/me/company', {'company_id': company.id})
        self.assertEqual(result.status_code, 200, result.text)

    def running_asset(self):
        created = self.api('POST', ASSETS, json={
            'profile_id': self.depreciation_profile.id, 'name': 'Meeting table', 'purchase_value': 12000, 'date_start': '2024-01-01',
        })
        self.assertEqual(created.status_code, 201, created.text)
        validated = self.api('POST', f'{ASSETS}/{created.json()["id"]}/validate', json={})
        self.assertEqual(validated.status_code, 200, validated.text)
        return self.env['account.asset'].browse(created.json()['id'])

    def usd_invoice(self):
        return self.posted_invoice(self.invoice_body(currency='USD', invoice_date='2026-10-01', lines=[
            {'name': 'Export service', 'quantity': 1, 'price_unit': 1000, 'tax_ids': []},
        ]))

    # --- defaults and reads ----------------------------------------------------------------------------

    def test_each_switch_starts_at_its_default(self):
        modules = self.read()['modules']
        self.assertEqual(modules, MODULE_DEFAULTS)
        for key, default in MODULE_DEFAULTS.items():
            with self.subTest(key=key):
                self.assertIs(modules[key], default)
                self.assertIs(self.row()[f'module_{key}'], default)

    def test_the_read_carries_the_revision_and_whether_the_caller_may_manage(self):
        self.assert_defaults(1)

    def assert_defaults(self, revision):
        actual = self.read()
        expected = {'modules': MODULE_DEFAULTS, **CHOICE_DEFAULTS, 'can_manage': True, 'revision': revision}
        self.assertEqual({key: actual[key] for key in expected}, expected)

    def test_a_company_without_a_record_reads_the_defaults_and_its_first_write_creates_the_record(self):
        self.row().unlink()
        self.assert_defaults(1)
        self.assertFalse(self.row())
        self.assertEqual(self.write_ok({'cheques': True})['revision'], 2)
        self.assertTrue(self.row().module_cheques)

    def test_a_company_without_a_record_is_gated_by_the_defaults(self):
        self.row().unlink()
        self.assertEqual(self.api('GET', '/api/v1/finance/assets').status_code, 200)
        self.assertFalse(self.row())

    # --- writes ----------------------------------------------------------------------------------------

    def test_each_switch_is_editable(self):
        revision = 1
        for key, default in MODULE_DEFAULTS.items():
            with self.subTest(key=key):
                body = self.write_ok({key: not default})
                revision += 1
                self.assertEqual(body['modules'], {**MODULE_DEFAULTS, key: not default})
                self.assertEqual(body['revision'], revision)
                self.assertEqual(self.read()['modules'][key], not default)
                body = self.write_ok({key: default})
                revision += 1
                self.assertEqual((body['modules'], body['revision']), (MODULE_DEFAULTS, revision))

    def test_several_switches_are_written_together(self):
        body = self.write_ok({'cheques': True, 'approvals': True, 'budgets': False})
        self.assertEqual(body['modules'], {**MODULE_DEFAULTS, 'cheques': True, 'approvals': True, 'budgets': False})
        self.assertEqual(body['revision'], 2)

    def test_a_stale_revision_is_refused_and_changes_nothing(self):
        self.write_ok({'cheques': True})
        result = self.write({'cheques': False}, revision=1)
        self.assertRefused(result, 409, 'conflict')
        self.assertEqual(self.read()['modules']['cheques'], True)
        self.assertEqual(len(self.events()), 1)

    def test_a_write_that_changes_nothing_keeps_the_revision_and_leaves_no_event(self):
        body = self.write_ok({'assets': True, 'recurring': False})
        self.assertEqual(body['revision'], 1)
        self.assertFalse(self.events())

    def test_a_malformed_write_is_refused(self):
        revision = self.read()['revision']
        for payload, field in (
            ({'modules': {'zatca': False}, 'revision': revision}, 'modules.zatca'),
            ({'modules': {'cheques': 'yes'}, 'revision': revision}, 'modules.cheques'),
            ({'modules': {'cheques': 1}, 'revision': revision}, 'modules.cheques'),
            ({'modules': {}, 'revision': revision}, 'modules'),
            ({'modules': ['cheques'], 'revision': revision}, 'modules'),
            ({'modules': {'cheques': True}}, 'revision'),
            ({'modules': {'cheques': True}, 'revision': 0}, 'revision'),
            ({'modules': {'cheques': True}, 'revision': True}, 'revision'),
            ({'modules': {'cheques': True}, 'revision': revision, 'secret': 1}, 'secret'),
            ({'revision': revision}, None),
            ({'statement_locked_lines': 'skip', 'revision': revision}, 'statement_locked_lines'),
            ({'statement_locked_lines': None, 'revision': revision}, 'statement_locked_lines'),
            ({'statement_locked_lines': True, 'revision': revision}, 'statement_locked_lines'),
            ({'locked_depreciation': 'skip', 'revision': revision}, 'locked_depreciation'),
            ({'locked_depreciation': None, 'revision': revision}, 'locked_depreciation'),
            ({'locked_bill_date': 'skip', 'revision': revision}, 'locked_bill_date'),
            ({'locked_bill_date': None, 'revision': revision}, 'locked_bill_date'),
            ({'auto_match_scope': 'always', 'revision': revision}, 'auto_match_scope'),
            ({'auto_match_scope': None, 'revision': revision}, 'auto_match_scope'),
        ):
            with self.subTest(payload=payload):
                self.assertRefused(self.api('PATCH', SETTINGS, json=payload), 422, 'invalid', field)
        self.assert_defaults(revision)

    # --- the locked-lines choice ------------------------------------------------------------------------

    def choose(self, value, revision=None):
        return self.api('PATCH', SETTINGS, json={
            'statement_locked_lines': value, 'revision': revision or self.read()['revision'],
        })

    def test_the_locked_lines_choice_starts_at_refuse_file(self):
        self.assertEqual(self.read()['statement_locked_lines'], 'refuse_file')
        self.assertEqual(self.row().statement_locked_lines, 'refuse_file')

    def test_the_choice_is_written_alone_and_bumps_the_revision(self):
        result = self.choose('import_open_lines')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            (result.json()['statement_locked_lines'], result.json()['modules'], result.json()['revision']),
            ('import_open_lines', MODULE_DEFAULTS, 2),
        )
        self.assertEqual(self.row().statement_locked_lines, 'import_open_lines')

    def test_the_choice_and_the_switches_are_written_together(self):
        result = self.api('PATCH', SETTINGS, json={
            'modules': {'cheques': True}, 'statement_locked_lines': 'import_open_lines', 'revision': 1,
        })
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['modules']['cheques'], body['statement_locked_lines'], body['revision']), (True, 'import_open_lines', 2))

    def test_the_switches_alone_leave_the_choice_as_it_was(self):
        self.choose('import_open_lines')
        self.assertEqual(self.write_ok({'cheques': True})['statement_locked_lines'], 'import_open_lines')

    def test_writing_the_same_choice_keeps_the_revision_and_leaves_no_event(self):
        result = self.choose('refuse_file')
        self.assertEqual((result.status_code, result.json()['revision']), (200, 1))
        self.assertFalse(self.events())

    def test_a_stale_revision_refuses_the_choice(self):
        self.write_ok({'cheques': True})
        self.assertRefused(self.choose('import_open_lines', revision=1), 409, 'conflict')
        self.assertEqual(self.row().statement_locked_lines, 'refuse_file')

    def test_the_choice_is_audited_with_what_it_changed_from_and_to(self):
        self.choose('import_open_lines')
        self.api('PATCH', SETTINGS, json={'modules': {'cheques': True}, 'statement_locked_lines': 'refuse_file', 'revision': 2})
        self.assertEqual(
            [(event.fields_written, event.outcome) for event in self.events()],
            [
                ('statement_locked_lines', 'statement_locked_lines: refuse_file>import_open_lines'),
                ('modules.cheques, statement_locked_lines', 'cheques: false>true; statement_locked_lines: import_open_lines>refuse_file'),
            ],
        )

    def test_a_reader_cannot_change_the_choice(self):
        self.authenticate(READER_LOGIN, PASSWORD)
        self.assertRefused(self.choose('import_open_lines', revision=1), 403, 'forbidden')
        self.assertEqual(self.row().statement_locked_lines, 'refuse_file')
        self.assertFalse(self.events())

    def test_a_branch_manager_without_the_right_in_the_parent_cannot_change_the_choice(self):
        branch = self.branch_of(self.company)
        self.grantee(BRANCH_MANAGER_LOGIN, [branch], member=[self.company, branch])
        self.authenticate(BRANCH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        self.assertRefused(self.choose('import_open_lines'), 403, 'forbidden')
        self.assertEqual(self.row(branch).statement_locked_lines, 'refuse_file')

    def test_a_new_branch_copies_the_choice_and_then_stands_alone(self):
        self.choose('import_open_lines')
        branch = self.branch_of(self.company)
        self.assertEqual(self.row(branch).statement_locked_lines, 'import_open_lines')
        self.choose('refuse_file')
        self.assertEqual(self.row(branch).statement_locked_lines, 'import_open_lines')

    def test_a_branch_without_a_record_gets_the_choice_of_its_parent_on_its_first_write(self):
        branch = self.branch_of(self.company)
        self.choose('import_open_lines')
        self.row(branch).unlink()
        self.grantee(BOTH_MANAGER_LOGIN, [self.company, branch], member=[self.company, branch])
        self.authenticate(BOTH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        self.assertEqual(self.write_ok({'approvals': True})['statement_locked_lines'], 'import_open_lines')

    # --- the bank auto-match scope ----------------------------------------------------------------------

    def scope(self, value, revision=None):
        return self.api('PATCH', SETTINGS, json={'auto_match_scope': value, 'revision': revision or self.read()['revision']})

    def test_the_auto_match_scope_defaults_to_certain_only_and_is_written_audited_and_copied(self):
        self.assertEqual((self.read()['auto_match_scope'], self.row().auto_match_scope), ('certain_only', 'certain_only'))
        result = self.scope('rules_with_review')
        self.assertEqual((result.status_code, result.json()['auto_match_scope']), (200, 'rules_with_review'))
        self.assertEqual(self.row().auto_match_scope, 'rules_with_review')
        self.assertEqual(
            [(event.fields_written, event.outcome) for event in self.events()],
            [('auto_match_scope', 'auto_match_scope: certain_only>rules_with_review; 0 reconcile rules set to manual')],
        )
        self.assertEqual(self.scope('rules_with_review').json()['revision'], 2)
        branch = self.branch_of(self.company)
        self.assertEqual(self.row(branch).auto_match_scope, 'rules_with_review')
        self.scope('certain_only')
        self.assertEqual(self.row(branch).auto_match_scope, 'rules_with_review')

    def test_a_stale_read_or_a_reader_cannot_change_the_auto_match_scope(self):
        self.write_ok({'cheques': True})
        self.assertRefused(self.scope('rules_with_review', revision=1), 409, 'conflict')
        self.authenticate(READER_LOGIN, PASSWORD)
        self.assertRefused(self.scope('rules_with_review'), 403, 'forbidden')
        self.assertEqual(self.row().auto_match_scope, 'certain_only')

    # --- locked_depreciation and locked_bill_date choices -----------------------------------------------

    def test_locked_depreciation_and_bill_date_start_at_defaults_and_patch_independently(self):
        body = self.read()
        self.assertEqual((body['locked_depreciation'], body['locked_bill_date']), ('carry_forward', 'first_open_period'))
        first = self.api('PATCH', SETTINGS, json={'locked_depreciation': 'refuse', 'revision': 1})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual((first.json()['locked_depreciation'], first.json()['locked_bill_date'], first.json()['revision']), ('refuse', 'first_open_period', 2))
        second = self.api('PATCH', SETTINGS, json={'locked_bill_date': 'refuse', 'revision': 2})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual((second.json()['locked_depreciation'], second.json()['locked_bill_date'], second.json()['revision']), ('refuse', 'refuse', 3))
        self.assertRefused(self.api('PATCH', SETTINGS, json={'locked_depreciation': 'carry_forward', 'revision': 2}), 409, 'conflict')
        self.assertRefused(self.api('PATCH', SETTINGS, json={'locked_bill_date': 'first_open_period', 'revision': 2}), 409, 'conflict')
        self.assertEqual(
            [(event.fields_written, event.outcome) for event in self.events()],
            [
                ('locked_depreciation', 'locked_depreciation: carry_forward>refuse'),
                ('locked_bill_date', 'locked_bill_date: first_open_period>refuse'),
            ],
        )

    def test_branch_only_manager_cannot_change_locked_depreciation_or_bill_date(self):
        branch = self.branch_of(self.company)
        self.grantee(BRANCH_MANAGER_LOGIN, [branch], member=[self.company, branch])
        self.authenticate(BRANCH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        self.assertRefused(self.api('PATCH', SETTINGS, json={'locked_depreciation': 'refuse', 'revision': 1}), 403, 'forbidden')
        self.assertRefused(self.api('PATCH', SETTINGS, json={'locked_bill_date': 'refuse', 'revision': 1}), 403, 'forbidden')
        self.assertRefused(self.api('PATCH', SETTINGS, json={'recurring_on_lock': 'next_open_day', 'revision': 1}), 403, 'forbidden')
        self.assertEqual((self.row(branch).locked_depreciation, self.row(branch).locked_bill_date), ('carry_forward', 'first_open_period'))

    def test_new_branch_copies_locked_depreciation_and_bill_date_from_parent(self):
        self.api('PATCH', SETTINGS, json={'locked_depreciation': 'refuse', 'locked_bill_date': 'refuse',
                                         'recurring_on_lock': 'next_open_day', 'revision': 1})
        branch = self.branch_of(self.company)
        self.assertEqual(self.row(branch).recurring_on_lock, 'next_open_day')
        self.assertRefused(self.api('PATCH', SETTINGS, json={'recurring_on_lock': 'refuse_notify', 'revision': 1}), 409, 'conflict')
        self.assertEqual((self.row(branch).locked_depreciation, self.row(branch).locked_bill_date), ('refuse', 'refuse'))
        self.api('PATCH', SETTINGS, json={'locked_depreciation': 'carry_forward', 'locked_bill_date': 'first_open_period', 'revision': 2})
        self.assertEqual((self.row(branch).locked_depreciation, self.row(branch).locked_bill_date), ('refuse', 'refuse'))

    def test_switching_locked_depreciation_to_refuse_is_refused_while_a_draft_ordinary_asset_starts_in_a_locked_period(self):
        self.company.fiscalyear_lock_date = '2026-10-31'
        draft = self.env['account.asset'].with_company(self.company).create({
            'profile_id': self.depreciation_profile.id, 'name': 'Late draft', 'purchase_value': 12000, 'date_start': '2026-10-15',
        })
        # Even a setup-only manager (without finance.assets.read) hits the 422 refusal, never an AccessError.
        self.grantee(MANAGER_ONLY_LOGIN, [self.company], member=[self.company])
        self.authenticate(MANAGER_ONLY_LOGIN, PASSWORD)
        refused = self.api('PATCH', SETTINGS, json={'locked_depreciation': 'refuse', 'revision': 1})
        self.assertRefused(refused, 422, 'assets_draft_in_locked_period', 'locked_depreciation')
        self.assertEqual(self.row().locked_depreciation, 'carry_forward')
        self.assertFalse(self.events())
        # Giving the draft an opening date exempts it, so switching to refuse succeeds; switching back always succeeds.
        draft.write({'liwan_opening_date': '2026-10-31'})
        switched = self.api('PATCH', SETTINGS, json={'locked_depreciation': 'refuse', 'revision': 1})
        self.assertEqual((switched.status_code, switched.json()['locked_depreciation']), (200, 'refuse'), switched.text)
        back = self.api('PATCH', SETTINGS, json={'locked_depreciation': 'carry_forward', 'revision': 2})
        self.assertEqual((back.status_code, back.json()['locked_depreciation']), (200, 'carry_forward'), back.text)

    def test_switching_locked_depreciation_to_refuse_ignores_personal_lock_exception(self):
        self.company.fiscalyear_lock_date = '2026-10-31'
        self.env['account.asset'].with_company(self.company).create({
            'profile_id': self.depreciation_profile.id, 'name': 'Locked Draft', 'purchase_value': 12000, 'date_start': '2026-10-15',
        })
        self.env['account.lock_exception'].create({
            'company_id': self.company.id,
            'user_id': self.manager.id,
            'lock_date_field': 'fiscalyear_lock_date',
            'lock_date': False,
        })
        refused = self.api('PATCH', SETTINGS, json={'locked_depreciation': 'refuse', 'revision': 1})
        self.assertRefused(refused, 422, 'assets_draft_in_locked_period', 'locked_depreciation')
        self.assertEqual(self.row().locked_depreciation, 'carry_forward')

    def test_tenant_export_settings_dataset_includes_all_choice_fields(self):
        datasets = {item['key']: item for item in self.env['liwan.tenant.export.hooks']._liwan_export_datasets()}
        self.assertIn('finance_settings', datasets)
        for key in CHOICE_KEYS:
            self.assertIn(key, SETTINGS_FIELDS)

    # --- who may read and write ------------------------------------------------------------------------

    def test_a_reader_reads_but_cannot_write_or_see_the_presets(self):
        self.authenticate(READER_LOGIN, PASSWORD)
        body = self.read()
        self.assertEqual((body['modules'], body['can_manage']), (MODULE_DEFAULTS, False))
        self.assertRefused(self.write({'cheques': True}, revision=1), 403, 'forbidden')
        self.assertRefused(self.api('GET', PRESETS), 403, 'forbidden')
        self.assertFalse(self.row().module_cheques)

    def test_a_user_without_the_setup_capability_reads_nothing(self):
        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        self.assertRefused(self.api('GET', SETTINGS), 403, 'forbidden')
        self.assertRefused(self.write({'cheques': True}, revision=1), 403, 'forbidden')
        self.assertRefused(self.api('GET', PRESETS), 403, 'forbidden')

    def test_a_branch_manager_without_the_right_in_the_parent_reads_but_cannot_write(self):
        branch = self.branch_of(self.company)
        self.grantee(BRANCH_MANAGER_LOGIN, [branch], member=[self.company, branch])
        self.authenticate(BRANCH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        body = self.read()
        self.assertEqual((body['modules'], body['can_manage']), (MODULE_DEFAULTS, False))
        self.assertRefused(self.write({'cheques': True}), 403, 'forbidden')
        self.assertFalse(self.row(branch).module_cheques)
        self.assertFalse(self.events(branch))

    def test_a_branch_manager_with_the_right_in_both_companies_writes_the_branch_only(self):
        branch = self.branch_of(self.company)
        self.grantee(BOTH_MANAGER_LOGIN, [self.company, branch], member=[self.company, branch])
        self.authenticate(BOTH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        self.assertTrue(self.read()['can_manage'])
        self.assertEqual(self.write_ok({'cheques': True})['modules']['cheques'], True)
        self.assertTrue(self.row(branch).module_cheques)
        self.assertFalse(self.row(self.company).module_cheques)

    def test_own_posting_policy_requires_confirmation_and_preserves_dormant_values(self):
        branch = self.branch_of(self.company)
        self.grantee(BOTH_MANAGER_LOGIN, [self.company, branch], member=[self.company, branch])
        self.authenticate(BOTH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        inherited = self.read()
        self.assertTrue(inherited['policy_read_only'])
        self.assertEqual(inherited['policy_source']['id'], self.company.id)

        def apply(status, **params):
            body = self.read()
            result = self.api('PATCH', SETTINGS, json={
                'revision': body['revision'], 'effective_source_revision': body['effective_source_revision'], **params,
            })
            self.assertEqual(result.status_code, status, result.text)
            return result.json()

        apply(422, approved_invoice_max_age_days=2)
        apply(422, branch_policy='own')
        own = apply(200, branch_policy='own', confirm_own=True, approved_invoice_max_age_days=2)
        self.assertFalse(own['policy_read_only'])
        self.assertEqual(own['policy_source']['id'], branch.id)
        with patch.object(finance_settings, 'lock', wraps=finance_settings.lock) as locked:
            again = apply(200, branch_policy='inherit_parent')
        rows = locked.call_args_list[0].args[0].with_env(self.env)
        self.assertEqual(set(rows.company_id.ids), {self.company.id, branch.id})
        self.assertEqual(again['own_policy']['approved_invoice_max_age_days'], 2)
        self.assertIsNone(again['approved_invoice_max_age_days'])
        restored = apply(200, branch_policy='own', confirm_own=True)
        self.assertEqual(restored['approved_invoice_max_age_days'], 2)

    def test_a_grant_held_only_in_a_branch_does_not_open_the_parent_settings(self):
        branch = self.branch_of(self.company)
        self.grantee(BRANCH_MANAGER_LOGIN, [branch], member=[self.company, branch])
        self.authenticate(BRANCH_MANAGER_LOGIN, PASSWORD)
        self.assertRefused(self.api('GET', SETTINGS), 403, 'forbidden')
        self.assertRefused(self.write({'cheques': True}, revision=1), 403, 'forbidden')

    # --- the sections route ----------------------------------------------------------------------------

    def test_a_finance_reader_without_the_setup_right_reads_the_switches_alone(self):
        self.write_ok({'budgets': False, 'cheques': True})
        self.user_with(INVOICES_READER_LOGIN, ['finance.invoices.read'])
        self.authenticate(INVOICES_READER_LOGIN, PASSWORD)
        result = self.api('GET', SECTIONS)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {'modules': {**MODULE_DEFAULTS, 'budgets': False, 'cheques': True}})
        self.assertRefused(self.api('GET', SETTINGS), 403, 'forbidden')

    def test_the_switches_are_read_in_the_working_company(self):
        branch = self.branch_of(self.company)
        self.grantee(BOTH_MANAGER_LOGIN, [self.company, branch], member=[self.company, branch])
        self.authenticate(BOTH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        self.write_ok({'cheques': True})
        self.assertTrue(self.api('GET', SECTIONS).json()['modules']['cheques'])
        self.switch_to(self.company)
        self.assertFalse(self.api('GET', SECTIONS).json()['modules']['cheques'])

    def test_a_user_without_a_finance_capability_can_read_only_the_switches(self):
        self.write_ok({'analytic': False})
        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        result = self.api('GET', SECTIONS)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {'modules': {**MODULE_DEFAULTS, 'analytic': False}})
        self.assertRefused(self.api('GET', SETTINGS), 403, 'forbidden')

    def test_anonymous_cannot_read_the_switches(self):
        self.authenticate(None, None)
        result = self.api('GET', SECTIONS)
        self.assertEqual(result.status_code, 401, result.text)
        self.assertNotIn('modules', result.json())

    def test_a_missing_entitlement_closes_the_switches_route_too(self):
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        self.assertRefused(self.api('GET', SECTIONS), 403, 'feature_not_included')

    # --- audit -----------------------------------------------------------------------------------------

    def test_a_change_is_audited_with_what_it_changed_from_and_to(self):
        self.write_ok({'cheques': True, 'assets': False})
        self.write_ok({'cheques': False})
        events = self.events()
        self.assertEqual(
            [(event.fields_written, event.outcome, event.res_model, event.res_id) for event in events],
            [
                ('modules.assets, modules.cheques', 'cheques: false>true; assets: true>false', 'liwan.finance.settings', self.row().id),
                ('modules.cheques', 'cheques: true>false', 'liwan.finance.settings', self.row().id),
            ],
        )
        self.assertEqual({event.create_uid for event in events}, {self.manager})

    def test_a_refused_write_leaves_no_event_and_no_revision(self):
        self.running_asset()
        self.assertRefused(self.write({'assets': False}), 422, 'assets_running', 'modules.assets')
        self.assertRefused(self.write({'cheques': True}, revision=7), 409, 'conflict')
        self.assertFalse(self.events())
        self.assertEqual(self.read()['revision'], 1)

    # --- switch-off rules ------------------------------------------------------------------------------

    def test_assets_cannot_be_switched_off_while_an_asset_is_running(self):
        asset = self.running_asset()
        self.assertEqual(asset.state, 'open')
        self.assertRefused(self.write({'assets': False, 'cheques': True}), 422, 'assets_running', 'modules.assets')
        # The refusal is the whole write: the other switch of the request did not change either.
        self.assertEqual(self.read()['modules'], MODULE_DEFAULTS)

    def test_assets_switch_off_once_no_asset_is_running_and_the_data_stays(self):
        asset = self.running_asset()
        asset.write({'state': 'close'})
        self.assertFalse(self.write_ok({'assets': False})['modules']['assets'])
        self.assertTrue(asset.exists())
        self.assertEqual(self.api('GET', ASSETS).json()['code'], 'module_disabled')
        self.assertTrue(self.write_ok({'assets': True})['modules']['assets'])
        self.assertEqual(self.api('GET', ASSETS).json()['total'], 1)

    def test_a_draft_asset_does_not_hold_assets_on(self):
        created = self.api('POST', ASSETS, json={
            'profile_id': self.depreciation_profile.id, 'name': 'Draft desk', 'purchase_value': 500, 'date_start': '2026-01-01',
        })
        self.assertEqual(created.status_code, 201, created.text)
        self.assertFalse(self.write_ok({'assets': False})['modules']['assets'])

    def test_multi_currency_cannot_be_switched_off_with_an_open_foreign_currency_item(self):
        invoice = self.usd_invoice()
        self.assertRefused(
            self.write({'multi_currency': False}), 422, 'foreign_currency_items_open', 'modules.multi_currency',
        )
        self.assertTrue(self.read()['modules']['multi_currency'])
        self.assertFalse(self.events())
        # Once nothing foreign is open the switch goes off, and the invoice (data) stays.
        move = self.env['account.move'].browse(invoice['id'])
        move.button_draft()
        move.button_cancel()
        self.assertFalse(self.write_ok({'multi_currency': False})['modules']['multi_currency'])
        self.assertTrue(move.exists())

    def test_assets_cannot_be_switched_off_while_a_draft_vendor_bill_carries_an_asset_profile(self):
        bill = self.api('POST', INVOICES, json=self.bill_body(lines=[{
            'name': 'Meeting table', 'quantity': 1, 'price_unit': 12000, 'account_id': self.account('106002').id,
            'asset_profile_id': self.depreciation_profile.id,
        }]))
        self.assertEqual(bill.status_code, 201, bill.text)
        self.assertRefused(self.write({'assets': False}), 422, 'assets_in_draft_bills', 'modules.assets')
        self.assertTrue(self.read()['modules']['assets'])
        self.assertFalse(self.events())
        deleted = self.api('DELETE', f'{INVOICES}/{bill.json()["id"]}')
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertFalse(self.write_ok({'assets': False})['modules']['assets'])

    def test_a_draft_bill_without_an_asset_profile_does_not_hold_assets_on(self):
        bill = self.api('POST', INVOICES, json=self.bill_body())
        self.assertEqual(bill.status_code, 201, bill.text)
        self.assertFalse(self.write_ok({'assets': False})['modules']['assets'])

    def test_multi_currency_cannot_be_switched_off_while_a_draft_is_in_a_foreign_currency(self):
        draft = self.api('POST', INVOICES, json=self.invoice_body(currency='USD', invoice_date='2026-10-01'))
        self.assertEqual(draft.status_code, 201, draft.text)
        self.assertRefused(self.write({'multi_currency': False}), 422, 'foreign_currency_drafts', 'modules.multi_currency')
        self.assertTrue(self.read()['modules']['multi_currency'])
        self.assertFalse(self.events())
        deleted = self.api('DELETE', f'{INVOICES}/{draft.json()["id"]}')
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertFalse(self.write_ok({'multi_currency': False})['modules']['multi_currency'])

    def test_multi_currency_cannot_be_switched_off_while_an_active_journal_is_in_a_foreign_currency(self):
        journal = self.env['account.journal'].create({
            'name': 'Dollar memo', 'code': 'USDM', 'type': 'general', 'company_id': self.company.id,
            'currency_id': self.env.ref('base.USD').id,
        })
        self.assertRefused(self.write({'multi_currency': False}), 422, 'foreign_currency_journals', 'modules.multi_currency')
        self.assertTrue(self.read()['modules']['multi_currency'])
        self.assertFalse(self.events())
        journal.active = False
        self.assertFalse(self.write_ok({'multi_currency': False})['modules']['multi_currency'])
        self.assertTrue(journal.exists())

    def test_multi_currency_cannot_be_switched_off_while_an_active_account_is_in_a_foreign_currency(self):
        account = self.env['account.account'].create({
            'code': '199901', 'name': 'Dollar cash', 'account_type': 'asset_current',
            'company_ids': [Command.link(self.company.id)], 'currency_id': self.env.ref('base.USD').id,
        })
        self.assertRefused(self.write({'multi_currency': False}), 422, 'foreign_currency_accounts', 'modules.multi_currency')
        self.assertTrue(self.read()['modules']['multi_currency'])
        self.assertFalse(self.events())
        account.active = False
        self.assertFalse(self.write_ok({'multi_currency': False})['modules']['multi_currency'])
        self.assertTrue(account.exists())

    def test_a_journal_or_account_in_the_company_currency_does_not_hold_multi_currency_on(self):
        currency = self.company.currency_id
        self.env['account.journal'].create({
            'name': 'Riyal bank', 'code': 'SARB', 'type': 'bank', 'company_id': self.company.id, 'currency_id': currency.id,
        })
        self.env['account.account'].create({
            'code': '199902', 'name': 'Riyal cash', 'account_type': 'asset_current',
            'company_ids': [Command.link(self.company.id)], 'currency_id': currency.id,
        })
        self.assertFalse(self.write_ok({'multi_currency': False})['modules']['multi_currency'])

    def test_a_draft_in_the_company_currency_does_not_hold_multi_currency_on(self):
        draft = self.api('POST', INVOICES, json=self.invoice_body())
        self.assertEqual(draft.status_code, 201, draft.text)
        self.assertFalse(self.write_ok({'multi_currency': False})['modules']['multi_currency'])

    def test_multi_currency_switches_off_with_company_currency_items_only(self):
        self.posted_invoice()
        self.assertFalse(self.write_ok({'multi_currency': False})['modules']['multi_currency'])

    def test_budgets_and_analytic_switch_off_with_data_and_the_data_stays(self):
        budget = self.env['mis.budget.by.account'].create({
            'name': 'Kept budget', 'date_from': '2026-01-01', 'date_to': '2026-12-31', 'company_id': self.company.id,
        })
        plan = self.env['account.analytic.plan'].create({'name': 'Kept plan'})
        analytic = self.env['account.analytic.account'].create({
            'name': 'Kept cost center', 'plan_id': plan.id, 'company_id': self.company.id,
        })
        body = self.write_ok({'budgets': False, 'analytic': False})
        self.assertEqual((body['modules']['budgets'], body['modules']['analytic']), (False, False))
        self.assertTrue(budget.exists() and analytic.exists())
        body = self.write_ok({'budgets': True, 'analytic': True})
        self.assertEqual((body['modules']['budgets'], body['modules']['analytic']), (True, True))
        self.assertIn(budget.id, [item['id'] for item in self.api('GET', '/api/v1/finance/budgets').json()['items']])

    def test_the_sections_without_a_feature_yet_switch_freely(self):
        for key in ('recurring', 'cheques', 'approvals'):
            with self.subTest(key=key):
                self.assertTrue(self.write_ok({key: True})['modules'][key])
                self.assertFalse(self.write_ok({key: False})['modules'][key])

    # --- branches and companies ------------------------------------------------------------------------

    def test_a_new_branch_starts_with_a_copy_of_its_parent_and_then_stands_alone(self):
        self.write_ok({'cheques': True, 'budgets': False})
        branch = self.branch_of(self.company)
        copied = self.row(branch)
        self.assertEqual(
            {key: copied[f'module_{key}'] for key in MODULE_KEYS}, {**MODULE_DEFAULTS, 'cheques': True, 'budgets': False},
        )
        self.assertEqual(copied.revision, 1)
        self.write_ok({'cheques': False})
        self.assertTrue(self.row(branch).module_cheques)

    def test_a_company_created_by_a_user_without_a_finance_capability_gets_its_record_too(self):
        creator = new_test_user(
            self.env, login='finance_settings_creator', groups='liwan_core.group_vendor_support',
        )
        self.assertFalse(self.env['liwan.finance.settings'].with_user(creator).has_access('create'))
        root = self.env['res.company'].with_user(creator).create({'name': 'Finance Settings Created Root'})
        self.assertEqual(root.env.user, creator)
        self.assertEqual((self.row(root).revision, self.row(root).module_cheques), (1, False))
        self.assertEqual({key: self.row(root)[f'module_{key}'] for key in MODULE_KEYS}, MODULE_DEFAULTS)

    def test_a_branch_created_with_a_parent_of_non_default_values_copies_them(self):
        self.write_ok({'cheques': True, 'budgets': False})
        branch = self.branch_of(self.company, 'Finance Settings Copy Branch')
        self.assertEqual(
            {key: self.row(branch)[f'module_{key}'] for key in MODULE_KEYS}, {**MODULE_DEFAULTS, 'cheques': True, 'budgets': False},
        )

    def test_a_branch_created_through_the_administrator_flow_copies_its_parent(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        # Fixture-only conversion (as the Documents branch test): the administrator creates a branch only outside SaaS.
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='non_saas', entitlement_source='local_policy', "
            'valid_until=NULL WHERE id=%s', [profile.id],
        )
        profile.invalidate_recordset()
        profile.with_context(**{OPERATOR_CONTEXT: True}).write(
            {'features': {**profile.features, 'branches.extra_limit': 2}},
        )
        root = profile.root_company_id
        self.env['liwan.finance.settings']._liwan_ensure(root).write({'module_recurring': True})
        admin = new_test_user(
            self.env, login='finance_settings_branch_admin', groups='base.group_user',
            company_id=root.id, company_ids=[Command.set(root.ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': admin.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': root.id,
        })
        service = self.env['liwan.entitlement.service'].with_user(admin).with_company(root)
        branch = service._liwan_create_branch('Finance settings branch')
        created = self.row(branch)
        self.assertTrue(created.module_recurring)
        self.assertEqual(created.revision, 1)

    def test_a_branch_without_a_record_gets_its_parents_values_on_its_first_write(self):
        branch = self.branch_of(self.company)
        self.write_ok({'cheques': True})
        self.row(branch).unlink()
        self.grantee(BOTH_MANAGER_LOGIN, [self.company, branch], member=[self.company, branch])
        self.authenticate(BOTH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        self.assertEqual(self.write_ok({'approvals': True})['modules'], {**MODULE_DEFAULTS, 'cheques': True, 'approvals': True})

    def test_a_branch_without_a_record_reads_its_parents_values(self):
        branch = self.branch_of(self.company)
        self.write_ok({'cheques': True, 'budgets': False})
        self.choose('import_open_lines')
        self.row(branch).unlink()
        self.grantee(BOTH_MANAGER_LOGIN, [self.company, branch], member=[self.company, branch])
        self.authenticate(BOTH_MANAGER_LOGIN, PASSWORD)
        self.switch_to(branch)
        body = self.read()
        self.assertEqual(body['modules'], {**MODULE_DEFAULTS, 'cheques': True, 'budgets': False})
        self.assertEqual((body['statement_locked_lines'], body['revision']), ('import_open_lines', 1))
        self.assertEqual(self.api('GET', SECTIONS).json()['modules'], body['modules'])
        self.assertFalse(self.row(branch))

    def test_a_branch_without_a_record_reads_its_closest_ancestor_with_one(self):
        branch = self.branch_of(self.company)
        sub_branch = self.branch_of(branch, name='Finance Settings Sub Branch')
        self.write_ok({'cheques': True})
        self.row(branch).unlink()
        self.row(sub_branch).unlink()
        self.assertTrue(self.env['liwan.finance.settings']._liwan_modules(sub_branch)['cheques'])

    def test_one_company_never_reads_or_changes_the_settings_of_another(self):
        self.write_ok({'cheques': True})
        self.assertTrue(self.row(self.company).module_cheques)
        self.assertFalse(self.row(self.other_company).module_cheques)
        visible = self.env['liwan.finance.settings'].with_user(self.manager).with_company(self.company).search([])
        self.assertEqual(visible.company_id, self.company)

    # --- presets ---------------------------------------------------------------------------------------

    def test_the_presets_name_the_sectors_and_the_switches_they_write(self):
        result = self.api('GET', PRESETS)
        self.assertEqual(result.status_code, 200, result.text)
        items = {item['key']: item for item in result.json()['items']}
        self.assertEqual(list(items), ['services', 'trading', 'contracting', 'import_distribution'])
        self.assertEqual(result.json()['total'], 4)
        self.assertEqual(
            {key: item['values']['modules']['cheques'] for key, item in items.items()},
            {'services': False, 'trading': True, 'contracting': True, 'import_distribution': True},
        )
        for key, item in items.items():
            with self.subTest(key=key):
                self.assertTrue(item['values']['modules']['multi_currency'])
                keys = {'modules', 'cheques_postdated', 'credit_limit_mode'}
                self.assertEqual(set(item['values']), keys if key == 'services' else keys | {'policy', 'credit_open_cheques'})
                self.assertEqual(item['values'], SECTOR_PRESETS[key])
        # Services leave the defaults as they are; the others also switch cheques on.
        self.assertEqual({key: item['matches'] for key, item in items.items()}, {
            'services': True, 'trading': False, 'contracting': False, 'import_distribution': False,
        })

    def test_applying_a_preset_is_an_ordinary_write_and_it_then_matches(self):
        trading = next(item for item in self.api('GET', PRESETS).json()['items'] if item['key'] == 'trading')
        body = self.api('PATCH', SETTINGS, json={'revision': 1, **trading['values']}).json()
        self.assertTrue(body['modules']['cheques'])
        self.assertEqual(body['cheques_postdated'], 'on')
        self.assertEqual(body['credit_limit_mode'], 'block')
        after = {item['key']: item['matches'] for item in self.api('GET', PRESETS).json()['items']}
        self.assertEqual(after, {'services': False, 'trading': True, 'contracting': False, 'import_distribution': True})

    # --- AI tool ---------------------------------------------------------------------------------------

    def test_the_ai_agent_reads_the_settings_with_the_setup_capability(self):
        tool = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()['finance.get_settings']
        self.assertEqual((tool['kind'], tool['capability']), ('read', 'finance.setup.read'))
        self.assertEqual(tool['route'], {'method': 'GET', 'path': SETTINGS})
        self.assertEqual(tool['result_summary'], [*(f'modules.{key}' for key in MODULE_KEYS), *CHOICE_KEYS,
                                                 'credit_limit_mode', 'account_default_credit_limit',
                                                 'approved_invoice_max_age_days', 'policy', 'policy_inherited'])
