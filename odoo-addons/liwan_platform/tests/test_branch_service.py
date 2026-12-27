# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestBranchService(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.tenant_profile._liwan_initialize_legacy_policy(
            cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
        )
        cls._op(cls).write({'features': {**cls.tenant_profile.features, 'branches.extra_limit': 3}})

    def _op(self):
        return self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True})

    def _set_mode(self, mode):
        # Fixture-only conversion; production ORM conversion is deliberately forbidden.
        source = 'control_plane' if mode == 'saas' else 'local_policy'
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s",
            [mode, source, self.tenant_profile.id],
        )
        self.tenant_profile.invalidate_recordset()

    def _set_limit(self, limit):
        self._op().write({'features': {**self.tenant_profile.features, 'branches.extra_limit': limit}})

    def _apply(self, uids, op='op-1'):
        return self._op()._liwan_apply_branches(
            op, 'rev-1', [{'branch_id': uid, 'name': f'Branch {uid}'} for uid in uids],
        )

    def test_hq_not_counted_and_limit_blocks_fourth(self):
        self._apply(['b1', 'b2', 'b3'])
        with self.assertRaises(LiwanAccessRule):
            self._apply(['b4'], 'op-2')
        self.assertEqual(self.env['liwan.tenant.branch'].search_count([]), 3)

    def test_idempotent_replay(self):
        first = self._apply(['b1'])
        again = self._apply(['b1'])
        self.assertEqual(first, again)
        self.assertEqual(self.env['liwan.tenant.branch'].search_count([('branch_uid', '=', 'b1')]), 1)
        company = self.env['res.company'].browse(first[0]['odoo_company_id'])
        self.assertEqual(company.parent_id, self.tenant_profile.root_company_id)

    def test_conflict_on_archived_binding(self):
        self._apply(['b1'])
        self._op()._liwan_archive_branch('op-2', 'b1')
        with self.assertRaisesRegex(ValidationError, 'branch_binding_conflict'):
            self._apply(['b1'], 'op-3')

    def test_non_su_child_company_blocked(self):
        root = self.tenant_profile.root_company_id
        companies = self.env['res.company'].with_user(self.env.ref('base.user_admin'))
        with self.assertRaisesRegex(AccessError, 'branch_requires_subscription'):
            companies.create({'name': 'X', 'parent_id': root.id})
        defaulted = companies.with_context(default_parent_id=root.id)
        with self.assertRaisesRegex(AccessError, 'branch_requires_subscription'):
            defaulted.create({'name': 'Y'})
        # The named parent wins over the default: whatever else refuses this caller, this guard does not.
        try:
            with self.cr.savepoint():
                defaulted.create({'name': 'Z', 'parent_id': False})
        except AccessError as error:
            self.assertNotIn('branch_requires_subscription', str(error))

    def test_non_operator_rejected(self):
        with self.assertRaises(AccessError):
            self.tenant_profile._liwan_apply_branches('op', 'r', [{'branch_id': 'b1', 'name': 'B'}])
        with self.assertRaises(AccessError):
            self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True}).with_user(
                self.env.ref('base.user_admin'),
            )._liwan_apply_branches('op', 'r', [{'branch_id': 'b1', 'name': 'B'}])

    def test_archive_preserves_company(self):
        company_id = self._apply(['b1'])[0]['odoo_company_id']
        self._op()._liwan_archive_branch('op-2', 'b1')
        branch = self.env['liwan.tenant.branch'].search([('branch_uid', '=', 'b1')])
        self.assertEqual(branch.state, 'archived')
        company = self.env['res.company'].with_context(active_test=False).browse(company_id)
        self.assertTrue(company.exists())
        self.assertFalse(company.active)

    def test_restore_brings_the_archived_branch_back_with_its_company(self):
        company_id = self._apply(['b1'])[0]['odoo_company_id']
        self._op()._liwan_archive_branch('op-2', 'b1')
        self._op()._liwan_restore_branch('op-3', 'b1')
        branch = self.env['liwan.tenant.branch'].search([('branch_uid', '=', 'b1')])
        self.assertEqual(branch.state, 'active')
        self.assertEqual(branch.company_id.id, company_id)
        self.assertTrue(branch.company_id.active)
        # Idempotent: an active branch is left as it is.
        self._op()._liwan_restore_branch('op-3', 'b1')
        self.assertEqual(branch.state, 'active')

    def test_a_restored_branch_carries_the_identity_its_root_took_meanwhile(self):
        root = self.tenant_profile.root_company_id
        saudi = self.env.ref('base.sa')
        root.write({'country_id': saudi.id, 'vat': '300000000000003'})
        branch = self.env['res.company'].browse(self._apply(['b1'])[0]['odoo_company_id'])
        self.assertEqual((branch.vat, branch.country_id), (root.vat, saudi))
        self.env.flush_all()
        self._op()._liwan_archive_branch('op-2', 'b1')
        self.env.flush_all()
        root.vat = '310000000000003'
        self._op()._liwan_restore_branch('op-3', 'b1')
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual((branch.vat, branch.partner_id.vat, branch.country_id), ('310000000000003', '310000000000003', saudi))

    def test_a_read_only_branch_takes_only_the_values_of_its_root(self):
        root = self.tenant_profile.root_company_id
        saudi = self.env.ref('base.sa')
        root.write({'country_id': saudi.id, 'vat': '300000000000003'})
        branch = self.env['res.company'].browse(self._apply(['b1'])[0]['odoo_company_id'])
        self._set_limit(0)
        self.assertTrue(branch.liwan_read_only)
        manager = new_test_user(self.env, login='branch_root_manager', groups='base.group_system')
        root.with_user(manager).write({'vat': '310000000000003', 'city': 'Riyadh'})
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(branch.vat, '310000000000003')
        own = {'vat': root.vat, 'country_id': saudi.id}
        for label, company, vals in (
            ('a user, even with the value of the root', branch.with_user(manager), own),
            ('another value', branch.with_user(manager).sudo(), {**own, 'vat': '300000000000003'}),
            ('a field of the branch', branch.with_user(manager).sudo(), {**own, 'city': 'Jeddah'}),
        ):
            with self.subTest(label), self.assertRaises(LiwanAccessRule) as caught, self.cr.savepoint():
                company.write(vals)
            self.assertEqual(caught.exception.code, 'branch_read_only')
        branch.with_user(manager).sudo().write(own)

    def test_paid_restore_reserves_the_freed_seat_before_automatic_reopening(self):
        self._apply(['full', 'extra', 'archived'])
        # The restored branch was provisioned before its archive operation.
        self.env.flush_all()
        self._op()._liwan_archive_branch('prepare', 'archived')
        self._set_limit(1)
        Branch = self.env['liwan.tenant.branch']
        full, extra, archived = [Branch.search([('branch_uid', '=', uid)]) for uid in ('full', 'extra', 'archived')]
        self.assertEqual((full.read_only, extra.read_only, archived.state), (False, True, 'archived'))

        operator = self._op()
        defer = operator._liwan_defer_branch_reopening
        with defer():
            self._set_limit(1)
            self.env.cr.precommit.add(lambda: None)
            self.env.cr.flush()
            with defer():
                operator._liwan_archive_branch('swap', 'full')
            operator._liwan_restore_branch('swap', 'archived')

        self.assertEqual((full.state, archived.state, archived.read_only, extra.read_only), ('archived', 'active', False, True))

    def test_paid_restore_of_an_automatic_read_only_branch_beats_an_earlier_competitor(self):
        self._apply(['full', 'early', 'late'])
        self.env.flush_all()
        self._set_limit(1)
        Branch = self.env['liwan.tenant.branch']
        full, early, late = [Branch.search([('branch_uid', '=', uid)]) for uid in ('full', 'early', 'late')]
        self.assertEqual((early.read_only, late.read_only, late.seat_choice), (True, True, 'auto'))
        operator = self._op()
        operator._liwan_archive_branch('archive', 'late')
        defer = operator._liwan_defer_branch_reopening
        with defer():
            self._set_limit(2)
            operator._liwan_restore_branch('restore', 'late')
        self.assertEqual((late.state, late.read_only), ('active', False))
        self.assertEqual((full.read_only, early.read_only), (False, True))

    def test_paid_restore_makes_a_customer_read_only_branch_full(self):
        self._apply(['full', 'chosen'])
        self.env.flush_all()
        chosen = self.env['liwan.tenant.branch'].search([('branch_uid', '=', 'chosen')])
        chosen.write({'read_only': True, 'seat_choice': 'customer'})
        self._op()._liwan_archive_branch('archive', 'chosen')
        self._op()._liwan_restore_branch('restore', 'chosen')
        self.assertEqual((chosen.state, chosen.read_only, chosen.seat_choice), ('active', False, 'auto'))

    def test_paid_new_branch_uses_the_purchased_seat_before_automatic_reopening(self):
        self._apply(['full', 'extra'])
        self._set_limit(1)
        operator = self._op()
        defer = operator._liwan_defer_branch_reopening
        with defer():
            self._set_limit(2)
            self._apply(['purchased'], 'purchase')
        Branch = self.env['liwan.tenant.branch']
        self.assertFalse(Branch.search([('branch_uid', '=', 'purchased')]).read_only)
        self.assertTrue(Branch.search([('branch_uid', '=', 'extra')]).read_only)

    def test_failed_branch_batch_rolls_back_and_releases_the_reopening_deferral(self):
        self._apply(['full', 'extra'])
        self._set_limit(1)
        operator = self._op()
        with self.assertRaisesRegex(ValidationError, 'branch_not_found'):
            with operator._liwan_defer_branch_reopening():
                operator._liwan_archive_branch('broken', 'full')
                operator._liwan_restore_branch('broken', 'missing')
        Branch = self.env['liwan.tenant.branch']
        full, extra = [Branch.search([('branch_uid', '=', uid)]) for uid in ('full', 'extra')]
        self.assertEqual((full.state, extra.read_only), ('active', True))
        operator._liwan_archive_branch('regular', 'full')
        self.assertFalse(extra.read_only)

    def test_restore_of_unknown_branch_and_non_operator_refused(self):
        with self.assertRaisesRegex(ValidationError, 'branch_not_found'):
            self._op()._liwan_restore_branch('op', 'missing')
        with self.assertRaises(AccessError):
            self.tenant_profile._liwan_restore_branch('op', 'b1')

    def test_bind_outside_root_rejected(self):
        self._apply(['b1'])
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Branch User', 'login': 'branch_user',
        })
        self._op()._liwan_bind_user_to_branch(user, 'b1')
        self.assertEqual(user.company_id.name, 'Branch b1')
        branch = self.env['liwan.tenant.branch'].search([('branch_uid', '=', 'b1')])
        outside = self.env['res.company'].create({'name': 'Outside root'})
        branch.company_id = outside
        with self.assertRaisesRegex(ValidationError, 'branch_binding_conflict'):
            self._op()._liwan_bind_user_to_branch(user, 'b1')

    def test_commercial_fields_protected(self):
        for field, value in (
            ('commercial_revision_id', 'r'), ('commercial_digest', 'd'),
            ('commercial_applied_at', '2026-01-01 00:00:00'),
        ):
            with self.assertRaises(AccessError):
                self.tenant_profile.write({field: value})
        revision = self.tenant_profile.policy_revision
        self._op().write({'commercial_revision_id': 'r1'})
        self.assertEqual(self.tenant_profile.commercial_revision_id, 'r1')
        self.assertEqual(self.tenant_profile.policy_revision, revision)

    def test_zero_limit_blocks_first_extra_branch_and_null_allows(self):
        self._set_limit(0)
        with self.assertRaises(LiwanAccessRule):
            self._apply(['zero'])
        self.assertFalse(self.env['liwan.tenant.branch'].search([]))
        self._set_limit(None)
        self._apply(['unlimited'])
        self.assertEqual(self.env['liwan.tenant.branch'].search_count([]), 1)

    def test_legacy_absence_keeps_unlimited_branch_semantics(self):
        self._op().write({'features': {k: v for k, v in self.tenant_profile.features.items()
                                     if k != 'branches.extra_limit'}})
        self._apply(['legacy'])
        self.assertNotIn('branches.extra_limit', self.tenant_profile.features)
        self.assertEqual(self.env['liwan.tenant.branch'].search_count([]), 1)

    def test_one_limit_permits_one_and_refuses_next(self):
        self._set_limit(1)
        self._apply(['one'])
        with self.assertRaises(LiwanAccessRule):
            self._apply(['two'], 'op-2')

    def test_branch_company_rule_and_employee_write_guards(self):
        self._apply(['a', 'b'])
        branches = self.env['liwan.tenant.branch'].search([])
        a = branches.filtered(lambda branch: branch.branch_uid == 'a')
        b = branches.filtered(lambda branch: branch.branch_uid == 'b')
        employee = new_test_user(self.env, login='branch_scoped_employee', groups='base.group_user',
                                 company_id=a.company_id.id, company_ids=[(6, 0, [a.company_id.id])])
        allowed = self.env['liwan.tenant.branch'].with_user(employee).with_context(allowed_company_ids=[a.company_id.id])
        self.assertEqual(allowed.search([]).ids, a.ids)
        self.assertEqual(allowed.browse(a.id).read(['branch_uid'])[0]['branch_uid'], 'a')
        with self.assertRaises(AccessError):
            allowed.browse(b.id).read(['branch_uid'])
        with self.assertRaises(AccessError):
            allowed.with_context(allowed_company_ids=[b.company_id.id]).search([])
        forged = allowed.with_context(**{OPERATOR_CONTEXT: True})
        for action in (
            lambda: forged.create({'branch_uid': 'forged', 'company_id': a.company_id.id, 'operation_id': 'bad'}),
            lambda: forged.browse(a.id).write({'operation_id': 'bad'}),
            lambda: forged.browse(a.id).unlink(),
            lambda: self._op().with_user(employee)._liwan_apply_branches('bad', 'bad', []),
        ):
            with self.assertRaises(AccessError):
                action()
        employee.company_ids = [(6, 0, [a.company_id.id, b.company_id.id])]
        self.assertEqual(allowed.search([]).ids, a.ids)
        self.assertEqual(allowed.with_context(allowed_company_ids=[b.company_id.id]).search([]).ids, b.ids)
        hq_user = new_test_user(self.env, login='branch_hq_employee', groups='base.group_user',
                                company_id=self.tenant_profile.root_company_id.id,
                                company_ids=[(6, 0, self.tenant_profile.root_company_id.ids)])
        self.assertFalse(self.env['liwan.tenant.branch'].with_user(hq_user).with_context(
            allowed_company_ids=self.tenant_profile.root_company_id.ids,
        ).search([]))
        hq_operator = self._op().with_context(allowed_company_ids=self.tenant_profile.root_company_id.ids)
        hq_operator._liwan_archive_branch('archive-b', 'b')
        self.assertEqual(b.state, 'archived')

    def test_saas_refuses_admin_creation(self):
        self._set_limit(5)
        self._set_mode('saas')
        with self.assertRaisesRegex(LiwanAccessRule, 'branch_purchase_required'):
            self.env['liwan.entitlement.service']._liwan_create_branch('Direct')

    def test_admin_creation_counts_against_the_limit(self):
        self._set_mode('non_saas')
        self._set_limit(1)
        service = self.env['liwan.entitlement.service']
        company = service._liwan_create_branch(' Jeddah ')
        self.assertEqual(company.name, 'Jeddah')
        self.assertEqual(company.parent_id, self.tenant_profile.root_company_id)
        with self.assertRaises(LiwanAccessRule):
            service._liwan_create_branch('Dammam')
        with self.assertRaisesRegex(ValidationError, 'branch_name_invalid'):
            service._liwan_create_branch('   ')
