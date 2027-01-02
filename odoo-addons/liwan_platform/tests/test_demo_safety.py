# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import tagged

from .test_demo_workspace import DemoCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan', 'liwan_demo_safety')
class TestDemoSafety(DemoCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.employee.id, 'role_id': cls.env.ref('liwan_core.role_system_admin').id,
            'company_id': cls.employee.company_id.id,
        })
        cls.employee._liwan_mark_access_managed()
        cls.employee._liwan_sync_capability_groups()
        cls.env['ir.model.data'].create({
            'module': 'liwan_platform', 'name': 'demo_visitor',
            'model': 'res.users', 'res_id': cls.employee.id, 'noupdate': True,
        })

    def test_demo_caps_remove_administration_even_for_an_existing_admin_role_and_sudo(self):
        access = self.env['liwan.access.service'].with_user(self.employee)
        self.assertTrue(access._liwan_has_capability(self.employee, 'access.users.grant'))
        self._make_demo()
        for service in (access, access.sudo(), access.with_context(is_demo=False, liwan_is_demo=False)):
            for key in ('access.users.grant', 'access.roles.manage', 'settings.company.manage'):
                self.assertFalse(service._liwan_has_capability(self.employee, key), key)
                self.assertNotIn(key, service._liwan_compute_capability_keys(self.employee, self.employee.company_id))

    def test_demo_blocks_account_and_role_mutations_at_the_orm_even_under_sudo(self):
        self._make_demo()
        employee = self.employee.with_user(self.employee).sudo()
        for user, vals in (
            (employee, {'password': 'another_demo_password_123'}),
            (employee, {'login': 'changed-demo@example.test'}),
            (self.env.ref('base.user_admin').with_env(employee.env), {'name': 'Changed administrator'}),
        ):
            with self.assertRaises(LiwanAccessRule), self.cr.savepoint():
                user.write(vals)
        with self.assertRaises(LiwanAccessRule), self.cr.savepoint():
            employee.env['liwan.access.assignment'].create({
                'user_id': employee.id, 'role_id': self.env.ref('liwan_core.role_employee').id,
                'company_id': employee.company_id.id,
            })
        with self.assertRaises(LiwanAccessRule), self.cr.savepoint():
            employee.env['liwan.access.role'].create({
                'name_ar': 'دور التجربة غير المسموح',
                'permission_ids': [Command.set([])],
            })

    def test_demo_keeps_appearance_and_normal_workspace_account_edits_unchanged(self):
        employee = self.employee.with_user(self.employee)
        employee._liwan_access_write({'password': 'regular_workspace_password_123'}, 'access.users.reset_password')
        credentials = {'type': 'password', 'login': employee.login, 'password': 'regular_workspace_password_123'}
        self.assertEqual(employee._check_credentials(credentials, {'interactive': True})['uid'], employee.id)
        self._make_demo()
        employee.write({'lang': 'en_US', 'tz': 'Asia/Riyadh'})
        self.assertEqual(employee.tz, 'Asia/Riyadh')
        # The trusted operator remains able to rotate entry credentials and enforce expiry.
        self.employee._liwan_access_write({'password': 'operator_demo_password_123'}, 'access.users.reset_password')
        with self.assertRaises(AccessDenied):
            employee._check_credentials(credentials, {'interactive': True})
        credentials['password'] = 'operator_demo_password_123'
        self.assertEqual(employee._check_credentials(credentials, {'interactive': True})['uid'], employee.id)

    def test_demo_upload_and_public_attachment_fence_preserves_seed_and_regular_files(self):
        values = {'name': 'sandbox.txt', 'raw': b'sample', 'mimetype': 'text/plain'}
        Attachment = self.env['ir.attachment'].with_user(self.employee).sudo()
        regular = Attachment.create(values)
        self.assertEqual(regular.raw, b'sample')
        self._make_demo()
        for operation in (
            lambda: Attachment.create(values),
            lambda: regular.write({'raw': b'replacement'}),
            lambda: regular.write({'public': True}),
        ):
            with self.assertRaises(LiwanAccessRule), self.cr.savepoint():
                operation()
        seeded = self.env['ir.attachment'].create(values)
        self.assertEqual(seeded.raw, b'sample')

    def test_demo_binary_field_values_and_defaults_close_while_text_edits_remain(self):
        customer = self.env['res.partner'].create({'name': 'Sample company'})
        visitor_customer = customer.with_user(self.employee).sudo()
        self._make_demo()
        # A binary/image field may be stored outside ir.attachment and arrive on an ordinary record route.
        for operation in (
            lambda: visitor_customer.write({'image_1920': b'c2FtcGxl'}),
            lambda: visitor_customer.browse().with_context(default_image_1920=b'c2FtcGxl').create({'name': 'Inline image'}),
        ):
            with self.assertRaises(LiwanAccessRule), self.cr.savepoint():
                operation()
        visitor_customer.write({'name': 'Changed sample company'})
        self.assertEqual(customer.name, 'Changed sample company')

    def test_demo_binding_survives_role_revocation_without_preserving_revoked_authority(self):
        self._make_demo()
        service = self.env['liwan.access.service'].with_user(self.employee)
        self.assertTrue(service._liwan_demo_visitor())
        self.env['liwan.access.assignment'].search([('user_id', '=', self.employee.id)]).unlink()
        self.assertTrue(service._liwan_demo_visitor())
        self.assertFalse(service._liwan_has_capability(self.employee, 'access.users.grant'))
        self.assertFalse(service.with_context(liwan_demo_read=True)._liwan_has_capability(self.employee, 'access.roles.manage'))
