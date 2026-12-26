# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The purchase manager adds and edits vendors, which are parties of the customers service; nobody else in Purchasing
does, and the manager gets no other customers right."""
from odoo import Command
from odoo.tests import tagged

from .common import LiwanPurchaseCase

CUSTOMERS = '/api/v1/customers'
GRANTS = {'customers.read', 'customers.manage'}


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestPurchaseVendors(LiwanPurchaseCase):

    def create_vendor(self, user, name):
        return self.api_as(user, 'POST', CUSTOMERS, {'name': name, 'create_new': True})

    def assert_forbidden(self, response):
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)

    def test_the_manager_creates_and_edits_a_vendor(self):
        created = self.create_vendor(self.manager, 'Paper vendor')
        self.assertEqual(created.status_code, 201, created.text)
        renamed = self.api_as(self.manager, 'PATCH', f'{CUSTOMERS}/{created.json()["id"]}', {'name': 'Paper vendor two'})
        self.assertEqual((renamed.status_code, renamed.json()['name']), (200, 'Paper vendor two'), renamed.text)

    def test_the_buyer_and_the_receiver_neither_create_nor_edit_a_vendor(self):
        vendor = self.create_vendor(self.manager, 'Ink vendor').json()['id']
        for user in (self.buyer, self.receiver):
            with self.subTest(user=user.login):
                self.assert_forbidden(self.create_vendor(user, 'Refused vendor'))
                self.assert_forbidden(self.api_as(user, 'PATCH', f'{CUSTOMERS}/{vendor}', {'name': 'Refused'}))

    def test_the_manager_neither_exports_nor_sets_nor_erases(self):
        vendor = self.create_vendor(self.manager, 'Toner vendor').json()['id']
        for method, path, body in (
            ('GET', f'{CUSTOMERS}/export', None),
            ('PATCH', f'{CUSTOMERS}/settings', {'sharing': 'branch', 'revision': 1}),
            ('POST', f'{CUSTOMERS}/{vendor}/privacy/erase-preview', {}),
            ('POST', f'{CUSTOMERS}/{vendor}/privacy/erase', {'token': 'x', 'confirmation': 'x', 'reason': 'x'}),
            ('POST', f'{CUSTOMERS}/{vendor}/privacy/export', {'reason': 'x'}),
        ):
            with self.subTest(route=f'{method} {path}'):
                self.assert_forbidden(self.api_as(self.manager, method, path, body))

    def test_the_repair_links_the_grant_to_an_existing_role_and_leaves_custom_roles_alone(self):
        service = self.env['liwan.access.service']
        role = self.env.ref('liwan_purchase.role_purchase_manager')
        custom = self.reader.liwan_access_assignment_ids.role_id
        custom_keys, custom_version = set(custom.permission_ids.mapped('key')), custom.version
        # A database installed before the manager held the grant.
        permissions = self.env['liwan.access.permission'].search([('key', 'in', sorted(GRANTS))])
        role.write({'permission_ids': [Command.unlink(permission.id) for permission in permissions]})
        self.assertFalse(service._liwan_capability_keys(self.manager) & GRANTS)

        self.assertTrue(service._liwan_repair_builtin_role_grants())

        self.assertLessEqual(GRANTS, set(role.permission_ids.mapped('key')))
        self.assertLessEqual(GRANTS, service._liwan_capability_keys(self.manager))
        self.assertTrue(self.manager.has_group('liwan_customers.group_cap_customers_manage'))
        self.assertEqual((set(custom.permission_ids.mapped('key')), custom.version), (custom_keys, custom_version))
