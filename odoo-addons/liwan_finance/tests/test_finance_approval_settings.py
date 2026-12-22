# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo import Command
from odoo.exceptions import AccessError
from odoo.models import Model
from odoo.tests import tagged

from .write_common import LiwanFinanceWriteCase

SETTINGS = '/api/v1/finance/settings'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceApprovalSettings(LiwanFinanceWriteCase):
    def read(self):
        answer = self.api('GET', SETTINGS)
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    def patch_settings(self, status=200, **data):
        answer = self.api('PATCH', SETTINGS, json={'revision': self.read()['revision'], **data})
        self.assertEqual(answer.status_code, status, answer.text)
        return answer.json()

    def test_defaults_null_zero_omission_and_revision(self):
        data = self.read()
        self.assertEqual(data['payment_posting_mode'], 'immediate')
        self.assertEqual(data['branch_policy'], 'inherit_parent')
        self.assertIsNone(data['approved_invoice_max_age_days'])
        self.assertLessEqual({'customer_invoice', 'vendor_bill', 'entry', 'payment'}, data['policy'].keys())
        for key, row in data['policy'].items():
            values = {'threshold': 0, 'approval': 'off', 'process_id': None, 'segregation': 'off'}
            if key == 'customer_invoice':
                values['invoice_date_on_post'] = 'keep'
            self.assertEqual(row, values)
        self.assertEqual(self.patch_settings(approved_invoice_max_age_days=None), data)
        changed = self.patch_settings(approved_invoice_max_age_days=0)
        self.assertEqual(changed['approved_invoice_max_age_days'], 0)
        self.assertEqual(changed['revision'], data['revision'] + 1)
        self.patch_settings(409, effective_source_revision=data['effective_source_revision'], approved_invoice_max_age_days=None)
        self.assertEqual(self.patch_settings(modules={'approvals': True})['approved_invoice_max_age_days'], 0)
        self.assertIsNone(self.patch_settings(approved_invoice_max_age_days=None)['approved_invoice_max_age_days'])

    def test_atomic_payment_conflict_and_audit(self):
        data = self.read()
        change = dict(modules={'approvals': True}, policy={'payment': {'segregation': 'creator_cannot_post'}})
        self.assertEqual(self.patch_settings(422, **change)['field'], 'payment_posting_mode')
        self.assertEqual(self.read(), data)
        result = self.patch_settings(payment_posting_mode='draft_then_post', **change)
        self.assertEqual(result['revision'], data['revision'] + 1)
        self.assertEqual(result, self.patch_settings(**change))
        event = self.env['liwan.finance.audit.event'].search([
            ('company_id', '=', self.company.id), ('action', '=', 'finance_settings_changed'),
        ], order='id desc', limit=1)
        self.assertIn('off>creator_cannot_post', event.outcome)
        self.assertEqual(self.patch_settings(modules={'approvals': False})['payment_posting_mode'], 'draft_then_post')
        self.patch_settings(payment_posting_mode='immediate')
        self.patch_settings(422, modules={'approvals': True})

    def test_invalid_patch_is_atomic(self):
        baseline = self.read()
        for key, value in [('approval', 'always'), ('approval', 'other'), ('segregation', 'create_approve_post'),
                           ('process_id', False), ('threshold', True), ('threshold', -1), ('threshold', '1'),
                           ('threshold', 1.111), ('invoice_date_on_post', 'keep'), ('company_id', self.company.id)]:
            with self.subTest(key=key, value=value):
                self.patch_settings(422, modules={'approvals': True}, policy={'entry': {key: value}})
                self.assertEqual(self.read(), baseline)
        for value in (True, -1, '0', 1.5):
            self.patch_settings(422, approved_invoice_max_age_days=value)
        self.patch_settings(422, policy={'not_installed': {'threshold': 1}})
        self.patch_settings(422, branch_policy='other')
        self.patch_settings(422, payment_posting_mode='later')

    def test_provisioning_and_inheritance_are_live(self):
        branch = self.env['res.company'].create({'name': 'Approvals branch', 'parent_id': self.company.id})
        child = self.env['res.company'].create({'name': 'Approvals leaf', 'parent_id': branch.id})
        settings = self.env['liwan.finance.settings']
        self.patch_settings(policy={'vendor_bill': {'segregation': 'creator_cannot_post'}}, payment_posting_mode='draft_then_post')
        self.assertEqual(settings._liwan_effective(child).company_id, self.company)
        self.assertEqual(settings._liwan_choice('payment_posting_mode', child), 'draft_then_post')
        self.assertFalse(settings._liwan_module_enabled('approvals', child))
        rows = settings._liwan_row(child).policy_ids
        self.assertEqual(len(rows), len(self.env['account.move']._liwan_policy_kinds()))
        with self.assertRaises(AccessError):
            rows.write({'threshold': 1})
        settings._liwan_provision(child)
        self.assertEqual(settings._liwan_row(child).policy_ids, rows)

    def test_migration_repairs_inactive_company_and_preserves_only_existing_post_rights_once(self):
        path = Path(__file__).parents[1] / 'migrations' / '19.0.1.16.0' / 'end-approval-policies.py'
        spec = importlib.util.spec_from_file_location('end_approval_policies', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env['ir.config_parameter'].set_param(migration.MARKER, False)
        company = self.env['res.company'].create({'name': 'Archived migration company'})
        company.active = False
        local = self.env['liwan.finance.settings']._liwan_row(company)
        Model.unlink(local.policy_ids.filtered(lambda row: row.kind == 'payment'))
        self.user_with('legacy_cashier', ['finance.invoices.read', 'finance.payments.read', 'finance.payments.manage'])
        role = self.env['liwan.access.role'].search([('key', '=', 'legacy_cashier')])
        post = self.env.ref('liwan_finance.permission_finance_payments_post')
        self.assertNotIn(post, role.permission_ids)
        migration.migrate(self.env.cr, '19.0.1.15.0')
        self.assertIn(post, role.permission_ids)
        self.assertNotIn('finance.approvals.review', role.permission_ids.mapped('key'))
        rows = local.policy_ids
        self.assertEqual(set(rows.mapped('kind')), self.env['account.move']._liwan_policy_kinds().keys())
        role._liwan_access_write({'permission_ids': [Command.unlink(post.id)]})
        migration.migrate(self.env.cr, '19.0.1.15.0')
        self.assertNotIn(post, role.permission_ids)
        self.assertEqual(local.policy_ids, rows)
