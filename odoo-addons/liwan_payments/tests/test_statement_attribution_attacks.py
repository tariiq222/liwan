# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Whose row it is, cell by cell: a contact of customer A moves, leaves, becomes a company or is archived."""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import branch_values, company_values
from .test_refunds import LiwanRefundCase
from .test_saved_cards import SavedCardCase
from odoo.addons.liwan_payments.models.payment_transaction import PaymentTransaction

# What happens to contact C of customer A, and whose an unallocated receipt made on C and one that paid A's invoice are.
COLUMNS = {
    'reparent': ('new_customer', None),
    'independent': ('contact', None),
    'company_flag': ('contact', None),
    'contact_archived': ('payer', 'payer'),
    'customer_archived': ('payer', 'payer'),
}
STOCK_FIXED = (
    'Stock Odoo now books it on the customer of what it settles, gives back or corrects: delete the workaround, this canary and '
    'its half of row 5 of docs/odoo-update-assessment.md, section 9.'
)


class AttributionHelpers:
    """A contact C of customer A, the customer B it may move to, and what each statement lists."""

    def parties(self):
        payer, new_customer = self.env['res.partner'].create([
            {'name': name, 'is_company': True} for name in ('Attribution A', 'Attribution B')
        ])
        contact = self.env['res.partner'].create({'name': 'Attribution C', 'parent_id': payer.id})
        return {'payer': payer, 'contact': contact, 'new_customer': new_customer}

    def apply(self, column, parties):
        contact = parties['contact']
        if column == 'reparent':
            contact.parent_id = parties['new_customer']
        elif column == 'independent':
            contact.parent_id = False
        elif column == 'company_flag':
            contact.is_company = True
        elif column == 'contact_archived':
            contact.active = False
        else:
            parties['payer'].active = False

    def listed(self, partner):
        """``(invoices, payments)`` of the statement of ``partner``."""
        statement, _token = self.statement_link(partner)
        service = self.env['liwan.payments.service']
        return (
            service._liwan_statement_invoices(statement, False, None, 0)[0],
            service._liwan_statement_payments(statement, None, 0)[0],
        )

    def owners(self, record, parties):
        """The names of the parties whose statement lists ``record``; a contact has no statement."""
        index = 0 if record._name == 'account.move' else 1
        return sorted(
            name for name, partner in parties.items()
            if partner == partner.commercial_partner_id and record in self.listed(partner)[index]
        )

    def assert_owner(self, record, owner, parties):
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(self.owners(record, parties), [owner] if owner else [])

    def receipt(self, partner, amount=50.0, payment_type='inbound'):
        payment = self.env['account.payment'].create({
            'payment_type': payment_type, 'partner_type': 'customer', 'partner_id': partner.id, 'amount': amount,
            'currency_id': self.env.ref('base.SAR').id,
            'journal_id': self.env['account.journal'].search([
                ('company_id', '=', self.env.company.id), ('type', '=', 'bank'),
            ], limit=1).id,
        })
        payment.action_post()
        self.assertIn(payment.state, ('in_process', 'paid'))
        self.assertTrue(payment.move_id)
        return payment

    def allocate(self, payment, document):
        (payment.move_id.line_ids | document.line_ids).filtered(
            lambda line: line.account_id.account_type == 'asset_receivable' and not line.reconciled,
        ).reconcile()

    def online(self, document, amount=115.0, payer=None):
        """A gateway payment of ``document`` by ``payer``, the contact it is addressed to by default."""
        tx = self.paymob_transaction(amount, invoice_ids=[Command.set(document.ids)])
        tx.partner_id = payer or document.partner_id
        tx._set_done()
        tx._post_process()
        return tx

    def gateway_refund(self, tx, amount):
        refund = tx._create_child_transaction(amount, is_refund=True)
        refund._set_done()
        refund._post_process()
        return refund.payment_id

    def credit_by_wizard(self, document):
        wizard = self.env['account.move.reversal'].with_context(
            active_model='account.move', active_ids=document.ids,
        ).create({'journal_id': document.journal_id.id})
        return self.env['account.move'].browse(wizard.refund_moves()['res_id'])

    def debit_by_wizard(self, document):
        wizard = self.env['account.debit.note'].with_context(
            active_model='account.move', active_ids=document.ids,
        ).create({'copy_lines': True})
        return self.env['account.move'].browse(wizard.create_debit()['res_id'])

    def register(self, document):
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=document.ids,
        ).create({})
        return wizard._create_payments()

    def booked_on(self, move):
        return sorted(set(move.line_ids.partner_id.mapped('name')))


