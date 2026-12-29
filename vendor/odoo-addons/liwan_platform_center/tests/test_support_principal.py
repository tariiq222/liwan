# Part of Odoo. See LICENSE file for full copyright and licensing details.
from uuid import UUID

from odoo import models
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import HOLDER_PASSWORD, PlatformCenterCase, switch_center_feature

PATH = '/api/v1/platform-center/support-principal'
READ = 'platform_center.workspaces.read'
SUPPORT = 'platform_center.workspaces.support.enter'


@tagged('post_install', '-at_install', 'liwan')
class TestPlatformCenterSupportPrincipal(PlatformCenterCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        if cls.tenant_profile.commercial_mode != 'saas':
            message = 'Run the authorized SaaS scratch fixture'
            raise AssertionError(message)
        cls.holder = cls.make_person('pc_principal_holder', extra_keys=[READ, SUPPORT])
        cls.staff = cls.env['hr.employee'].create({
            'name': 'Approved Support Employee', 'user_id': cls.holder.id, 'company_id': cls.company.id,
        })
        cls.holder_role = cls.env['liwan.access.assignment'].search([
            ('user_id', '=', cls.holder.id), ('company_id', '=', cls.company.id),
        ]).role_id

    def setUp(self):
        super().setUp()
        switch_center_feature(self, True)

    def principal_as(self, user=None, path=PATH, payload=None):
        user = user or self.holder
        self.authenticate(user.login, HOLDER_PASSWORD)
        return self.api('GET', path, json=payload)

    def assert_no_principal(self, response, statuses=(403,)):
        self.assertIn(response.status_code, statuses, response.text)
        for key in ('actor_subject', 'actor_user_id', 'employee_name', 'staff_grant'):
            self.assertNotIn(key, response.json())

    def test_direct_holder_gets_only_server_identity_and_a_stable_no_store_grant(self):
        response = self.principal_as()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), {'actor_user_id', 'actor_subject', 'employee_name', 'staff_grant'})
        self.assertEqual(body['actor_user_id'], self.holder.id)
        self.assertGreater(body['actor_user_id'], 0)
        self.assertEqual(str(UUID(body['actor_subject'])), self.holder.liwan_platform_actor_subject)
        self.assertEqual(body['employee_name'], 'Approved Support Employee')
        self.assertRegex(body['staff_grant'], r'^[0-9a-f]{64}$')
        self.assertIn('no-store', response.headers.get('Cache-Control', ''))
        self.assertEqual(self.principal_as().json(), body)

    def test_browser_identity_and_company_input_never_returns_a_principal(self):
        for payload in ({'actor_user_id': self.env.uid}, {'employee_name': 'Spoof'}, {'company_id': self.company.id}):
            with self.subTest(payload=payload):
                self.assert_no_principal(self.principal_as(payload=payload), statuses=(403, 422))
        self.assert_no_principal(self.principal_as(path=f'{PATH}?actor_subject=spoof'), statuses=(403, 422))

    def test_no_grant_and_read_only_role_get_no_identity(self):
        for person in (self.make_person('pc_principal_none'), self.make_person('pc_principal_read', extra_keys=[READ])):
            self.assert_no_principal(self.principal_as(person))

    def test_missing_or_inactive_employee_cannot_use_an_account_name(self):
        self.staff.write({'active': False})
        self.assert_no_principal(self.principal_as())
        missing = self.make_person('pc_principal_without_hr', extra_keys=[READ, SUPPORT])
        self.assert_no_principal(self.principal_as(missing))

    def test_employee_in_another_company_cannot_supply_the_staff_identity(self):
        other = self.env['res.company'].create({'name': 'Other staff employer'})
        self.holder.write({'company_ids': [(4, other.id)]})
        self.staff.write({'company_id': other.id})
        self.assert_no_principal(self.principal_as())

    def test_current_company_must_be_the_profile_root(self):
        branch = self.env['res.company'].create({'name': 'Principal branch', 'parent_id': self.company.id})
        self.holder.write({'company_ids': [(4, branch.id)]})
        self.env.user.write({'company_ids': [(4, branch.id)]})
        branch_role = self.env['liwan.access.role'].create({
            'key': 'pc_principal_branch_probe', 'name_ar': 'Branch support', 'type': 'built_in',
            'permission_ids': [(6, 0, self.holder_role.permission_ids.ids)],
        })
        self.env['liwan.access.assignment'].create({
            'user_id': self.holder.id, 'role_id': branch_role.id, 'company_id': branch.id,
        })
        service = self.service.with_user(self.holder).with_context(allowed_company_ids=[branch.id])
        with self.assertRaises(AccessError):
            service._liwan_support_principal()

    def test_revocation_and_regrant_change_the_staff_grant_for_the_same_role(self):
        original = self.principal_as().json()['staff_grant']
        self.service._liwan_replace_assignments(self.holder, [])
        self.assert_no_principal(self.principal_as())
        self.service._liwan_replace_assignments(self.holder, [{
            'role_id': self.holder_role.id, 'company_id': self.company.id,
        }])
        current = self.principal_as().json()
        self.assertNotEqual(current['staff_grant'], original)
        self.assertEqual(current['actor_subject'], self.holder.liwan_platform_actor_subject)

    def test_permission_remove_restore_in_one_transaction_invalidates_the_grant(self):
        original = self.principal_as().json()['staff_grant']
        permissions = self.holder_role.permission_ids
        self.holder_role.write({'permission_ids': [(6, 0, permissions.filtered(lambda item: item.key == READ).ids)]})
        self.assert_no_principal(self.principal_as())
        self.holder_role.write({'permission_ids': [(6, 0, permissions.ids)]})
        self.assertNotEqual(self.principal_as().json()['staff_grant'], original)

    def test_assignment_rebind_in_one_transaction_invalidates_the_grant(self):
        original = self.principal_as().json()['staff_grant']
        assignment = self.env['liwan.access.assignment'].search([('user_id', '=', self.holder.id)])
        alternate = self.env['liwan.access.role'].create({
            'key': 'pc_principal_alternate', 'name_ar': 'Alternate', 'type': 'custom',
            'permission_ids': [(6, 0, self.holder_role.permission_ids.ids)],
        })
        assignment.write({'role_id': alternate.id})
        assignment.write({'role_id': self.holder_role.id})
        self.assertNotEqual(self.principal_as().json()['staff_grant'], original)

    def test_an_unrelated_staff_grant_change_preserves_this_principal(self):
        original = self.principal_as().json()
        other = self.make_person('pc_principal_unrelated', extra_keys=[READ, SUPPORT])
        self.env['hr.employee'].create({
            'name': 'Another Support Employee', 'user_id': other.id, 'company_id': self.company.id,
        })
        self.assertEqual(self.principal_as().json(), original)
        self.service._liwan_replace_assignments(other, [])
        self.assertEqual(self.principal_as().json(), original)

    def test_read_only_staff_and_disabled_feature_are_refused(self):
        self.holder.write({'liwan_read_only': True})
        self.assert_no_principal(self.principal_as())
        self.holder.write({'liwan_read_only': False})
        switch_center_feature(self, False)
        self.assert_no_principal(self.principal_as())

    def test_a_non_saas_source_cannot_issue_a_staff_principal(self):
        # Classification is immutable to application writes. This fixture uses the stock ORM
        # directly to model a separately classified database, without a production bypass.
        models.Model.write(self.tenant_profile, {
            'commercial_mode': 'non_saas', 'entitlement_source': 'local_policy',
            'valid_until': False, 'commercial_valid_until': False, 'is_demo': False,
        })
        self.assert_no_principal(self.principal_as())

    def test_inactive_role_cannot_supply_a_support_principal(self):
        self.holder_role.write({'active': False})
        self.assert_no_principal(self.principal_as())

    def test_an_inactive_staff_account_cannot_supply_a_principal(self):
        self.holder.write({'active': False})
        with self.assertRaises(AccessError):
            self.service.with_user(self.holder)._liwan_support_principal()

    def test_a_support_visitor_is_not_a_staff_identity(self):
        visitor = self.make_person(
            'pc_principal_visitor', groups='liwan_core.group_employee,liwan_core.group_vendor_support',
        )
        self.env['liwan.access.assignment'].create({
            'user_id': visitor.id, 'company_id': self.company.id, 'role_id': self.holder_role.id,
        })
        self.env['hr.employee'].create({
            'name': 'Visitor must not become staff', 'user_id': visitor.id, 'company_id': self.company.id,
        })
        with self.assertRaises(AccessError):
            self.service.with_user(visitor)._liwan_support_principal()
        self.assert_no_principal(self.principal_as(visitor))

    def test_no_session_gets_no_principal(self):
        self.authenticate(None, None)
        self.assert_no_principal(self.api('GET', PATH), statuses=(401, 403))

    def test_the_support_holder_cannot_edit_the_trusted_hr_name(self):
        with self.assertRaises(AccessError):
            self.staff.with_user(self.holder).write({'name': 'Self chosen'})

    def test_ordinary_capability_route_keeps_its_existing_response(self):
        response = self.read_as(self.holder)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            'capabilities': ['workspaces.read', 'workspaces.support.enter'],
            'actor_subject': self.holder.liwan_platform_actor_subject,
            'actor_user_id': self.holder.id,
        })
