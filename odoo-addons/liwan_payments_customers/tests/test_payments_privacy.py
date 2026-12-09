# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The privacy hooks of the payments bridge: orders and transactions are kept, the payer's copy and saved methods go."""
import io

import openpyxl

from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models import privacy_hooks
from odoo.addons.liwan_payments.tests.common import LiwanPaymentsCase
from odoo.addons.liwan_payments_customers.models import privacy_hooks as payments_hooks

NAME = 'Hind Alotaibi'
PHONE = '+966501230002'
EMAIL = 'hind@example.test'
SIGNER = 'Hind Alotaibi (CEO)'
# Valid 1x1 transparent PNG encoded as base64 for sale.order.signature (fields.Image).
SIGNATURE_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII='


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentsPrivacy(LiwanPaymentsCase):
    """The privacy service is called as the system administrator of the payments fixture."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customer = cls.env['liwan.customers.service']._liwan_create({'name': NAME, 'phone': PHONE, 'email': EMAIL})
        product = cls.env['product.product'].create({'name': 'Service', 'type': 'service', 'list_price': 100.0})
        cls.signed_on = fields.Datetime.now()
        cls.order = cls.env['sale.order'].create({
            'partner_id': cls.customer.id,
            'signed_by': SIGNER,
            'signed_on': cls.signed_on,
            'signature': SIGNATURE_PNG,
            'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': 2})],
        })
        cls.card = cls.env.ref('payment.payment_method_card')
        cls.tx = cls.env['payment.transaction'].create({
            'provider_id': cls.paymob.id, 'payment_method_id': cls.card.id, 'amount': 230.0,
            'currency_id': cls.env.ref('base.SAR').id, 'partner_id': cls.customer.id, 'reference': 'PRIV-TX-1',
            'sale_order_ids': [Command.set(cls.order.ids)],
        })
        cls.tx.write({'partner_address': 'Olaya 12', 'partner_city': 'Riyadh', 'partner_zip': '12211', 'state': 'done'})
        cls.token = cls.env['payment.token'].create({
            'provider_id': cls.paymob.id, 'payment_method_id': cls.card.id, 'payment_details': '4242',
            'partner_id': cls.customer.id, 'provider_ref': 'gateway-token-1',
        })

    def chatter(self, *records):
        """How many messages the records carry, whatever their models."""
        return sum(self.env['mail.message'].search_count([('model', '=', record._name), ('res_id', '=', record.id)]) for record in records)

    @property
    def service(self):
        return self.env['liwan.customers.privacy.service'].with_user(self.admin)

    def items(self):
        return {item['key']: item for item in self.service._liwan_erase_preview(self.customer.id)['items']}

    def test_the_preview_lists_orders_as_retained_and_the_payer_copy_and_tokens_as_erased(self):
        items = self.items()
        expected = {
            payments_hooks.ORDER_KEY: ('retain', 1), payments_hooks.ORDER_LINE_KEY: ('retain', 1),
            payments_hooks.ORDER_SIGNATURE_KEY: ('erase', 1),
            payments_hooks.TRANSACTION_KEY: ('erase', 1), payments_hooks.TOKEN_KEY: ('erase', 1),
        }
        self.assertEqual({key: (items[key]['action'], items[key]['count']) for key in expected}, expected)
        self.assertTrue(all(items[key]['complete'] and items[key]['owner'] == 'liwan_payments_customers' for key in expected))

    def test_the_export_has_the_order_and_transaction_sheets(self):
        content, _filename, _logged = self.service._liwan_export(self.customer.id, 'Access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        orders = list(workbook['Online orders'].values)
        self.assertEqual((len(orders) - 1, orders[1][1], orders[1][9]), (1, self.order.name, SIGNER))
        transactions = list(workbook['Payment transactions'].values)
        self.assertEqual((transactions[1][1], transactions[1][8]), ('PRIV-TX-1', EMAIL))

    def test_an_erase_keeps_the_order_and_the_transaction_and_clears_the_copy_and_the_token(self):
        order_before = (self.order.name, self.order.amount_total, self.order.state, self.order.partner_id.id, self.order.signed_on)
        tx_before = (self.tx.reference, self.tx.amount, self.tx.state, self.tx.partner_id.id, self.tx.provider_reference)
        messages = self.chatter(self.customer, self.order)
        token = self.service._liwan_erase_preview(self.customer.id)['token']
        logged, counts = self.service._liwan_erase(self.customer.id, token, NAME, 'Request')
        self.assertEqual(
            (counts[payments_hooks.ORDER_SIGNATURE_KEY], counts[payments_hooks.TRANSACTION_KEY], counts[payments_hooks.TOKEN_KEY]),
            (1, 1, 1),
        )
        self.assertEqual(logged.counts[payments_hooks.ORDER_KEY], 1)
        self.env.invalidate_all()
        self.assertEqual(
            (self.order.name, self.order.amount_total, self.order.state, self.order.partner_id.id, self.order.signed_on),
            order_before,
        )
        self.assertFalse(self.order.signed_by)
        self.assertFalse(self.order.signature)
        self.assertFalse(self.env['ir.attachment'].search_count([
            ('res_model', '=', 'sale.order'), ('res_id', '=', self.order.id), ('res_field', '=', 'signature'),
        ]))
        self.assertEqual(len(self.order.order_line), 1)
        self.assertEqual((self.tx.reference, self.tx.amount, self.tx.state, self.tx.partner_id.id, self.tx.provider_reference), tx_before)
        for name in payments_hooks.TRANSACTION_PERSONAL_FIELDS:
            self.assertFalse(self.tx[name], name)
        token = self.token.with_context(active_test=False)
        self.assertEqual((token.active, token.payment_details, token.provider_ref), (False, False, f'erased-{token.id}'))
        self.assertEqual(self.customer.with_context(active_test=False).name, privacy_hooks.ERASED_NAME % self.customer.id)
        self.assertEqual(self.chatter(self.customer, self.order), messages)
        self.assertFalse(self.env['mail.tracking.value'].search_count([('old_value_char', 'in', (NAME, EMAIL, SIGNER))]))

    def test_an_erase_clears_signed_by_and_signature_on_confirmed_orders_of_another_salesman(self):
        seller = new_test_user(self.env, login='privacy_confirmed_seller', groups='base.group_user')
        self.order.write({'user_id': seller.id})
        self.order.action_confirm()
        self.assertEqual(self.order.state, 'sale')
        officer = new_test_user(
            self.env, login='privacy_erase_salesman',
            groups='liwan_core.group_employee,sales_team.group_sale_salesman',
        )
        self.env['liwan.access.service']._liwan_replace_assignments(officer, [{
            'role_id': self.env.ref('liwan_core.role_system_admin').id,
            'company_id': self.env.company.id,
        }])
        service = self.env['liwan.customers.privacy.service'].with_user(officer)
        preview = service._liwan_erase_preview(self.customer.id)
        self.assertEqual(preview['incomplete'], [])
        _logged, counts = service._liwan_erase(self.customer.id, preview['token'], NAME, 'Request')
        self.assertEqual(counts[payments_hooks.ORDER_SIGNATURE_KEY], 1)
        self.env.invalidate_all()
        self.assertEqual(self.order.state, 'sale')
        self.assertFalse(self.order.signed_by)
        self.assertFalse(self.order.signature)

    def test_a_caller_who_cannot_see_the_transactions_is_refused_and_nothing_is_written(self):
        self.env['ir.rule'].create({
            'name': 'privacy test: hide transactions', 'model_id': self.env['ir.model']._get_id('payment.transaction'),
            'domain_force': '[(0, "=", 1)]',
        })
        token = self.service._liwan_erase_preview(self.customer.id)['token']
        by_key = self.items()
        self.assertEqual((by_key[payments_hooks.TRANSACTION_KEY]['complete'], by_key[payments_hooks.TRANSACTION_KEY]['count']), (False, 0))
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_erase(self.customer.id, token, NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.env.invalidate_all()
        self.assertEqual((self.customer.name, self.tx.partner_email, self.token.active), (NAME, EMAIL, True))

    def test_a_privacy_holder_who_is_also_a_salesman_sees_every_order_of_the_subject(self):
        """Stock limits a salesman to own or unassigned orders; the privacy groups read every order of the subject."""
        seller = new_test_user(self.env, login='privacy_seller', groups='base.group_user')
        self.order.user_id = seller
        officer = new_test_user(
            self.env, login='privacy_officer_seller',
            groups='base.group_user,sales_team.group_sale_salesman,liwan_customers.group_cap_customers_privacy_export',
        )
        hooks = self.env['liwan.customers.privacy.hooks'].with_user(officer)
        domain = payments_hooks.order_domain(self.customer)
        self.assertEqual(hooks._liwan_payments_search('sale.order', domain), self.order)
        line_domain = payments_hooks.order_line_domain(self.customer)
        self.assertEqual(hooks._liwan_payments_search('sale.order.line', line_domain), self.order.order_line)

    def test_a_salesman_without_a_privacy_capability_still_does_not_see_the_order_of_another_seller(self):
        seller = new_test_user(self.env, login='privacy_other_seller', groups='base.group_user')
        self.order.user_id = seller
        salesman = new_test_user(
            self.env, login='privacy_plain_salesman', groups='base.group_user,sales_team.group_sale_salesman',
        )
        hooks = self.env['liwan.customers.privacy.hooks'].with_user(salesman)
        self.assertFalse(hooks._liwan_payments_search('sale.order', payments_hooks.order_domain(self.customer)))
