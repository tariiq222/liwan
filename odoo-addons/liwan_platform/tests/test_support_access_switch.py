# Part of Odoo. See LICENSE file for full copyright and licensing details.
from types import SimpleNamespace
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_platform.models.entitlement_service import (
    OPERATOR_CONTEXT,
    PROFILE_CACHE_KEY,
)

KEY = 'access.users.read'
OPEN_TO_CAPABLE_USERS = (
    "[(1, '=', 1)] if user.env['liwan.access.service']._liwan_capability_keys(user) else [(0, '=', 1)]"
)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportAccessSwitch(TransactionCase):
    """The tenant's support switch decides whether the vendor support account holds any capability."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.support = new_test_user(cls.env, login='switch_support', groups='liwan_core.group_vendor_support')
        cls.admin = new_test_user(cls.env, login='switch_admin', groups='base.group_user')
        cls.service._liwan_replace_assignments(cls.admin, [{
            'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.env.company.id,
        }])

    def setUp(self):
        super().setUp()
        self._switch(True)

    def _switch(self, enabled):
        self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True}).write({'support_access_enabled': enabled})

    def _allowlist(self):
        catalog = set(self.service._liwan_capability_map())
        return self.service._liwan_builtin_role_grants()['liwan_core.role_vendor_support'] & catalog

    def test_the_switch_opens_and_closes_every_capability_in_one_process(self):
        for enabled in (True, False, True):
            self._switch(enabled)
            expected = self._allowlist() if enabled else set()
            self.assertEqual(self.service._liwan_capability_keys(self.support), expected, enabled)
            self.assertEqual(self.service._liwan_has_capability(self.support, KEY), enabled)
            self.assertEqual(self.service._liwan_identity(self.support)['capabilities'], sorted(expected), enabled)

    def test_the_switch_changes_nothing_for_a_customer_user(self):
        before = self.service._liwan_capability_keys(self.admin)
        root = self.env.ref('base.user_root')
        root_before = self.service._liwan_capability_keys(root)
        self.assertIn(KEY, before)
        self.assertIn(KEY, root_before)
        self._switch(False)
        self.assertEqual(self.service._liwan_capability_keys(self.admin), before)
        self.assertTrue(self.service._liwan_has_capability(self.admin, KEY))
        self.assertEqual(self.service._liwan_capability_keys(root), root_before)

    def test_the_switch_closes_what_a_record_grants_its_owner(self):
        key = 'settings.company.vat.manage'
        service_model = type(self.service)
        self.patch(service_model, '_liwan_contextual_keys', lambda service: {key})
        self.patch(service_model, '_liwan_contextual_capability', lambda service, user, name, record: True)
        record = self.env['res.partner'].create({'name': 'Owned record', 'company_id': self.env.company.id})
        for enabled in (True, False, True):
            self._switch(enabled)
            self.assertEqual(self.service._liwan_has_capability(self.support, key, record=record), enabled)

    def test_the_switch_drops_the_cached_record_rule_domains(self):
        category = self.env['res.partner.category'].create({'name': 'Support switch probe'})
        self.env['ir.rule'].create({
            'name': 'Support switch probe', 'model_id': self.env['ir.model']._get_id('res.partner.category'),
            'domain_force': OPEN_TO_CAPABLE_USERS,
        })
        categories = self.env['res.partner.category'].with_user(self.support)
        for enabled in (True, False, True):
            self._switch(enabled)
            self.assertEqual(categories.search_count([('id', '=', category.id)]), int(enabled))

    def test_the_other_workers_are_told_after_the_commit(self):
        self.env.cr.postcommit.clear()
        self._switch(False)
        registry = self.env.registry
        with patch.object(registry, 'clear_cache') as clear_cache, patch.object(registry, 'signal_changes') as signal_changes:
            self.env.cr.postcommit.run()
        clear_cache.assert_called()
        signal_changes.assert_called()

    def test_a_missing_profile_does_not_stop_an_installation(self):
        self.env['ir.model.data'].search([
            ('module', '=', 'liwan_platform'), ('name', '=', 'tenant_profile'),
        ]).unlink()
        self.env.cr.execute('DELETE FROM liwan_tenant_profile')
        self.env['liwan.tenant.profile'].invalidate_model()
        self.env.cr.cache.pop(PROFILE_CACHE_KEY, None)
        self.service._liwan_clear_branch_cache()
        self.assertEqual(self.service._liwan_capability_keys(self.support), self._allowlist())

    def test_support_cannot_change_the_profile_switch_under_operator_context(self):
        for enabled in (False, True):
            self._switch(enabled)
            profile = self.tenant_profile.with_user(self.support).sudo().with_context(**{OPERATOR_CONTEXT: True})
            with self.assertRaises(AccessError):
                profile.write({'support_access_enabled': not enabled})
            self.assertEqual(self.tenant_profile.support_access_enabled, enabled)

    def test_the_closed_switch_refuses_an_attachment_request_before_streaming(self):
        self._switch(False)
        logged_out = []
        request = SimpleNamespace(
            httprequest=SimpleNamespace(path='/api/v1/probe/attachments/1/download', method='GET'),
            session=SimpleNamespace(logout=lambda **kwargs: logged_out.append(kwargs)),
        )
        service = self.env['liwan.entitlement.service'].with_user(self.support)
        with patch('odoo.addons.liwan_platform.models.entitlement_service.request', request):
            with self.assertRaises(AccessError) as caught:
                service._liwan_guard_api()
        self.assertEqual(caught.exception.code, 'tenant_suspended')
        self.assertEqual(logged_out, [{'keep_db': True}])
