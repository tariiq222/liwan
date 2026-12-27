# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A partial credit note totals exactly what is given back, and the last one of an invoice what is left of each of its lines."""
from odoo import Command
from odoo.tests import tagged

from .common import LiwanPayerCase
from .test_vat_registered import SAUDI_VAT

# How far stock's own rounding takes a tax of 15% from its base times 15%, when the tax is rounded from the total.
TAX_ROUNDING = 0.00576


@tagged('post_install', '-at_install', 'liwan')
class TestCreditNoteAmounts(LiwanPayerCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.write({'vat': SAUDI_VAT, 'liwan_vat_registered': True})
        cls._unlink_zatca_when_registered(cls.env.company)

        def tax(name, amount=15.0, **values):
            return cls.env['account.tax'].create({
                'name': name, 'type_tax_use': 'sale', 'amount': amount, 'price_include_override': 'tax_excluded', **values,
            })
        excluded, zero = tax('Excluded'), tax('Zero', 0.0)
        included, fixed = tax('Included', price_include_override='tax_included'), tax('Fixed', 5.0, amount_type='fixed')
        cls.taxes = {
            'excluded': (excluded, excluded, excluded), 'included': (included, included, included), 'fixed': (fixed, fixed, fixed),
            'fixed and excluded': (fixed | excluded,) * 3, 'two rates': (excluded, zero, excluded), 'none': (zero.browse(),) * 3,
        }

    def round_by(self, method):
        """The rounding method of the company. ``liwan_finance`` refuses rounding per line to a Saudi company, so it is set below the ORM."""
        self.env.flush_all()
        self.env.cr.execute('UPDATE res_company SET tax_calculation_rounding_method = %s WHERE id = %s', [method, self.env.company.id])
        self.env.invalidate_all()

    def posted(self, lines):
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.customer.id, 'currency_id': self.env.ref('base.SAR').id,
            'invoice_date': '2026-10-28', 'invoice_line_ids': [Command.create({
                'name': f'Line {number}', 'quantity': quantity, 'price_unit': price, 'discount': discount, 'tax_ids': [Command.set(taxes.ids)],
            }) for number, (quantity, price, discount, taxes) in enumerate(lines)],
        })
        invoice.action_post()
        return invoice

    def credit(self, invoice, *amounts):
        """The notes that give back ``amounts`` of ``invoice``, then the one that gives back what is left."""
        notes = invoice.browse()
        for amount in (*amounts, None):
            amount = invoice.currency_id.round(invoice.amount_total - sum(notes.mapped('amount_total'))) if amount is None else amount
            note = invoice._liwan_reversal(amount, notes)
            self.assertEqual(note.amount_total, amount)
            self.assert_plain(note)
            note.action_post()
            self.assertEqual(note.amount_total, amount)
            notes |= note
        return notes

    def assert_plain(self, note):
        """No line turns negative, each line is its quantity times its price, and each tax is its rate of its base."""
        for line in note.invoice_line_ids:
            self.assertGreater(line.quantity, 0.0)
            self.assertGreaterEqual(line.price_unit, 0.0)
            self.assertGreaterEqual(line.price_subtotal, 0.0)
            if 'Included' in line.tax_ids.mapped('name'):
                made, delta = line.price_total, 0.02
            else:
                made, delta = line.price_subtotal, 0.0051
            self.assertAlmostEqual(line.quantity * line.price_unit * (1 - line.discount / 100), made, delta=delta)
        for line in note.line_ids.filtered(lambda line: line.tax_line_id.amount_type == 'percent'):
            self.assertAlmostEqual(line.amount_currency, line.tax_base_amount * line.tax_line_id.amount / 100, delta=self.tax_rounding)

    def assert_given_back(self, invoice, notes):
        """``notes`` give back each line of ``invoice`` whole, as it is booked: its quantity, its amount and its taxes."""
        given_back = [booked for note in notes for booked in note._liwan_booked_lines()]
        for line in invoice._liwan_booked_lines():
            copies = [booked for booked in given_back if booked.base_line['record'].name == line.base_line['record'].name]
            self.assertAlmostEqual(sum(copy.quantity for copy in copies), line.quantity)
            for part, amount in line.amounts.items():
                self.assertAlmostEqual(sum(copy.amounts[part] for copy in copies), amount)
        for field in ('amount_untaxed', 'amount_tax', 'amount_total'):
            self.assertAlmostEqual(sum(notes.mapped(field)), invoice[field])

    def test_every_note_totals_what_is_given_back_and_the_last_one_leaves_nothing(self):
        for method in ('round_globally', 'round_per_line'):
            self.round_by(method)
            for kind, taxes in self.taxes.items():
                for shape in (
                    [(1, 99.99, 0.0)], [(3, 1666.67, 12.5)], [(1, 80.0, 0.0), (3, 33.33, 0.0), (2, 4999.99, 12.5)],
                ):
                    with self.subTest(method=method, taxes=kind, lines=len(shape), price=shape[0][1]):
                        lines = [(*line, tax) for line, tax in zip(shape, taxes)]
                        invoice = self.posted(lines)
                        # The last note takes the roundings of those before it.
                        self.tax_rounding = 3 * TAX_ROUNDING + 0.005 * len(lines)
                        self.assert_given_back(invoice, self.credit(invoice, 50.0, 6.67))

    def test_a_first_note_is_as_close_to_its_rate_as_a_price_that_includes_the_tax(self):
        self.tax_rounding = TAX_ROUNDING
        excluded, *_same = self.taxes['excluded']
        invoice = self.posted([(1, 100.0, 0.0, excluded)])
        for cents in range(1, 116):
            note = invoice._liwan_reversal(cents / 100, invoice.browse())
            self.assertEqual(note.amount_total, cents / 100)
            self.assert_plain(note)

    def test_a_share_too_small_for_the_quantity_takes_the_smallest_quantity(self):
        self.tax_rounding = TAX_ROUNDING
        invoice = self.posted([(1, 20000.0, 0.0, self.env['account.tax'])])
        note = invoice._liwan_reversal(50.0, invoice.browse())
        self.assertEqual((note.invoice_line_ids.quantity, note.invoice_line_ids.price_unit, note.amount_total), (0.01, 5000.0, 50.0))

    def test_what_staff_credited_of_one_line_is_not_credited_again(self):
        """Their note takes the second line whole: the next notes share the first alone, and together they leave nothing."""
        excluded, *_same = self.taxes['excluded']
        invoice = self.posted([(2, 50.0, 0.0, excluded), (1, 40.0, 0.0, excluded)])
        by_hand = invoice._reverse_moves([invoice._liwan_reversal_values()])
        by_hand.invoice_line_ids.filtered(lambda line: line.name == 'Line 0').unlink()
        by_hand.action_post()
        part = invoice._liwan_reversal(30.0, by_hand)
        self.assertEqual((part.invoice_line_ids.name, part.amount_total), ('Line 0', 30.0))
        rest = invoice._liwan_reversal(85.0, by_hand | part)
        self.assertEqual((rest.invoice_line_ids.name, rest.amount_untaxed, rest.amount_tax), ('Line 0', 100.0 - part.amount_untaxed, 15.0 - part.amount_tax))

    def test_a_line_credited_whole_at_another_price_is_not_credited_again(self):
        """Their note gives the whole amount of the first line back as one of its two units: no amount is left of it."""
        excluded, *_same = self.taxes['excluded']
        invoice = self.posted([(2, 50.0, 0.0, excluded), (1, 40.0, 0.0, excluded)])
        by_hand = invoice._reverse_moves([invoice._liwan_reversal_values()])
        first, second = by_hand.invoice_line_ids.sorted('id')
        first.write({'quantity': 1, 'price_unit': 100.0})
        second.unlink()
        by_hand.action_post()
        self.assertEqual(by_hand.amount_total, 115.0)
        rest = invoice._liwan_reversal(46.0, by_hand)
        self.assertEqual((rest.amount_total, rest.invoice_line_ids.name), (46.0, 'Line 1'))

    def test_parts_of_a_few_cents_keep_the_sign_of_every_line(self):
        self.tax_rounding = 0.02
        included, *_same = self.taxes['included']
        invoice = self.posted([(0.01, 33.33, 12.5, included), (2.75, 0.07, 0.0, included), (3, 0.07, 12.5, included)])
        self.assertEqual(invoice.amount_total, 0.67)
        notes = self.credit(invoice, 0.10, 0.31, 0.01, 0.13, 0.11)
        self.assertEqual((len(notes), round(sum(notes.mapped('amount_total')), 2)), (6, 0.67))
        self.assertAlmostEqual(sum(notes.mapped('amount_tax')), invoice.amount_tax)

    def test_the_last_note_gives_a_line_worth_nothing_back(self):
        excluded, *_same = self.taxes['excluded']
        invoice = self.posted([(1, 100.0, 0.0, excluded), (2, 40.0, 100.0, excluded)])
        part = invoice._liwan_reversal(50.0, invoice.browse())
        self.assertEqual(part.invoice_line_ids.name, 'Line 0')
        rest = invoice._liwan_reversal(65.0, part)
        self.assertEqual((rest.amount_total, rest.invoice_line_ids.sorted('id').mapped('quantity')), (65.0, [0.57, 2.0]))

    def test_a_note_of_staff_with_another_line_still_leaves_exact_totals(self):
        excluded, *_same = self.taxes['excluded']
        invoice = self.posted([(1, 100.0, 0.0, excluded)])
        by_hand = invoice._reverse_moves([invoice._liwan_reversal_values()])
        by_hand.invoice_line_ids.write({'name': 'Goodwill', 'price_unit': 20.0})
        by_hand.action_post()
        self.assertEqual(by_hand.amount_total, 23.0)
        rest = invoice._liwan_reversal(92.0, by_hand)
        self.assertEqual((rest.amount_total, rest.amount_untaxed, rest.amount_tax), (92.0, 80.0, 12.0))
        self.assertEqual((rest.invoice_line_ids.quantity, rest.invoice_line_ids.price_unit), (0.8, 100.0))