@tagged('post_install', '-at_install', 'liwan')
class TestAttributionCells(AttributionHelpers, SavedCardCase):

    def test_invoice_and_every_kind_of_payment_made_before_the_move(self):
        for column, (unallocated, allocated) in COLUMNS.items():
            with self.subTest(column=column):
                p = self.parties()
                invoice, settled = self.invoice_for(p['contact']), self.invoice_for(p['payer'])
                gateway = self.online(invoice).payment_id
                on_customer = self.receipt(p['payer'])
                loose = self.receipt(p['contact'])
                crossing = self.receipt(p['contact'], 500.0)
                self.allocate(crossing, settled)
                self.apply(column, p)
                self.assert_owner(invoice, 'payer', p)
                self.assert_owner(gateway, 'payer', p)
                self.assert_owner(on_customer, 'payer', p)
                self.assert_owner(loose, unallocated, p)
                self.assert_owner(crossing, allocated, p)

    def test_partial_receipts(self):
        for column, (unallocated, allocated) in COLUMNS.items():
            with self.subTest(column=column):
                p = self.parties()
                first, second = self.invoice_for(p['contact']), self.invoice_for(p['contact'])
                on_customer, on_contact = self.receipt(p['payer'], 40.0), self.receipt(p['contact'], 40.0)
                self.allocate(on_customer, first)
                self.allocate(on_contact, second)
                self.apply(column, p)
                self.assert_owner(on_customer, 'payer', p)
                self.assert_owner(on_contact, allocated, p)

    def test_money_taken_and_given_back_after_the_move(self):
        for column in COLUMNS:
            with self.subTest(column=column):
                p = self.parties()
                paid_before, open_one, by_finance = (self.invoice_for(p['contact']) for _index in range(3))
                earlier = self.online(paid_before)
                self.apply(column, p)
                self.assert_owner(self.online(open_one).payment_id, 'payer', p)
                self.assert_owner(self.register(by_finance), 'payer', p)
                refund = self.gateway_refund(earlier, 40.0)
                self.assertEqual(refund.payment_type, 'outbound')
                self.assert_owner(refund, 'payer', p)
                self.assert_owner(earlier.payment_id, 'payer', p)

    def test_notes_made_by_the_stock_wizards_after_the_move(self):
        for column in COLUMNS:
            if column == 'customer_archived':
                continue
            with self.subTest(column=column):
                p = self.parties()
                invoice = self.invoice_for(p['contact'])
                self.apply(column, p)
                credit = self.credit_by_wizard(invoice)
                credit.action_post()
                self.assertEqual(self.booked_on(credit), ['Attribution A'])
                invoice_again = credit._reverse_moves([credit._liwan_reversal_values()])
                invoice_again.action_post()
                self.assert_owner(invoice_again, 'payer', p)
                if 'debit_origin_id' in self.env['account.move']._fields:
                    debit = self.debit_by_wizard(invoice)
                    debit.action_post()
                    self.assertEqual(self.booked_on(debit), ['Attribution A'])
                    self.assert_owner(debit, 'payer', p)

    def test_canary_stock_still_books_a_payment_on_the_present_customer(self):
        """Fails once stock books a payment and a refund right without ``payment.transaction._create_payment``."""
        p = self.parties()
        paid_before, open_one = (self.invoice_for(p['contact']) for _index in range(2))
        earlier = self.online(paid_before)
        self.apply('reparent', p)
        self.patch(PaymentTransaction, '_create_payment', lambda tx, **values: super(PaymentTransaction, tx)._create_payment(**values))
        for payment in (self.online(open_one, payer=p['contact']).payment_id, self.gateway_refund(earlier, 40.0)):
            with self.subTest(payment_type=payment.payment_type):
                self.assertEqual(payment.partner_id, p['new_customer'], STOCK_FIXED)

    def test_canary_stock_still_books_a_note_on_the_present_customer(self):
        """Fails once stock books a note right without ``account.move._liwan_note_values``."""
        p = self.parties()
        invoice = self.invoice_for(p['contact'])
        # Without the hook of ``liwan_finance`` too, which addresses the invoice itself to its customer.
        with patch.object(self.registry['res.partner'], '_liwan_contacts_left', lambda _partners, _former: None, create=True):
            self.apply('reparent', p)
        self.assertEqual(invoice.partner_id, p['contact'])
        self.patch(self.registry['account.move'], '_liwan_note_values', lambda _moves, vals: vals)
        notes = [self.credit_by_wizard(invoice)]
        if 'debit_origin_id' in self.env['account.move']._fields:
            notes.append(self.debit_by_wizard(invoice))
        for note in notes:
            with self.subTest(move_type=note.move_type):
                self.assertEqual(self.booked_on(note), ['Attribution B'], STOCK_FIXED)

    def test_a_note_drafted_before_the_move_and_posted_after(self):
        if 'debit_origin_id' not in self.env['account.move']._fields:
            self.skipTest('stock account_debit_note is not installed')
        for column in ('reparent', 'independent', 'company_flag'):
            for touch in ('nothing', 'line', 'date'):
                with self.subTest(column=column, touch=touch):
                    p = self.parties()
                    debit = self.debit_by_wizard(self.invoice_for(p['contact']))
                    self.apply(column, p)
                    self.touch(debit, touch)
                    debit.action_post()
                    self.assert_owner(debit, 'payer', p)

    def test_an_issued_invoice_reset_and_posted_again_after_the_move(self):
        for column in ('reparent', 'independent', 'company_flag'):
            for touch in ('nothing', 'line', 'date'):
                with self.subTest(column=column, touch=touch):
                    p = self.parties()
                    invoice = self.invoice_for(p['contact'])
                    payment = self.online(invoice, 40.0).payment_id
                    self.apply(column, p)
                    invoice.button_draft()
                    self.touch(invoice, touch)
                    invoice.action_post()
                    self.assert_owner(invoice, 'payer', p)
                    self.assert_owner(payment, 'payer', p)

    def touch(self, draft, what):
        """Edit a draft without naming its customer."""
        if what == 'line':
            draft.invoice_line_ids = [Command.create({'name': 'Extra', 'price_unit': 10.0, 'tax_ids': []})]
        elif what == 'date':
            draft.invoice_date_due = '2026-12-27'

    def test_a_draft_invoice_posted_after_the_move(self):
        for column in ('reparent', 'independent'):
            with self.subTest(column=column):
                p = self.parties()
                draft = self.invoice_for(p['contact']).copy({'invoice_date': '2026-10-28'})
                self.apply(column, p)
                draft.action_post()
                self.assert_owner(draft, 'payer', p)

    def test_a_saved_card_is_charged_only_for_its_own_customers_invoice(self):
        for index, column in enumerate(COLUMNS):
            with self.subTest(column=column):
                p = self.parties()
                invoice = self.invoice_for(p['contact'])
                contacts_card = self.save_card(p['contact'], token_id=f'token_contact_{index}')
                self.apply(column, p)
                stays = column in ('contact_archived', 'customer_archived')
                strangers = self.save_card(p['new_customer'], token_id=f'token_stranger_{index}')
                self.gateway.sent.clear()
                self.assertEqual(self.charge(invoice, strangers)['reason'], 'token_other_owner')
                self.assertFalse(self.gateway.sent)
                if stays:
                    self.assertEqual(self.charge(invoice, contacts_card)['state'], 'paid')
                    continue
                self.assertEqual(self.charge(invoice, contacts_card)['reason'], 'token_other_owner')
                self.assertEqual(self.charge(invoice)['reason'], 'no_card')
                self.assertFalse(self.gateway.sent)
                own = self.save_card(p['payer'], token_id=f'token_payer_{index}')
                self.assertEqual(self.charge(invoice)['state'], 'paid')
                self.assertEqual(self.attempts(invoice).token_id, own)

    def test_a_card_is_listed_only_for_the_partner_it_was_saved_for(self):
        for index, column in enumerate(('reparent', 'independent', 'company_flag')):
            with self.subTest(column=column):
                p = self.parties()
                card = self.save_card(p['contact'], token_id=f'token_listed_{index}')
                self.apply(column, p)
                service = self.env['liwan.payments.service']
                seen = sorted(
                    name for name, partner in p.items()
                    if partner == partner.commercial_partner_id
                    and card in service._liwan_statement_cards(self.statement_link(partner)[0])
                )
                self.assertEqual(seen, [] if column == 'reparent' else ['contact'])

    def test_the_card_of_a_customer_that_became_a_contact_pays_no_invoice_of_its_contacts(self):
        p = self.parties()
        p['payer'].is_company = False
        payers_card = self.save_card(p['payer'], token_id='token_former_customer')
        p['payer'].parent_id = p['new_customer']
        self.assertEqual(self.charge(self.invoice_for(p['contact']), payers_card)['reason'], 'token_other_owner')

    def test_a_sub_company_that_stops_being_a_company_gives_its_rows_to_the_parent(self):
        """The mirror of a contact that becomes a company: Odoo re-books nothing, the items name a contact again."""
        p = self.parties()
        p['contact'].is_company = True
        paid, second, third = (self.invoice_for(p['contact']) for _index in range(3))
        payment = self.online(paid).payment_id
        own_card = self.save_card(p['contact'], token_id='token_sub_company')
        parents_card = self.save_card(p['payer'], token_id='token_parent')
        for record in (paid, second, payment):
            self.assert_owner(record, 'contact', p)
        self.assertEqual(self.charge(second, parents_card)['reason'], 'token_other_owner')

        with self.join_before_the_refusal():
            p['contact'].is_company = False
        for record in (paid, second, payment):
            self.assert_owner(record, 'payer', p)
        cards = self.env['liwan.payments.service']._liwan_statement_cards(self.statement_link(p['payer'])[0])
        self.assertEqual(cards, parents_card, 'the card of the former company is on no statement')
        self.assertEqual(self.charge(second, parents_card)['state'], 'paid')
        self.assertEqual(self.charge(third, own_card)['state'], 'paid', 'it is still the card of the invoice contact')

    def test_a_company_filed_under_another_keeps_everything(self):
        p = self.parties()
        invoice = self.invoice_for(p['contact'])
        payment = self.online(invoice).payment_id
        open_one = self.invoice_for(p['payer'])
        parents_card = self.save_card(p['new_customer'], token_id='token_parent_company')
        p['payer'].parent_id = p['new_customer']
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual((self.owners(invoice, p), self.owners(payment, p)), (['payer'], ['payer']))
        self.assertEqual(self.charge(open_one, parents_card)['reason'], 'token_other_owner')

    def test_a_sub_company_is_its_own_customer(self):
        p = self.parties()
        p['contact'].is_company = True
        invoice = self.invoice_for(p['contact'])
        payment = self.online(invoice).payment_id
        parents_card = self.save_card(p['payer'], token_id='token_parent_of_sub')
        self.assert_owner(invoice, 'contact', p)
        self.assert_owner(payment, 'contact', p)
        self.assertEqual(self.charge(self.invoice_for(p['contact']), parents_card)['reason'], 'token_other_owner')

    def test_a_gateway_payment_and_refund_are_listed_without_an_outstanding_account_on_the_method_line(self):
        journals = (self.paymob | self.moyasar).sudo().journal_id
        lines = self.env['account.payment.method.line'].search([('journal_id', 'in', journals.ids)])
        lines.payment_account_id = False
        p = self.parties()
        invoice = self.invoice_for(p['payer'])
        tx = self.online(invoice)
        self.assertFalse(tx.payment_id.payment_method_line_id.payment_account_id)
        refund = self.gateway_refund(tx, 40.0)
        for payment in (tx.payment_id, refund):
            self.assertTrue(payment.move_id, payment.name)
            self.assertEqual(payment.move_id.state, 'posted')
        statement, token = self.statement_link(p['payer'])
        response = self.api('GET', f'/api/v1/public/payments/statements/{statement.id}/payments?access_token={token}')
        self.assertEqual(
            sorted((item['kind'], item['amount']) for item in response.json()['items']),
            [('payment', 115.0), ('refund', 40.0)], response.text,
        )
        self.assertEqual(refund.payment_type, 'outbound')
        card = self.save_card(p['payer'], token_id='token_no_outstanding')
        charged = self.invoice_for(p['payer'])
        self.assertEqual(self.charge(charged, card)['state'], 'paid')
        self.assertIn(self.attempts(charged).payment_id, self.listed(p['payer'])[1])

    def test_a_posted_invoice_and_a_branch_do_not_change_company(self):
        second_root = self.env['res.company'].create(company_values('Attribution second root'))
        invoice = self.invoice_for(self.parties()['contact'])
        branch = self.env['res.company'].create(branch_values('Attribution branch', self.env.company))
        for record, values in ((invoice, {'company_id': second_root.id}), (branch, {'parent_id': second_root.id})):
            with self.subTest(record=record._name), self.assertRaises(UserError), self.env.cr.savepoint():
                record.write(values)
                self.env.flush_all()


@tagged('post_install', '-at_install', 'liwan')
class TestAttributionOrders(AttributionHelpers, LiwanRefundCase):
    """An online order takes money before any invoice may exist."""

    def paid_deposit(self):
        """An online order of contact C with half of it paid."""
        p = self.parties()
        (p['payer'] | p['contact'] | p['new_customer']).property_product_pricelist = self.customer.property_product_pricelist
        order = self.service_api._liwan_new_order(self.env.company, p['contact'], 0.5)
        self.service_api._liwan_add_line(order, self.service)
        order = self.env['sale.order'].browse(order.id)
        tx = self.paymob_transaction(57.5, sale_order_ids=[Command.set(order.ids)], partner_id=p['contact'].id)
        tx._set_done()
        tx._post_process()
        return p, order, tx

    def test_a_deposit_invoiced_on_payment_stays_with_the_payer_after_the_move(self):
        for column in ('reparent', 'independent'):
            with self.subTest(column=column):
                p, order, tx = self.paid_deposit()
                self.apply(column, p)
                self.assert_owner(order.invoice_ids, 'payer', p)
                self.assert_owner(tx.payment_id, 'payer', p)
