# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A contact that signed or paid an order and then left its customer: an erase of the contact clears its signature and
payer details wherever they are, and only its own export shows them."""
import io

import openpyxl

from odoo import Command, fields
from odoo.tests import tagged

from .test_contact_orders import ContactOrdersCase
from .test_payments_privacy import SIGNATURE_PNG
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments_customers.models import privacy_hooks as payments_hooks

SIGNER = 'The contact in person'
OTHER_SIGNER = 'Somebody else'
SIGNATURE_SHEET = 'Signatures on other orders'


class MovedPrivacyCase(ContactOrdersCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A partner link no privacy hook covers refuses every erase; the terms of the fixture are not under test here.
        cls.env['account.analytic.distribution.model'].search([]).unlink()

    @property
    def privacy(self):
        return self.env['liwan.customers.privacy.service'].with_user(self.admin)

    def erase(self, party=None):
        """Preview and erase ``party`` (default: the contact); the preview's items by key."""
        party = party or self.contact
        preview = self.privacy._liwan_erase_preview(party.id)
        self.assertEqual(preview['incomplete'], [])
        logged, _counts = self.privacy._liwan_erase(party.id, preview['token'], party.name, 'Request')
        self.assertTrue(logged)
        return {item['key']: item for item in preview['items']}

    def export(self, party):
        """The rows of every sheet of the export of ``party``, by title."""
        content, _filename, logged = self.privacy._liwan_export(party.id, 'Access request')
        self.assertNotIn('incomplete', logged.counts)
        return {sheet.title: list(sheet.values) for sheet in openpyxl.load_workbook(io.BytesIO(content))}


