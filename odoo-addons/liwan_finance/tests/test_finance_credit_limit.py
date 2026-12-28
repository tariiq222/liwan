# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""CL1 Finance settings, partner credit limit routes, presets, AI, export, provisioning and invoice posting warnings."""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD, LiwanFinanceCase
from odoo.addons.liwan_api.tests.tenant_export_support import (
    column,
    datasets_by_key,
    rows_of,
)
from odoo.addons.liwan_finance.models import credit_limit as cl_mod
from odoo.addons.liwan_finance.models.credit_limit import (
    credit_verdict,
    default_credit_limit,
)
from odoo.addons.liwan_finance.models.finance_settings import AUDIT_ACTION

SETTINGS = '/api/v1/finance/settings'
PRESETS = '/api/v1/finance/settings/presets'
INVOICES = '/api/v1/finance/invoices'


def _partner_credit_url(partner_id):
    return f'/api/v1/finance/partners/{partner_id}/credit-limit'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceCreditLimit(LiwanFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = cls.env['res.company'].create({'name': 'CL1 Branch', 'parent_id': cls.company.id})
        cls.branch_manager = cls._user_with_caps(
            'cl1_branch_mgr', cls.branch,
            ['finance.setup.read', 'finance.setup.manage', 'finance.partners.read', 'finance.partners.manage'],
            companies=cls.branch,
        )
        cls.both_manager = cls._user_with_caps(
            'cl1_both_mgr', cls.branch,
            ['finance.setup.read', 'finance.setup.manage', 'finance.partners.read', 'finance.partners.manage', 'finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post'],
            companies=cls.company | cls.branch,
            parent_caps=['finance.setup.read', 'finance.setup.manage', 'finance.partners.read', 'finance.partners.manage', 'finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post'],
        )
        cls.partners_only = cls._user_with_caps(
            'cl1_partners_only', cls.company,
            ['finance.partners.read', 'finance.partners.manage'],
        )
        cls.setup_only = cls._user_with_caps(
            'cl1_setup_only', cls.company,
            ['finance.setup.read', 'finance.setup.manage'],
        )
        cls.readers_both = cls._user_with_caps(
            'cl1_readers_both', cls.company,
            ['finance.partners.read', 'finance.setup.read'],
        )
        cls.protected_actor = cls._user_with_caps(
            'cl1_protected_actor', cls.company,
            ['finance.partners.read', 'finance.partners.manage', 'finance.setup.read', 'finance.setup.manage', 'settings.company.read', 'settings.company.manage'],
        )
        # Allow manager to also operate in branch for parent-session cross-branch checks.
        cls.manager.write({'company_ids': [Command.link(cls.branch.id)]})
        cls.env['liwan.access.assignment']._liwan_access_create({
            'user_id': cls.manager.id,
            'role_id': cls.env.ref('liwan_finance.role_finance_manager').id,
            'company_id': cls.branch.id,
        })
        # Last: creating a user of the branch links the ZATCA format to its journals again.
        cls._unlink_zatca(cls.branch)

    @classmethod
    def _user_with_caps(cls, login, company, caps, *, companies=None, parent_caps=None):
        all_companies = companies or company
        user = new_test_user(
            cls.env, login=login, password=MANAGER_PASSWORD, name=login,
            groups='liwan_core.group_employee', company_id=company.id,
            company_ids=[Command.set(all_companies.ids)],
        )
        role = cls.env['liwan.access.role'].with_company(company)._liwan_access_create({
            'key': f'role_{login}', 'name_ar': login, 'name_en': login,
            'permission_ids': [Command.set(
                cls.env['liwan.access.permission'].search([('key', 'in', caps)]).ids,
            )],
        })
        cls.env['liwan.access.assignment']._liwan_access_create({
            'user_id': user.id, 'role_id': role.id, 'company_id': company.id,
        })
        if parent_caps and company.parent_id:
            parent_role = cls.env['liwan.access.role'].with_company(company.parent_id)._liwan_access_create({
                'key': f'parent_role_{login}', 'name_ar': f'Parent {login}', 'name_en': f'Parent {login}',
                'permission_ids': [Command.set(
                    cls.env['liwan.access.permission'].search([('key', 'in', parent_caps)]).ids,
                )],
            })
            cls.env['liwan.access.assignment']._liwan_access_create({
                'user_id': user.id, 'role_id': parent_role.id, 'company_id': company.parent_id.id,
            })
        return user

    def setUp(self):
        super().setUp()
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)

    def _audit_events(self, action=AUDIT_ACTION, company=None):
        return self.env['liwan.finance.audit.event'].search([
            ('company_id', '=', (company or self.company).id), ('action', '=', action),
        ], order='id asc')

    def _patch_settings(self, **changes):
        current = self.api('GET', SETTINGS).json()
        return self.api('PATCH', SETTINGS, json={'revision': current['revision'], **changes})

    # --- Settings mode transitions, default limit, validation & atomicity ---

    def test_all_nine_mode_transitions_and_default_limit_retention(self):
        modes = ('off', 'warn', 'block')
        # Set a nonzero default and partner override while off; ensure off retains them.
        resp = self._patch_settings(account_default_credit_limit=5000)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()['account_default_credit_limit'], 5000.0)
        self.assertEqual(resp.json()['credit_limit_mode'], 'off')
        self.assertEqual(default_credit_limit(self.env, self.company), 5000.0)

        p_get = self.api('GET', _partner_credit_url(self.partner.id)).json()
        p_patch = self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': p_get['credit_limit'],
            'expected_default_credit_limit': p_get['account_default_credit_limit'],
            'use_partner_credit_limit': True,
            'credit_limit': 12000,
        })
        self.assertEqual(p_patch.status_code, 200, p_patch.text)

        for start in modes:
            self._patch_settings(credit_limit_mode=start)
            for target in modes:
                with self.subTest(start=start, target=target):
                    before = self.api('GET', SETTINGS).json()
                    before_audits = len(self._audit_events())
                    res = self.api('PATCH', SETTINGS, json={
                        'revision': before['revision'], 'credit_limit_mode': target,
                    })
                    self.assertEqual(res.status_code, 200, res.text)
                    body = res.json()
                    self.assertEqual(body['credit_limit_mode'], target)
                    self.assertEqual(body['account_default_credit_limit'], 5000.0)
                    row = self.env['liwan.finance.settings']._liwan_row(self.company)
                    self.assertEqual(bool(self.company.account_use_credit_limit), target != 'off')
                    self.assertEqual(bool(row.credit_limit_block), target == 'block')
                    after_audits = self._audit_events()
                    if start == target:
                        self.assertEqual(body['revision'], before['revision'])
                        self.assertEqual(len(after_audits), before_audits)
                    else:
                        self.assertEqual(body['revision'], before['revision'] + 1)
                        self.assertEqual(len(after_audits), before_audits + 1)
                        self.assertIn(f'credit_limit_mode: {start}>{target}', after_audits[-1].outcome)
                    # Partner override and default survived even switching through off.
                    self.assertEqual(self.api('GET', _partner_credit_url(self.partner.id)).json()['credit_limit'], 12000.0)
                    # Restore start for next subtest.
                    self._patch_settings(credit_limit_mode=start)

    def test_settings_validation_and_mixed_invalid_rollback(self):
        rev = self.api('GET', SETTINGS).json()['revision']
        for bad_field, bad_val in (
            ('credit_limit_mode', 'enforce'),
            ('credit_limit_mode', True),
            ('credit_limit_mode', None),
            ('account_default_credit_limit', -1),
            ('account_default_credit_limit', 1e12),
            ('account_default_credit_limit', '100'),
            ('account_default_credit_limit', False),
            ('account_default_credit_limit', None),
            ('account_default_credit_limit', 10.005),  # exceeds SAR 2 decimals
        ):
            with self.subTest(field=bad_field, value=bad_val):
                res = self.api('PATCH', SETTINGS, json={'revision': rev, bad_field: bad_val})
                self.assertEqual(res.status_code, 422, res.text)
                self.assertEqual(res.json()['code'], 'invalid')
                self.assertEqual(res.json().get('field'), bad_field)

        # Mixed payload: valid credit_limit_mode + invalid module switch must roll back completely.
        before_audits = len(self._audit_events())
        mixed = self.api('PATCH', SETTINGS, json={
            'revision': rev,
            'credit_limit_mode': 'block',
            'account_default_credit_limit': 2500,
            'modules': {'unknown_module': True},
        })
        self.assertEqual(mixed.status_code, 422)
        after = self.api('GET', SETTINGS).json()
        self.assertEqual(after['credit_limit_mode'], 'off')
        self.assertEqual(after['account_default_credit_limit'], 0.0)
        self.assertEqual(after['revision'], rev)
        self.assertEqual(len(self._audit_events()), before_audits)

    def test_presets_include_credit_limit_mode_even_when_policy_is_inherited(self):
        # On root: all four sectors carry their specified credit_limit_mode and no amount.
        presets = {item['key']: item for item in self.api('GET', PRESETS).json()['items']}
        self.assertEqual(
            {k: v['values']['credit_limit_mode'] for k, v in presets.items()},
            {'services': 'off', 'trading': 'block', 'contracting': 'warn', 'import_distribution': 'block'},
        )
        for item in presets.values():
            self.assertNotIn('account_default_credit_limit', item['values'])

        # On inheriting branch (policy_read_only=True): policy is omitted, credit_limit_mode is RETAINED.
        self.authenticate(self.both_manager.login, MANAGER_PASSWORD)
        branch_presets = {item['key']: item for item in self.api('GET', PRESETS).json()['items']}
        for key, expected_mode in (
            ('services', 'off'), ('trading', 'block'), ('contracting', 'warn'), ('import_distribution', 'block'),
        ):
            self.assertNotIn('policy', branch_presets[key]['values'])
            self.assertEqual(branch_presets[key]['values']['credit_limit_mode'], expected_mode)

        # Applying contracting preset on branch switches mode to warn and matches.
        branch_settings = self.api('GET', SETTINGS).json()
        applied = self.api('PATCH', SETTINGS, json={
            'revision': branch_settings['revision'], **branch_presets['contracting']['values'],
        })
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()['credit_limit_mode'], 'warn')
        refreshed = {item['key']: item['matches'] for item in self.api('GET', PRESETS).json()['items']}
        self.assertTrue(refreshed['contracting'])
        self.assertFalse(refreshed['trading'])

    # --- Provisioning, upgrade and branch independence ---

    def test_fresh_branch_copies_parent_credit_limit_and_stays_independent(self):
        self._patch_settings(credit_limit_mode='block', account_default_credit_limit=7500)
        # Partner override on parent must NOT be copied to new branch.
        p_get = self.api('GET', _partner_credit_url(self.partner.id)).json()
        self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': p_get['credit_limit'],
            'expected_default_credit_limit': p_get['account_default_credit_limit'],
            'use_partner_credit_limit': True,
            'credit_limit': 20000,
        })

        fresh_branch = self.env['res.company'].create({'name': 'Fresh CL1 Branch', 'parent_id': self.company.id})
        fresh_row = self.env['liwan.finance.settings']._liwan_row(fresh_branch)
        self.assertTrue(fresh_branch.account_use_credit_limit)
        self.assertTrue(fresh_row.credit_limit_block)
        self.assertEqual(fresh_row.credit_limit_mode, 'block')
        self.assertEqual(default_credit_limit(self.env, fresh_branch), 7500.0)
        # Partner on fresh branch follows branch fallback (7500), not parent's override (20000).
        scoped_partner = self.partner.with_company(fresh_branch).with_context(allowed_company_ids=[fresh_branch.id])
        self.assertEqual(scoped_partner.credit_limit, 7500.0)
        self.assertFalse(scoped_partner.use_partner_credit_limit)

        # Subsequent parent edit does not mutate fresh_branch.
        self._patch_settings(credit_limit_mode='off', account_default_credit_limit=1000)
        self.assertEqual(fresh_row.credit_limit_mode, 'block')
        self.assertEqual(default_credit_limit(self.env, fresh_branch), 7500.0)

        # Explicit CE flag passed at company create is honored.
        explicit_off = self.env['res.company'].create({
            'name': 'Explicit Off Branch', 'parent_id': fresh_branch.id, 'account_use_credit_limit': False,
        })
        explicit_row = self.env['liwan.finance.settings']._liwan_row(explicit_off)
        self.assertFalse(explicit_off.account_use_credit_limit)
        self.assertFalse(explicit_row.credit_limit_block)
        self.assertEqual(explicit_row.credit_limit_mode, 'off')

    def test_pre_enabled_ce_company_preserved_on_provision_all(self):
        self.other_company.write({'account_use_credit_limit': True})
        row = self.env['liwan.finance.settings']._liwan_row(self.other_company)
        row.unlink()
        self.env['liwan.finance.settings'].sudo()._liwan_provision_all()
        provisioned = self.env['liwan.finance.settings']._liwan_row(self.other_company)
        self.assertTrue(self.other_company.account_use_credit_limit)
        self.assertFalse(provisioned.credit_limit_block)
        self.assertEqual(provisioned.credit_limit_mode, 'warn')
        # Repeat provisioning is idempotent.
        self.env['liwan.finance.settings'].sudo()._liwan_provision_all()
        self.assertEqual(self.env['liwan.finance.settings']._liwan_row(self.other_company).credit_limit_mode, 'warn')

    # --- Partner credit limit route, ACLs, protected actor, reset, collision, stale 409 ---

    def test_partner_credit_limit_override_exempt_zero_reset_and_collision(self):
        self._patch_settings(credit_limit_mode='warn', account_default_credit_limit=1000)
        initial = self.api('GET', _partner_credit_url(self.partner.id))
        self.assertEqual(initial.status_code, 200, initial.text)
        body = initial.json()
        self.assertEqual(body, {
            'partner_id': self.partner.id,
            'currency': 'SAR',
            'credit_limit': 1000.0,
            'use_partner_credit_limit': False,
            'account_default_credit_limit': 1000.0,
            'open_cheque_amount': 0.0,
            'can_manage': True,
        })

        # Override equal to current fallback is refused 422 on credit_limit.
        same = self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 1000, 'expected_default_credit_limit': 1000,
            'use_partner_credit_limit': True, 'credit_limit': 1000,
        })
        self.assertEqual(same.status_code, 422, same.text)
        self.assertEqual(same.json()['field'], 'credit_limit')

        # Override to 0 (exempt against positive default) succeeds and audits state only (no amounts).
        before_audits = len(self._audit_events('partner_changed'))
        exempt = self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 1000, 'expected_default_credit_limit': 1000,
            'use_partner_credit_limit': True, 'credit_limit': 0,
        })
        self.assertEqual(exempt.status_code, 200, exempt.text)
        self.assertEqual(exempt.json()['credit_limit'], 0.0)
        self.assertTrue(exempt.json()['use_partner_credit_limit'])
        events = self._audit_events('partner_changed')
        self.assertEqual(len(events), before_audits + 1)
        self.assertEqual(events[-1].outcome, 'credit_limit: default>exempt')
        self.assertNotIn('1000', events[-1].outcome)
        self.assertNotIn(self.partner.name, events[-1].outcome)

        # Stale expected value returns 409 conflict.
        stale = self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 1000, 'expected_default_credit_limit': 1000,
            'use_partner_credit_limit': False,
        })
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()['code'], 'conflict')

        # Override to 500, then reset to default, then change default to 2500 -> partner follows 2500 (true reset).
        custom = self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 0, 'expected_default_credit_limit': 1000,
            'use_partner_credit_limit': True, 'credit_limit': 500,
        })
        self.assertEqual(custom.status_code, 200, custom.text)
        self.assertEqual(custom.json()['credit_limit'], 500.0)
        self.assertEqual(self._audit_events('partner_changed')[-1].outcome, 'credit_limit: exempt>custom')

        reset = self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 500, 'expected_default_credit_limit': 1000,
            'use_partner_credit_limit': False,
        })
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertFalse(reset.json()['use_partner_credit_limit'])
        self.assertEqual(reset.json()['credit_limit'], 1000.0)
        self.assertEqual(self._audit_events('partner_changed')[-1].outcome, 'credit_limit: custom>default')

        # No-op reset produces no audit.
        audits_now = len(self._audit_events('partner_changed'))
        noop = self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 1000, 'expected_default_credit_limit': 1000,
            'use_partner_credit_limit': False,
        })
        self.assertEqual(noop.status_code, 200, noop.text)
        self.assertEqual(len(self._audit_events('partner_changed')), audits_now)

        # Verify true reset: changing company default moves reset partner with it.
        self._patch_settings(account_default_credit_limit=2500)
        after_fallback = self.api('GET', _partner_credit_url(self.partner.id)).json()
        self.assertEqual(after_fallback['credit_limit'], 2500.0)
        self.assertFalse(after_fallback['use_partner_credit_limit'])

        # CE default-collision semantics: explicit 50 -> default becomes 50 (flag false).
        self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 2500, 'expected_default_credit_limit': 2500,
            'use_partner_credit_limit': True, 'credit_limit': 50,
        })
        self._patch_settings(account_default_credit_limit=50)
        collided = self.api('GET', _partner_credit_url(self.partner.id)).json()
        self.assertEqual(collided['credit_limit'], 50.0)
        self.assertFalse(collided['use_partner_credit_limit'])

    def test_partner_credit_limit_authorization_and_target_isolation(self):
        # Missing either read capability -> 403.
        for user in (self.partners_only, self.setup_only):
            self.authenticate(user.login, MANAGER_PASSWORD)
            self.assertEqual(self.api('GET', _partner_credit_url(self.partner.id)).status_code, 403)
            self.assertEqual(self.api('PATCH', _partner_credit_url(self.partner.id), json={
                'expected_credit_limit': 0, 'expected_default_credit_limit': 0, 'use_partner_credit_limit': False,
            }).status_code, 403)

        # Readers with both read capabilities see can_manage=False and get 403 on PATCH.
        self.authenticate(self.readers_both.login, MANAGER_PASSWORD)
        got = self.api('GET', _partner_credit_url(self.partner.id))
        self.assertEqual(got.status_code, 200, got.text)
        self.assertFalse(got.json()['can_manage'])
        self.assertEqual(self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 0, 'expected_default_credit_limit': 0, 'use_partner_credit_limit': False,
        }).status_code, 403)

        # Branch-only manager (no parent setup.manage) sees can_manage=False and gets 403 on PATCH.
        self.authenticate(self.branch_manager.login, MANAGER_PASSWORD)
        branch_get = self.api('GET', _partner_credit_url(self.partner.id))
        self.assertEqual(branch_get.status_code, 200, branch_get.text)
        self.assertFalse(branch_get.json()['can_manage'])
        self.assertEqual(self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 0, 'expected_default_credit_limit': 0, 'use_partner_credit_limit': False,
        }).status_code, 403)

        # Target exclusions -> 404: child contact, archived party, foreign-company party, company partner, user partner.
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        child = self.env['res.partner'].create({'name': 'Child Contact', 'parent_id': self.partner.id, 'liwan_party': True})
        archived = self.env['res.partner'].create({'name': 'Archived Party', 'liwan_party': True, 'active': False})
        foreign = self.env['res.partner'].create({'name': 'Foreign Party', 'liwan_party': True, 'company_id': self.other_company.id})
        branch_only_party = self.env['res.partner'].create({'name': 'Branch Party', 'liwan_party': True, 'company_id': self.branch.id})
        for excluded in (child, archived, foreign, branch_only_party, self.company.partner_id, self.manager.partner_id):
            with self.subTest(partner=excluded.name):
                self.assertEqual(self.api('GET', _partner_credit_url(excluded.id)).status_code, 404)
                self.assertEqual(self.api('PATCH', _partner_credit_url(excluded.id), json={
                    'expected_credit_limit': 0, 'expected_default_credit_limit': 0, 'use_partner_credit_limit': False,
                }).status_code, 404)

    def test_protected_actor_writes_through_route_with_child_sync_but_raw_write_refused(self):
        child = self.env['res.partner'].create({'name': 'Synced Child', 'parent_id': self.partner.id, 'liwan_party': True})
        self.authenticate(self.protected_actor.login, MANAGER_PASSWORD)
        res = self.api('PATCH', _partner_credit_url(self.partner.id), json={
            'expected_credit_limit': 0, 'expected_default_credit_limit': 0,
            'use_partner_credit_limit': True, 'credit_limit': 8000,
        })
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(child.with_company(self.company).credit_limit, 8000.0)
        # Raw unmarked write by protected actor is still refused by liwan_core guard.
        with self.assertRaises(AccessError):
            self.partner.with_user(self.protected_actor).with_company(self.company).write({'credit_limit': 9000})

    # --- Tenant export ---

    def test_tenant_export_includes_credit_limit_settings_and_partner_overrides(self):
        self._patch_settings(credit_limit_mode='block', account_default_credit_limit=4000)
        archived_party = self.env['res.partner'].create({'name': 'Archived Override', 'liwan_party': True, 'customer_rank': 1})
        self.partner.with_company(self.company).write({'credit_limit': 9500})
        archived_party.with_company(self.company).write({'credit_limit': 3200})
        archived_party.write({'active': False})

        datasets = datasets_by_key(self.env)
        settings_ds = datasets['finance_settings']
        self.assertIn('credit_limit_mode', settings_ds['header'])
        self.assertIn('account_default_credit_limit', settings_ds['header'])
        self.assertNotIn('credit_limit_block', settings_ds['header'])
        settings_rows = rows_of(settings_ds)
        by_company = dict(zip(
            column(settings_ds, settings_rows, 'company_id'),
            zip(
                column(settings_ds, settings_rows, 'credit_limit_mode'),
                column(settings_ds, settings_rows, 'account_default_credit_limit'),
            ),
        ))
        self.assertEqual(by_company[self.company.id], ('block', 4000.0))

        overrides_ds = datasets['finance_partner_credit_limits']
        self.assertEqual(overrides_ds['header'], ['company_id', 'partner_id', 'currency', 'credit_limit'])
        override_rows = rows_of(overrides_ds)
        self.assertIn([self.company.id, self.partner.id, 'SAR', 9500.0], override_rows)
        self.assertIn([self.company.id, archived_party.id, 'SAR', 3200.0], override_rows)

    # --- Invoice posting warnings, warn-only in block mode, credit notes excluded, branch scoping ---

    def test_invoice_post_warns_only_never_blocks_and_excludes_credit_notes(self):
        fresh_customer = self.env['res.partner'].create({'name': 'Invoice CL Customer', 'liwan_party': True})
        self._patch_settings(credit_limit_mode='block', account_default_credit_limit=1150)

        # Exact equality (1150 == 1150) -> no warning.
        eq_inv = self._draft_sale_invoice(self.company, fresh_customer)
        res_eq = self.api('POST', f'{INVOICES}/{eq_inv.id}/post', json={})
        self.assertEqual(res_eq.status_code, 200, res_eq.text)
        self.assertEqual(res_eq.json()['state'], 'posted')
        self.assertEqual(res_eq.json()['warnings'], [])
        # GET detail never carries warnings.
        self.assertNotIn('warnings', self.api('GET', f'{INVOICES}/{eq_inv.id}').json())

        # Smallest excess (+0.01 over 1150) in block mode -> STILL posts, warns once!
        small_inv = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice',
            'partner_id': fresh_customer.id,
            'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Tiny', 'quantity': 1, 'price_unit': 0.01, 'tax_ids': []})],
        })
        res_warn = self.api('POST', f'{INVOICES}/{small_inv.id}/post', json={})
        self.assertEqual(res_warn.status_code, 200, res_warn.text)
        self.assertEqual(res_warn.json()['state'], 'posted')
        self.assertEqual(res_warn.json()['warnings'], ['credit_limit_exceeded'])
        self.assertNotIn('warnings', self.api('GET', f'{INVOICES}/{small_inv.id}').json())

        # Credit note (out_refund): credit_verdict is NEVER called, warnings is [].
        credit_note = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_refund',
            'partner_id': fresh_customer.id,
            'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Refund', 'quantity': 1, 'price_unit': 500, 'tax_ids': []})],
        })
        with patch.object(cl_mod, 'credit_verdict', wraps=credit_verdict) as spy:
            res_cn = self.api('POST', f'{INVOICES}/{credit_note.id}/post', json={})
        self.assertEqual(res_cn.status_code, 200, res_cn.text)
        self.assertEqual(res_cn.json()['warnings'], [])
        spy.assert_not_called()

    def _branch_sale_invoice(self, branch, partner, price_unit=1000):
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.ids)])
        partner.with_company(branch).write({
            'property_account_receivable_id': accounts.filtered(lambda a: a.account_type == 'asset_receivable')[:1].id,
            'property_account_payable_id': accounts.filtered(lambda a: a.account_type == 'liability_payable')[:1].id,
        })
        return self.env['account.move'].with_company(branch).create({
            'move_type': 'out_invoice',
            'partner_id': partner.id,
            'invoice_date': '2026-10-18',
            'invoice_date_due': '2026-10-18',
            'invoice_line_ids': [Command.create({
                'name': 'Branch consulting', 'quantity': 1, 'price_unit': price_unit,
                'account_id': accounts.filtered(lambda a: a.account_type == 'income')[:1].id,
            })],
        })

    def test_invoice_post_uses_record_company_setting_from_parent_session(self):
        fresh_customer = self.env['res.partner'].create({'name': 'Branch Scope Customer', 'liwan_party': True})
        # Parent ON (warn, limit 100), Branch OFF.
        self._patch_settings(credit_limit_mode='warn', account_default_credit_limit=100)
        branch_inv = self._branch_sale_invoice(self.branch, fresh_customer)
        # Session stays on parent company (`env.company == self.company != branch_inv.company_id`).
        res_off = self.api('POST', f'{INVOICES}/{branch_inv.id}/post', json={})
        self.assertEqual(res_off.status_code, 200, res_off.text)
        self.assertEqual(res_off.json()['warnings'], [])

        # Inverse: Parent OFF, Branch ON (warn, limit 100).
        self._patch_settings(credit_limit_mode='off', account_default_credit_limit=0)
        self.branch.write({'account_use_credit_limit': True})
        self.env['ir.default'].set('res.partner', 'credit_limit', 100.0, company_id=self.branch.id)
        branch_inv2 = self._branch_sale_invoice(self.branch, fresh_customer)
        res_on = self.api('POST', f'{INVOICES}/{branch_inv2.id}/post', json={})
        self.assertEqual(res_on.status_code, 200, res_on.text)
        self.assertEqual(res_on.json()['warnings'], ['credit_limit_exceeded'])

    def test_the_deliver_operation_asks_for_a_sale_order_and_the_others_are_refused(self):
        invoice = self.env['account.move'].create({'move_type': 'out_invoice', 'partner_id': self.env['res.partner'].create({'name': 'Op'}).id})
        with self.assertRaisesRegex(ValueError, 'requires sale.order'):
            credit_verdict(invoice, operation='deliver')
        with self.assertRaisesRegex(ValueError, 'Unsupported credit check operation'):
            credit_verdict(invoice, operation='ship')
