# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The privacy hooks of the payments bridge: orders and transactions are kept, the payer's copy and saved methods go."""
import io
from unittest.mock import patch

import openpyxl

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models import privacy_hooks
from odoo.addons.liwan_payments.models.payment_token import CardRemovalFailed
from odoo.addons.liwan_payments.tests.common import LiwanPaymentsCase, branch_values
from odoo.addons.liwan_payments.tests.test_moyasar import CREDENTIALS
from odoo.addons.liwan_payments.tests.test_saved_cards import (
    CONSENT,
    TOKEN_ID,
    FakeGateway,
    gateway_token,
)
from odoo.addons.liwan_payments_customers.models import privacy_hooks as payments_hooks

NAME = 'Hind Alotaibi'
PHONE = '+966501230002'
EMAIL = 'hind@example.test'
SIGNER = 'Hind Alotaibi (CEO)'
# Valid 1x1 transparent PNG encoded as base64 for sale.order.signature (fields.Image).
SIGNATURE_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII='


class PaymentsPrivacyCase(LiwanPaymentsCase):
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
            'partner_id': cls.customer.id, 'provider_ref': 'gateway-token-1', 'liwan_consent_at': fields.Datetime.now(),
        })
        cls.statement = cls.env['liwan.payments.service']._liwan_statement_issue(cls.customer, cls.env.company)

    def chatter(self, *records):
        """How many messages the records carry, whatever their models."""
        return sum(self.env['mail.message'].search_count([('model', '=', record._name), ('res_id', '=', record.id)]) for record in records)

    @property
    def service(self):
        return self.env['liwan.customers.privacy.service'].with_user(self.admin)

    def items(self):
        return {item['key']: item for item in self.service._liwan_erase_preview(self.customer.id)['items']}


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentsPrivacy(PaymentsPrivacyCase):

    def test_the_preview_lists_orders_as_retained_and_the_payer_copy_and_tokens_as_erased(self):
        items = self.items()
        expected = {
            payments_hooks.ORDER_KEY: ('retain', 1), payments_hooks.ORDER_LINE_KEY: ('retain', 1),
            payments_hooks.ORDER_SIGNATURE_KEY: ('erase', 1),
            payments_hooks.TRANSACTION_KEY: ('erase', 1), payments_hooks.TOKEN_KEY: ('erase', 1),
            payments_hooks.STATEMENT_KEY: ('erase', 1),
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

    def test_the_export_names_the_statement_link_without_the_link_itself(self):
        path = self.env['liwan.payments.service']._liwan_statement_path(self.statement)
        content, _filename, _logged = self.service._liwan_export(self.customer.id, 'Access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        rows = list(workbook['Statement links'].values)
        self.assertEqual(rows[1][:3], (self.statement.id, self.customer.id, self.env.company.id))
        cells = [str(cell) for sheet in workbook for row in sheet.values for cell in row]
        for secret in (path.rpartition('=')[2], self.statement.token_enc):
            self.assertFalse(any(secret in cell for cell in cells))

    def test_an_erase_deletes_the_statement_link(self):
        token = self.service._liwan_erase_preview(self.customer.id)['token']
        logged, counts = self.service._liwan_erase(self.customer.id, token, NAME, 'Request')
        self.assertEqual((counts[payments_hooks.STATEMENT_KEY], logged.counts[payments_hooks.STATEMENT_KEY]), (1, 1))
        self.assertFalse(self.statement.exists())

    def test_an_erase_is_refused_while_the_caller_cannot_delete_the_statement_link(self):
        self.env['ir.rule'].create({
            'name': 'privacy test: block statement deletion',
            'model_id': self.env['ir.model']._get_id('liwan.payments.statement'),
            'domain_force': '[(0, "=", 1)]',
            'perm_read': False, 'perm_write': False, 'perm_create': False, 'perm_unlink': True,
        })
        token = self.service._liwan_erase_preview(self.customer.id)['token']
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_erase(self.customer.id, token, NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertEqual((self.statement.exists(), self.customer.name), (self.statement, NAME))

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

    def saved_moyasar_card(self):
        moyasar = self.env['payment.provider'].search([('code', '=', 'moyasar'), ('company_id', '=', self.env.company.id)], limit=1)
        moyasar.sudo().write({**CREDENTIALS, 'state': 'enabled', 'is_published': True})
        return self.env['payment.token']._liwan_save_card(self.customer, moyasar, gateway_token(), CONSENT)

    def test_an_erase_deletes_a_saved_gateway_card_at_the_gateway_first(self):
        card = self.saved_moyasar_card()
        gateway = FakeGateway()
        gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        preview = self.service._liwan_erase_preview(self.customer.id)['token']
        with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
            self.service._liwan_erase(self.customer.id, preview, NAME, 'Request')
        self.assertEqual(gateway.sent, [('DELETE', f'/tokens/{TOKEN_ID}', None)])
        card = card.with_context(active_test=False)
        self.assertEqual((card.active, card.provider_ref), (False, f'erased-{card.id}'))

    def test_an_erase_is_refused_while_the_gateway_still_holds_a_saved_card(self):
        card = self.saved_moyasar_card()
        gateway = FakeGateway()
        gateway.on('DELETE', '/tokens/', lambda _path, _body: (500, {}))
        preview = self.service._liwan_erase_preview(self.customer.id)['token']
        with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
            with self.assertRaises(CardRemovalFailed), self.env.cr.savepoint():
                self.service._liwan_erase(self.customer.id, preview, NAME, 'Request')
        self.env.invalidate_all()
        self.assertEqual((card.active, card.provider_ref, self.customer.name), (True, TOKEN_ID, NAME))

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

    def test_erase_capability_never_allows_ordinary_sale_order_writes(self):
        """``customers.erase`` clears signatures only inside a marked privacy erase, never through ordinary writes."""
        for vals in ({'client_order_ref': 'Tampered'}, {'signed_by': 'Tampered'}):
            with self.assertRaises(AccessError):
                self.order.with_user(self.admin).write(vals)
        self.assertEqual(self.order.signed_by, SIGNER)

    def _permissions_for_group(self, keys, fallback_key, group_xmlid):
        """The catalog permissions ``keys``; in a standalone bridge install without their application, a test
        permission backed by ``group_xmlid``, so the capability still grants it per company."""
        permissions = self.env['liwan.access.permission'].search([('key', 'in', keys)])
        return permissions or self.env['liwan.access.permission'].create({
            'key': fallback_key, 'name_ar': 'اختبار', 'name_en': 'Test', 'domain': 'payments_privacy_test',
            'resource': 'orders', 'action': 'write', 'description_ar': 'اختبار', 'group_xmlid': group_xmlid,
        })

    def test_cross_company_erase_and_salesman_cannot_write_other_sellers_or_foreign_company_orders(self):
        """A user with ``customers.erase`` in Company A and ``group_sale_salesman`` in Company B cannot escalate."""
        company_a = self.env.company
        company_b = self.env['res.company'].create(branch_values('Salesman Branch B', company_a))
        seller = new_test_user(self.env, login='privacy_branch_b_seller', groups='base.group_user')
        dual = new_test_user(
            self.env, login='privacy_dual_company_user', groups='liwan_core.group_employee',
            company_id=company_b.id, company_ids=[Command.set([company_a.id, company_b.id])],
        )
        # Company A: system admin (customers.erase) only. Company B: salesman role only.
        sales_permissions = self._permissions_for_group(
            ('sales.read',), 'payments_privacy_test.sales.read', 'sales_team.group_sale_salesman',
        )
        sales_role = self.env['liwan.access.role'].with_company(company_b).create({
            'key': 'payments_privacy_test_sales', 'name_ar': 'مبيعات', 'name_en': 'Test Sales',
            'type': 'custom', 'permission_ids': [Command.set(sales_permissions.ids)],
        })
        self.env['liwan.access.assignment'].create([
            {'user_id': dual.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': company_a.id},
            {'user_id': dual.id, 'role_id': sales_role.id, 'company_id': company_b.id},
        ])
        order_b_other = self.env['sale.order'].with_company(company_b).create({
            'partner_id': self.customer.id, 'company_id': company_b.id, 'user_id': seller.id,
        })
        order_b_own = self.env['sale.order'].with_company(company_b).create({
            'partner_id': self.customer.id, 'company_id': company_b.id, 'user_id': dual.id,
        })
        # Cannot write another salesperson's order in Company B.
        with self.assertRaises(AccessError):
            order_b_other.with_user(dual).with_company(company_b).write({'client_order_ref': 'Escalated'})
        # Cannot write Company A's order outside privacy erase (no sales role in Company A).
        with self.assertRaises(AccessError):
            self.order.with_user(dual).with_company(company_a).write({'client_order_ref': 'Escalated'})
        # Can still write their own order in Company B.
        order_b_own.with_user(dual).with_company(company_b).write({'client_order_ref': 'Own edit'})
        self.assertEqual(order_b_own.client_order_ref, 'Own edit')

    def test_system_admin_with_finance_invoicing_writes_sale_orders_only_in_finance_company(self):
        """``account.group_account_invoice`` grants ``sale.order`` write with no group rule: preserve it per company."""
        company_a = self.env.company
        company_b = self.env['res.company'].create(branch_values('Finance Only Branch B', company_a))
        seller = new_test_user(self.env, login='privacy_finance_seller', groups='base.group_user')
        user = new_test_user(
            self.env, login='privacy_admin_plus_finance', groups='liwan_core.group_employee',
            company_id=company_b.id, company_ids=[Command.set([company_a.id, company_b.id])],
        )
        finance_perms = self._permissions_for_group(
            ('finance.invoices.read', 'finance.invoices.manage'),
            'payments_privacy_test.account.invoice', 'account.group_account_invoice',
        )
        finance_role = self.env['liwan.access.role'].with_company(company_b).create({
            'key': 'payments_privacy_test_finance', 'name_ar': 'مالية', 'name_en': 'Test Finance',
            'type': 'custom', 'permission_ids': [Command.set(finance_perms.ids)],
        })
        # Company A: role_system_admin (customers.erase) only. Company B: Finance invoicing only (no Sales role).
        self.env['liwan.access.assignment'].create([
            {'user_id': user.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': company_a.id},
            {'user_id': user.id, 'role_id': finance_role.id, 'company_id': company_b.id},
        ])
        order_b = self.env['sale.order'].with_company(company_b).create({
            'partner_id': self.customer.id, 'company_id': company_b.id, 'user_id': seller.id,
        })
        # Finance invoicing user CAN write Company B's sale.order (no Sales role needed, no restricting group rule).
        order_b.with_user(user).with_company(company_b).write({'client_order_ref': 'Invoiced'})
        self.assertEqual(order_b.client_order_ref, 'Invoiced')
        # STILL blocked in Company A where they hold only customers.erase (no Finance/Sales role).
        with self.assertRaises(AccessError):
            self.order.with_user(user).with_company(company_a).write({'client_order_ref': 'Blocked'})

    def test_write_blocked_order_refuses_erase_before_any_write(self):
        """A caller who can read a signed order but cannot write it gets 409 ``erase_incomplete`` before any write."""
        self.env['ir.rule'].create({
            'name': 'privacy test: block order writes',
            'model_id': self.env['ir.model']._get_id('sale.order'),
            'domain_force': '[(0, "=", 1)]',
            'perm_read': False, 'perm_write': True, 'perm_create': False, 'perm_unlink': False,
        })
        preview = self.service._liwan_erase_preview(self.customer.id)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_erase(self.customer.id, preview['token'], NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertIn(
            {'key': payments_hooks.ORDER_SIGNATURE_KEY, 'owner': 'liwan_payments_customers',
             'reason': 'caller_cannot_reach_all_records'},
            caught.exception.details['incomplete'],
        )
        self.env.invalidate_all()
        self.assertEqual((self.customer.name, self.order.signed_by, self.tx.partner_email), (NAME, SIGNER, EMAIL))
        self.assertFalse(self.env['liwan.customers.privacy.request'].search([('partner_id', '=', self.customer.id)]))

    def test_order_with_signature_image_only_and_no_signed_by_is_covered_and_cleared(self):
        """``order_signature_domain`` matches an order that carries ``signature`` even when ``signed_by`` is empty."""
        sig_only = self.env['liwan.customers.service']._liwan_create({'name': 'Sig Only', 'phone': '+966501230099'})
        order = self.env['sale.order'].create({
            'partner_id': sig_only.id, 'signed_by': False, 'signature': SIGNATURE_PNG,
        })
        preview = self.service._liwan_erase_preview(sig_only.id)
        self.assertEqual(preview['incomplete'], [])
        by_key = {item['key']: item for item in preview['items']}
        self.assertEqual(
            (by_key[payments_hooks.ORDER_SIGNATURE_KEY]['action'], by_key[payments_hooks.ORDER_SIGNATURE_KEY]['count'],
             by_key[payments_hooks.ORDER_SIGNATURE_KEY]['complete']),
            ('erase', 1, True),
        )
        _logged, counts = self.service._liwan_erase(sig_only.id, preview['token'], 'Sig Only', 'Request')
        self.assertEqual(counts[payments_hooks.ORDER_SIGNATURE_KEY], 1)
        self.env.invalidate_all()
        self.assertFalse(order.signature)
        self.assertFalse(self.env['ir.attachment'].search_count([
            ('res_model', '=', 'sale.order'), ('res_id', '=', order.id), ('res_field', '=', 'signature'),
        ]))