@tagged('post_install', '-at_install', 'liwan')
class TestMovedSignatures(MovedPrivacyCase):

    def sent_order(self, signed_by=None):
        order = self.order_of()
        order.action_quotation_sent()
        if signed_by:
            self.sign(order, signed_by)
        return order

    def sign(self, order, signed_by):
        order.write({'signed_by': signed_by, 'signature': SIGNATURE_PNG, 'signed_on': fields.Datetime.now()})

    def signature(self, order):
        """What the order carries: the name, whether there is an image, and the contact it is linked to."""
        self.env.invalidate_all()
        return order.signed_by, bool(order.signature), order.liwan_signer_id

    def test_the_erase_clears_the_signature_and_leaves_the_order_with_its_customer(self):
        order = self.sent_order(SIGNER)
        order.action_confirm()
        self.leave()
        self.assertEqual(self.signature(order), (SIGNER, True, self.contact))
        before, lines = self.rows('sale_order', order.ids), self.rows('sale_order_line', order.order_line.ids)
        items = self.erase()
        self.assertEqual(
            (items[payments_hooks.ORDER_SIGNATURE_KEY]['count'], items[payments_hooks.ORDER_KEY]['count']), (1, 0),
        )
        self.assertEqual(self.signature(order), (False, False, self.env['res.partner']))
        self.assertFalse(self.env['ir.attachment'].search_count([
            ('res_model', '=', 'sale.order'), ('res_id', '=', order.id), ('res_field', '=', 'signature'),
        ]))
        self.assertEqual(
            self.changes(before, self.rows('sale_order', order.ids)),
            {order.id: {'signed_by': (SIGNER, None), 'liwan_signer_id': (self.contact.id, None)}},
        )
        self.assertEqual(self.changes(lines, self.rows('sale_order_line', order.order_line.ids)), {})
        self.assertEqual(order.partner_id, self.old)

    def test_a_signature_made_after_the_move_is_not_the_contacts(self):
        unsigned, replaced = self.sent_order(), self.sent_order(SIGNER)
        self.leave()
        self.assertFalse(unsigned.liwan_signer_id)
        for order in (unsigned, replaced):
            self.sign(order, OTHER_SIGNER)
        self.assertEqual(self.erase()[payments_hooks.ORDER_SIGNATURE_KEY]['count'], 0)
        for order in (unsigned, replaced):
            self.assertEqual(self.signature(order), (OTHER_SIGNER, True, self.env['res.partner']))

    def test_a_second_move_keeps_the_first_signer(self):
        order = self.sent_order(SIGNER)
        self.leave()
        with self.join_before_the_refusal():
            self.old.write({'is_company': False, 'parent_id': self.elsewhere.id})
        self.old.write({'parent_id': False})
        self.assertEqual((order.partner_id, order.liwan_signer_id), (self.elsewhere, self.contact))
        self.erase()
        self.assertEqual(self.signature(order), (False, False, self.env['res.partner']))

    def test_the_export_of_the_contact_gives_only_the_number_and_the_name(self):
        order = self.sent_order(SIGNER)
        own = self.sent_order()
        self.leave()
        made_later = self.sent_order(OTHER_SIGNER)
        sheets = self.export(self.contact)
        self.assertEqual(sheets[SIGNATURE_SHEET], [('number', 'signed_by'), (order.name, SIGNER)])
        self.assertEqual([row[1] for row in sheets['Online orders'][1:]], [made_later.name])
        cells = {cell for rows in sheets.values() for row in rows for cell in row}
        self.assertFalse(cells & {self.old.name, own.name})

    def test_a_request_about_the_new_company_hides_the_order_and_clears_the_signature(self):
        order = self.sent_order(SIGNER)
        self.leave()
        sheets = self.export(self.new)
        self.assertEqual(sheets[SIGNATURE_SHEET], [('number', 'signed_by')])
        cells = {cell for rows in sheets.values() for row in rows for cell in row}
        self.assertIn(self.contact.name, cells)
        self.assertFalse(cells & {order.name, SIGNER, self.old.name})
        before, lines = self.rows('sale_order', order.ids), self.rows('sale_order_line', order.order_line.ids)
        self.assertEqual(self.erase(self.new)[payments_hooks.ORDER_SIGNATURE_KEY]['count'], 1)
        self.assertEqual(self.signature(order), (False, False, self.env['res.partner']))
        self.assertEqual(
            self.changes(before, self.rows('sale_order', order.ids)),
            {order.id: {'signed_by': (SIGNER, None), 'liwan_signer_id': (self.contact.id, None)}},
        )
        self.assertEqual(self.changes(lines, self.rows('sale_order_line', order.order_line.ids)), {})
        self.assertEqual(order.partner_id, self.old)

    def test_the_erase_of_the_new_company_is_refused_when_the_order_cannot_be_written(self):
        order = self.sent_order(SIGNER)
        self.leave()
        self.env['ir.rule'].create({
            'name': 'moved signatures test: block order writes', 'model_id': self.env['ir.model']._get_id('sale.order'),
            'domain_force': '[(0, "=", 1)]', 'perm_read': False, 'perm_write': True, 'perm_create': False, 'perm_unlink': False,
        })
        preview = self.privacy._liwan_erase_preview(self.new.id)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.privacy._liwan_erase(self.new.id, preview['token'], self.new.name, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertEqual(
            [item['key'] for item in caught.exception.details['incomplete']], [payments_hooks.ORDER_SIGNATURE_KEY],
        )
        self.assertEqual(self.signature(order), (SIGNER, True, self.contact))
        self.assertEqual((self.new.name, self.contact.name), ('New customer', 'Contact'))

    def test_a_request_about_an_independent_contact_shows_and_clears_it(self):
        order = self.sent_order(SIGNER)
        self.leave(parent_id=False)
        self.assertEqual(self.contact.commercial_partner_id, self.contact)
        self.assertEqual(self.export(self.contact)[SIGNATURE_SHEET][1:], [(order.name, SIGNER)])
        self.assertEqual(self.erase()[payments_hooks.ORDER_SIGNATURE_KEY]['count'], 1)
        self.assertEqual(self.signature(order), (False, False, self.env['res.partner']))

    def test_the_requested_party_is_found_above_a_contact_that_is_no_party(self):
        between = self.env['res.partner'].create({'name': 'No party', 'parent_id': self.new.id})
        self.contact.parent_id = between
        family = self.env['liwan.customers.privacy.hooks']._liwan_subject_partners(self.new)
        self.assertNotIn(between, family)
        self.assertIn(self.contact, family)
        self.assertEqual(payments_hooks.requested_party(family), self.new)
        self.assertEqual(payments_hooks.requested_party(self.contact), self.contact)


@tagged('post_install', '-at_install', 'liwan')
class TestMovedTransactions(MovedPrivacyCase):
    """What the contact paid for its former customer: only the contact's own export shows it, every erase of the contact
    clears the payer's copy."""

    def paid_for_old(self):
        """An order of the former customer the contact paid 40 of 115 for, and the payer's copy the payment holds."""
        order = self.online_order()
        payment = self.pay(order, 40.0)
        self.leave()
        self.assertEqual((order.partner_id, payment.payment_id.partner_id, payment.partner_id), (self.old, self.old, self.contact))
        return order, payment

    def payer(self, payment):
        self.env.invalidate_all()
        return payment.partner_name, payment.partner_email

    def test_a_request_about_the_new_company_hides_the_payment_and_clears_the_payer(self):
        order, payment = self.paid_for_old()
        refund = payment._create_child_transaction(5.0, is_refund=True)
        # Not settled: a recorded payment is an accounting record, which the administrator may not read.
        own = self.paymob_transaction(30.0, sale_order_ids=[Command.set(self.online_order().ids)])
        sheets = self.export(self.new)
        self.assertEqual([row[1] for row in sheets['Payment transactions'][1:]], [own.reference])
        cells = {cell for rows in sheets.values() for row in rows for cell in row}
        self.assertFalse(cells & {order.name, payment.reference, refund.reference, self.old.name})
        recorded = (payment.payment_id, payment.payment_id.partner_id, payment.amount, payment.state, order.amount_total)
        self.assertEqual(self.erase(self.new)[payments_hooks.TRANSACTION_KEY]['count'], 3)
        self.assertEqual([self.payer(tx) for tx in (payment, refund, own)], [(False, False)] * 3)
        self.assertEqual(
            (payment.payment_id, payment.payment_id.partner_id, payment.amount, payment.state, order.amount_total), recorded,
        )
        self.assertEqual((order.partner_id, payment.payment_id.partner_id), (self.old, self.old))

    def test_a_request_about_the_contact_covers_the_payment(self):
        for values in ({'parent_id': self.new.id}, {'parent_id': False}):
            with self.subTest(values=values), self.env.cr.savepoint() as savepoint:
                order = self.online_order()
                payment = self.pay(order, 40.0)
                self.leave(**values)
                self.assertIn(payment.reference, [row[1] for row in self.export(self.contact)['Payment transactions']])
                self.assertEqual(self.erase()[payments_hooks.TRANSACTION_KEY]['count'], 1)
                self.assertEqual((self.payer(payment), payment.amount), ((False, False), 40.0))
                savepoint.rollback()
                self.env.invalidate_all()

    def test_an_order_the_caller_cannot_see_is_not_taken_for_the_companys_own(self):
        order, payment = self.paid_for_old()
        self.env['ir.rule'].create([
            {
                'name': f'moved transactions test: hide {model}', 'model_id': self.env['ir.model']._get_id(model),
                'domain_force': '[(0, "=", 1)]',
            } for model in ('sale.order', 'account.payment', 'account.move')
        ])
        self.assertFalse(self.env['sale.order'].with_user(self.admin).search_count([('id', '=', order.id)]))
        self.assertTrue(self.env['payment.transaction'].with_user(self.admin).search_count([('id', '=', payment.id)]))
        content, _filename, _logged = self.privacy._liwan_export(self.new.id, 'Access request')
        rows = list(openpyxl.load_workbook(io.BytesIO(content))['Payment transactions'].values)
        self.assertEqual(len(rows), 1)
