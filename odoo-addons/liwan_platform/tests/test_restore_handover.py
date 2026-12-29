# Part of Odoo. See LICENSE file for full copyright and licensing details.
from dataclasses import replace
from unittest.mock import patch

from odoo import SUPERUSER_ID
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.models.restore_handover import RestoreBinding
from odoo.addons.liwan_platform.models.tenant_profile import LiwanTenantProfile

TENANT = '11111111-1111-4111-8111-111111111111'
DATABASE = '22222222-2222-4222-8222-222222222222'
OPERATION = '33333333-3333-4333-8333-333333333333'
CANDIDATE = '44444444-4444-4444-8444-444444444444'


@tagged('post_install', '-at_install', 'liwan')
class TestRestoreHandover(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.restore_profile = cls.env.ref('liwan_platform.tenant_profile').with_user(SUPERUSER_ID)
        cls.service = cls.env['liwan.entitlement.service']
        cls.employee = new_test_user(cls.env, login='restore_employee', groups='liwan_core.group_employee')
        cls.disabled = new_test_user(
            cls.env, login='restore_disabled', groups='liwan_core.group_employee', active=False,
            context={'no_reset_password': True},
        )
        cls.env['ir.config_parameter'].set_param('liwan.control.tenant_id', TENANT)
        cls.env['ir.config_parameter'].set_param('database.uuid', DATABASE)

    def _binding(self, **changes):
        return replace(RestoreBinding(TENANT, DATABASE, OPERATION, CANDIDATE), **changes)

    def test_default_is_open(self):
        # A missing implementation produces a normal assertion failure for the initial RED.
        self.assertIs(getattr(self.service, '_liwan_restore_hold_active', lambda: None)(), False)

    def test_persisted_defaults_cannot_initialize_a_held_profile(self):
        defaults = {
            'restore_hold': True, 'restore_tenant_id': TENANT,
            'restore_database_uuid': DATABASE, 'restore_operation_id': OPERATION,
            'restore_candidate_id': CANDIDATE,
        }
        for name, value in defaults.items():
            self.env['ir.default'].set('liwan.tenant.profile', name, value)
        Profile = self.env['liwan.tenant.profile']
        self.assertEqual(Profile.default_get(list(defaults)), defaults)
        singleton = self.restore_profile.id

        def expand_defaults(records, vals_list):
            # Stop before the singleton create guard; exercise the real stock
            # expansion against persisted defaults without creating any row.
            return [records._add_missing_default_values(vals) for vals in vals_list]

        with patch.object(LiwanTenantProfile, 'create', new=expand_defaults):
            expanded = Profile.create([{'root_company_id': self.restore_profile.root_company_id.id}])
        self.assertEqual({name: expanded[0][name] for name in defaults}, {
            'restore_hold': False, 'restore_tenant_id': False,
            'restore_database_uuid': False, 'restore_operation_id': False,
            'restore_candidate_id': False,
        })
        self.assertEqual(Profile.search([]).ids, [singleton])
        self.assertFalse(self.restore_profile.restore_hold)

    def test_hold_stops_outward_work_but_keeps_permitted_login_codes(self):
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        self.assertTrue(self.service._liwan_restore_hold_active())
        self.assertFalse(self.service._liwan_may_act_outward())
        self.assertTrue(self.service._liwan_external_comms_allowed())
        self.assertTrue(self.service._liwan_assert_login_allowed(self.employee))

    def test_direct_writes_and_customer_sudo_context_cannot_change_hold(self):
        for record in (self.restore_profile, self.restore_profile.with_context(**{OPERATOR_CONTEXT: True}), self.restore_profile.with_user(self.employee).sudo()):
            with self.subTest(uid=record.env.uid), self.assertRaises(AccessError):
                record.write({'restore_hold': True})
        with self.assertRaises(AccessError):
            self.env['liwan.tenant.profile'].with_context(default_restore_hold=True).create({})
        with self.assertRaises(AccessError):
            self.restore_profile.with_user(self.employee).sudo()._liwan_restore_begin_hold(self._binding())
        with patch('odoo.addons.liwan_platform.models.restore_handover.request', True), self.assertRaises(AccessError):
            self.restore_profile._liwan_restore_begin_hold(self._binding())

    def test_hold_invalidates_sessions_without_reactivating_or_remapping_accounts(self):
        before = self.employee._compute_session_token('restore-session')
        groups = self.employee.group_ids
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        self.assertNotEqual(self.employee._compute_session_token('restore-session'), before)
        self.assertFalse(self.disabled.active)
        self.assertEqual(self.employee.group_ids, groups)
        self.assertEqual(self.employee.liwan_session_version, 1)
        self.assertEqual(self.disabled.liwan_session_version, 1)

    def test_exact_replay_is_idempotent_and_other_candidate_is_rejected(self):
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        self.assertEqual(self.employee.liwan_session_version, 1)
        with self.assertRaises(ValidationError):
            self.restore_profile._liwan_restore_begin_hold(self._binding(candidate_id=TENANT))

    def test_missing_foreign_or_changed_identity_is_rejected(self):
        for key, value in (('liwan.control.tenant_id', False), ('liwan.control.tenant_id', DATABASE), ('database.uuid', TENANT)):
            with self.subTest(key=key, value=value), self.cr.savepoint():
                self.env['ir.config_parameter'].set_param(key, value)
                with self.assertRaises(ValidationError):
                    self.restore_profile._liwan_restore_begin_hold(self._binding())
                self.env['ir.config_parameter'].set_param('liwan.control.tenant_id', TENANT)
                self.env['ir.config_parameter'].set_param('database.uuid', DATABASE)
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        self.env['ir.config_parameter'].set_param('database.uuid', TENANT)
        with self.assertRaises(ValidationError):
            self.restore_profile._liwan_restore_export_facts(self._binding())

    def test_incomplete_subsystems_keep_validation_closed(self):
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        facts = self.restore_profile._liwan_restore_export_facts(self._binding())
        with self.assertRaises(ValidationError):
            self.restore_profile._liwan_restore_validate_facts(self._binding(), facts)
        self.assertTrue(self.restore_profile.restore_hold)

    def test_owner_fact_shape_and_wrong_snapshot_binding_are_rejected(self):
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        facts = self.restore_profile._liwan_restore_export_facts(self._binding())
        for invalid in (
            replace(facts, binding=self._binding(candidate_id=TENANT)),
            replace(facts, owner_facts=None),
            replace(facts, owner_facts=(('owner', None), ('owner', None))),
        ):
            with self.subTest(facts=invalid), self.assertRaises(ValidationError):
                self.restore_profile._liwan_restore_validate_facts(self._binding(), invalid)

    def test_newer_platform_adjustments_refuse_prior_facts(self):
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        facts = self.restore_profile._liwan_restore_export_facts(self._binding())
        self.restore_profile._liwan_bump_quota_revision()
        with self.assertRaises(ValidationError):
            self.restore_profile._liwan_restore_validate_facts(self._binding(), facts)

    def test_hold_does_not_reset_policy_quotas_or_support(self):
        before = (self.restore_profile.policy_revision, self.restore_profile.quota_revision, self.restore_profile.ai_paid_total, self.restore_profile.support_access_enabled)
        self.restore_profile._liwan_restore_begin_hold(self._binding())
        self.assertEqual((self.restore_profile.policy_revision, self.restore_profile.quota_revision, self.restore_profile.ai_paid_total, self.restore_profile.support_access_enabled), before)
