# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Purchasing's contribution to the privacy hooks of liwan_customers: orders and receipts are kept, vendor prices go."""
import io

import openpyxl

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanPurchaseCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models import privacy_hooks
from odoo.addons.liwan_purchase.models.privacy_hooks import (
    LINE_KEY,
    ORDER_KEY,
    PRICE_KEY,
    RECEIPT_KEY,
)

NAME = 'Najd Supplies Establishment'


@tagged('post_install', '-at_install', 'liwan')
class TestPurchasePrivacy(LiwanPurchaseCase):
    """The privacy service is called as a user who holds the system administrator role, with or without Purchasing."""

    @classmethod
    def _admin(cls, login, with_purchase):
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        grants = [{'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.company.id}]
        if with_purchase:
            grants.append({'role_id': cls.env.ref('liwan_purchase.role_purchase_manager').id, 'company_id': cls.company.id})
        cls.env['liwan.access.service']._liwan_replace_assignments(user, grants)
        return user

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls._admin('purchase_privacy_admin', with_purchase=True)
        cls.plain_admin = cls._admin('purchase_privacy_plain', with_purchase=False)
        cls.vendor = cls.env['liwan.customers.service']._liwan_create({'name': NAME})
        cls.vendor.company_id = cls.company  # a vendor of this company: the administrator's session covers it
        cls.product = cls.env['product.product'].create({
            'name': 'Privacy goods', 'type': 'consu', 'purchase_ok': True, 'standard_price': 10.0,
        })
        cls.order = cls.env['purchase.order'].create({
            'partner_id': cls.vendor.id,
            'order_line': [Command.create({'product_id': cls.product.id, 'product_qty': 3.0, 'price_unit': 12.0})],
        })
        cls.order.button_confirm()

    def service(self, user=None):
        return self.env['liwan.customers.privacy.service'].with_user(user or self.admin)

    def items(self, user=None):
        return {item['key']: item for item in self.service(user)._liwan_erase_preview(self.vendor.id)['items']}

    def test_the_preview_lists_orders_and_receipts_as_retained_and_vendor_prices_as_erased(self):
        items = self.items()
        self.assertEqual(
            {key: (items[key]['action'], items[key]['owner']) for key in (ORDER_KEY, LINE_KEY, RECEIPT_KEY, PRICE_KEY)},
            {
                ORDER_KEY: ('retain', 'liwan_purchase'), LINE_KEY: ('retain', 'liwan_purchase'),
                RECEIPT_KEY: ('retain', 'liwan_purchase'), PRICE_KEY: ('erase', 'liwan_purchase'),
            },
        )
        self.assertEqual((items[ORDER_KEY]['count'], items[LINE_KEY]['count'], items[RECEIPT_KEY]['count']), (1, 1, 1))
        self.assertEqual(items[PRICE_KEY]['count'], 1)
        self.assertTrue(all(items[key]['complete'] for key in (ORDER_KEY, LINE_KEY, RECEIPT_KEY, PRICE_KEY)))
        self.assertEqual(self.service()._liwan_erase_preview(self.vendor.id)['incomplete'], [])

    def test_the_export_has_the_order_and_vendor_price_sheets(self):
        content, _filename, logged = self.service()._liwan_export(self.vendor.id, 'Access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertIn('Purchase orders', workbook.sheetnames)
        orders = list(workbook['Purchase orders'].values)
        self.assertEqual([row[1] for row in orders[1:]], [self.order.name])
        prices = list(workbook['Vendor prices'].values)
        self.assertEqual(len(prices) - 1, 1)
        self.assertEqual(logged.counts[ORDER_KEY], 1)

    def test_an_erase_keeps_the_order_and_its_receipt_whole_and_deletes_the_vendor_price(self):
        service = self.service()
        order = self.order
        before = {
            'name': order.name, 'state': order.state, 'total': order.amount_total, 'untaxed': order.amount_untaxed,
            'partner': order.partner_id.id, 'lines': order.order_line.ids, 'pickings': order.picking_ids.ids,
        }
        token = service._liwan_erase_preview(self.vendor.id)['token']
        logged, counts = service._liwan_erase(self.vendor.id, token, NAME, 'Request')
        self.assertEqual((counts[ORDER_KEY], counts[LINE_KEY], counts[RECEIPT_KEY], counts[PRICE_KEY]), (1, 1, 1, 1))
        self.assertEqual(logged.counts[PRICE_KEY], 1)
        self.env.invalidate_all()
        order = self.order
        self.assertEqual(before, {
            'name': order.name, 'state': order.state, 'total': order.amount_total, 'untaxed': order.amount_untaxed,
            'partner': order.partner_id.id, 'lines': order.order_line.ids, 'pickings': order.picking_ids.ids,
        })
        self.assertEqual(order.state, 'purchase')
        self.assertFalse(self.env['product.supplierinfo'].with_context(active_test=False).search_count([('partner_id', '=', self.vendor.id)]))
        self.assertEqual(order.partner_id.with_context(active_test=False).name, privacy_hooks.ERASED_NAME % self.vendor.id)

    def test_a_caller_without_purchase_reach_is_refused_and_nothing_is_written(self):
        service = self.service(self.plain_admin)
        by_key = {item['key']: item for item in service._liwan_erase_preview(self.vendor.id)['items']}
        self.assertFalse(by_key[ORDER_KEY]['complete'])
        self.assertEqual(by_key[ORDER_KEY]['count'], 0)
        token = service._liwan_erase_preview(self.vendor.id)['token']
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(self.vendor.id, token, NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertIn(
            {'key': ORDER_KEY, 'owner': 'liwan_purchase', 'reason': 'caller_cannot_reach_all_records'},
            caught.exception.details['incomplete'],
        )
        self.env.invalidate_all()
        self.assertEqual(self.vendor.name, NAME)
        self.assertEqual(self.env['product.supplierinfo'].search_count([('partner_id', '=', self.vendor.id)]), 1)

    def test_a_caller_who_may_not_delete_vendor_prices_is_refused_before_anything_is_written(self):
        model = type(self.env['product.supplierinfo'])
        original = model.has_access

        def has_access(records, operation):
            return False if operation == 'unlink' else original(records, operation)

        self.patch(model, 'has_access', has_access)
        service = self.service()
        token = service._liwan_erase_preview(self.vendor.id)['token']
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(self.vendor.id, token, NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertEqual(
            caught.exception.details['incomplete'],
            [{'key': PRICE_KEY, 'owner': 'liwan_purchase', 'reason': 'caller_cannot_reach_all_records'}],
        )
        self.env.invalidate_all()
        self.assertEqual(self.vendor.name, NAME)
