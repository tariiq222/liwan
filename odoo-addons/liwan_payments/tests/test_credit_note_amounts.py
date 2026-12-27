# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A partial credit note totals exactly what is given back, and the last one of an invoice what is left of each of its lines."""
from collections import defaultdict
from random import Random

from odoo import Command
from odoo.tests import tagged

from .common import LiwanPayerCase
from .test_vat_registered import SAUDI_VAT

# How far stock's own rounding takes a tax of 15% from its base times 15%, when the tax is rounded from the total.
TAX_ROUNDING = 0.00576
# Prices in steps of 0.20 make a tax of 15% in whole cents: stock then has no rounding to put on one line or another.
EXACT_STEP = 0.2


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

    def test_no_price_that_includes_a_tax_makes_a_discount_that_was_not_given(self):
        """Stock's electronic document states what its engine gets from the price beyond the fixed amount without taxes as a discount or a
        charge of the line: nothing, but the discount of the line itself."""
        included, *_same = self.taxes['included']
        excluded, *_same = self.taxes['excluded']
        fixed = included.copy({'name': 'Fixed, included', 'amount_type': 'fixed', 'amount': 5.0})
        random = Random(20261228)
        kinds = (included, included | excluded, fixed, fixed | included)
        for case in range(12):
            lines = [
                (random.randint(1, 3), random.randint(1000, 40000) / 100, random.choice((0.0, 12.5)), kinds[case % len(kinds)])
                for _line in range(random.randint(1, 3))
            ]
            invoice = self.posted(lines)
            part = invoice.currency_id.round(invoice.amount_total * random.uniform(0.1, 0.9))
            notes = invoice.browse()
            for amount in (part, invoice.currency_id.round(invoice.amount_total - part)):
                note = invoice._liwan_reversal(amount, notes)
                notes |= note
                self.assertAlmostEqual(note.amount_total, amount)
                for booked in note._liwan_booked_lines():
                    line, details = booked.base_line['record'], booked.base_line['tax_details']
                    with self.subTest(case=case, amount=amount, line=(line.quantity, line.price_unit, line.discount, line.tax_ids.mapped('name'))):
                        self.assertEqual(invoice.currency_id.compare_amounts(details['raw_total_excluded_currency'], details['total_excluded_currency']), 0)

    def test_a_price_that_includes_the_tax_stays_where_it_makes_the_amount(self):
        included, *_same = self.taxes['included']
        invoice = self.posted([(1, 100.0, 0.0, included)])
        for amount, quantity, price in ((40.0, 0.4, 100.0), (90.0, 0.9, 100.0), (35.0, 0.35, 100.02)):
            line = invoice._liwan_reversal(amount, invoice.browse()).invoice_line_ids
            self.assertEqual((line.price_total, line.quantity, line.price_unit), (amount, quantity, price))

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

    def staff_note(self, invoice, lines):
        """The draft credit note of ``invoice`` with ``lines`` of staff instead of its own: ``(text, quantity, price, taxes)`` each."""
        note = invoice._reverse_moves([invoice._liwan_reversal_values()])
        note.invoice_line_ids = [Command.clear(), *(
            Command.create({'name': name, 'quantity': quantity, 'price_unit': price, 'tax_ids': [Command.set(taxes.ids)]})
            for name, quantity, price, taxes in lines
        )]
        return note

    def by_tax(self, booked_lines):
        """The sum of ``booked_lines`` by their taxes and part, without the empty ones."""
        totals = defaultdict(float)
        for booked in booked_lines:
            for part, amount in booked.amounts.items():
                totals[booked.base_line['record'].tax_ids, part] += amount
        return {key: round(amount, 2) for key, amount in totals.items() if round(amount, 2)}

    def assert_left(self, invoice, notes):
        """What is left of each line lies between nothing and the line, and all of it is the invoice less ``notes`` at each tax."""
        left = invoice._liwan_left_to_credit(notes)
        for booked, line in zip(left, invoice._liwan_booked_lines(), strict=True):
            for part, amount in line.amounts.items():
                self.assertTrue(min(amount, 0.0) <= booked.amounts[part] <= round(max(amount, 0.0), 2), (booked.amounts, line.amounts))
        expected = defaultdict(float, self.by_tax(invoice._liwan_booked_lines()))
        for key, amount in self.by_tax(booked for note in notes for booked in note._liwan_booked_lines()).items():
            expected[key] -= amount
        self.assertEqual(self.by_tax(left), {key: round(amount, 2) for key, amount in expected.items() if round(amount, 2)})
        return left

    def mixed_sign_case(self, random, step):
        """An invoice of one to three lines at 15% and 0%, and the lines of a staff note with some negative ones, in random order,
        that gives back a part of it: no more than it holds at either tax."""
        def price(highest):
            return round(random.randint(1, int(highest / step)) * step, 2)

        excluded, zero, _same = self.taxes['two rates']
        while True:
            lines = [(random.randint(1, 3), price(100), 0.0, random.choice((excluded, zero))) for _line in range(random.randint(1, 3))]
            staff = [(random.choice((f'Line {number}', 'By hand')), random.randint(1, 3), price(100), taxes) for number, (*_line, taxes) in enumerate(lines)]
            staff += [
                (random.choice((name, 'Fee')), random.randint(1, 2), -price(40), taxes)
                for name, _quantity, _price, taxes in random.choices(staff, k=random.randint(1, 3))
            ]
            held = {taxes: sum(line[0] * line[1] for line in lines if line[3] == taxes) for taxes in (excluded, zero)}
            given = {taxes: sum(line[1] * line[2] for line in staff if line[3] == taxes) for taxes in (excluded, zero)}
            if all(0 <= round(given[taxes], 2) <= round(held[taxes], 2) for taxes in held) and 1 < sum(given.values()) < sum(held.values()) - 1:
                random.shuffle(staff)
                return self.posted(lines), staff

    def test_a_negative_line_of_staff_leaves_its_vat_to_the_next_note(self):
        """100 at 15% and 50 without VAT: their note gives 100 less 40 at 15% back, so 40 at 15% and the 50 are left."""
        excluded, zero, _same = self.taxes['two rates']
        invoice = self.posted([(1, 100.0, 0.0, excluded), (1, 50.0, 0.0, zero)])
        by_hand = self.staff_note(invoice, [('Line 0', 1, 100.0, excluded), ('Cancellation fee', 1, -40.0, excluded)])
        by_hand.action_post()
        self.assertEqual((by_hand.amount_total, by_hand.amount_tax), (69.0, 9.0))
        self.assert_left(invoice, by_hand)
        rest = invoice._liwan_reversal(96.0, by_hand)
        self.assertEqual((rest.amount_total, rest.amount_tax, rest.amount_tax + by_hand.amount_tax), (96.0, 6.0, invoice.amount_tax))
        self.assertEqual([(line.quantity, line.price_unit) for line in rest.invoice_line_ids.sorted('id')], [(0.4, 100.0), (1.0, 50.0)])

    def test_what_a_negative_line_puts_back_on_a_line_makes_its_price(self):
        excluded, *_same = self.taxes['excluded']
        invoice = self.posted([(3, 100.0, 0.0, excluded), (1, 50.0, 0.0, excluded)])
        for case, lines, left in (
            ('its own line', [('Line 0', 3, 100.0), ('Line 1', 1, 50.0), ('Line 1', 2, -10.0)], [(0.4, 20.0)]),
            ('then the next line', [('By hand', 1, 350.0), ('Line 1', 1, -80.0)], [(0.3, 30.0), (1.0, 50.0)]),
            ('what is over the invoice first', [('Line 0', 1, 400.0), ('Fee', 1, -60.0)], [(0.1, 10.0)]),
        ):
            for ordered in (lines, lines[::-1]):
                with self.subTest(case=case, first=ordered[0]):
                    note = self.staff_note(invoice, [(*line, excluded) for line in ordered])
                    self.assertEqual([(booked.quantity, booked.amounts[None]) for booked in self.assert_left(invoice, note) if booked.total], left)

    def test_a_negative_line_waits_for_a_later_note_that_credits_its_tax(self):
        """Their first note gives the 50 without VAT back less 20 at 15%, of which nothing is credited yet: 120 at 15% are left."""
        excluded, zero, _same = self.taxes['two rates']
        invoice = self.posted([(1, 100.0, 0.0, excluded), (1, 50.0, 0.0, zero)])
        first = self.staff_note(invoice, [('Line 1', 1, 50.0, zero), ('Fee', 1, -20.0, excluded)])
        second = self.staff_note(invoice, [('Line 0', 0.3, 100.0, excluded)])
        left = self.assert_left(invoice, first | second)
        self.assertEqual([(booked.quantity, booked.amounts[None]) for booked in left], [(0.9, 90.0), (0.0, 0.0)])

    def test_mixed_sign_notes_of_staff_leave_what_is_left_of_the_invoice(self):
        random = Random(20261227)
        self.tax_rounding = 0.05
        for case in range(30):
            invoice, lines = self.mixed_sign_case(random, 0.01)
            with self.subTest(case=case, invoice=invoice.invoice_line_ids.mapped('price_subtotal'), note=[line[:3] for line in lines]):
                notes = self.staff_note(invoice, lines)
                notes.action_post()
                self.assert_left(invoice, notes)
                rest = invoice.currency_id.round(invoice.amount_total - notes.amount_total)
                for amount in (invoice.currency_id.round(rest / 3), rest - invoice.currency_id.round(rest / 3)):
                    note = invoice._liwan_reversal(amount, notes)
                    self.assertAlmostEqual(note.amount_total, amount)
                    self.assert_plain(note)
                    note.action_post()
                    notes |= note
                    left = self.assert_left(invoice, notes)
                self.assertEqual(self.by_tax(left), {})
                self.assertAlmostEqual(sum(notes.mapped('amount_tax')), invoice.amount_tax)

    def test_the_order_of_the_lines_of_a_staff_note_changes_nothing(self):
        random = Random(20261228)
        for case in range(10):
            invoice, lines = self.mixed_sign_case(random, EXACT_STEP)
            with self.subTest(case=case, note=[line[:3] for line in lines]):
                left = [
                    [(booked.quantity, booked.amounts) for booked in invoice._liwan_left_to_credit(self.staff_note(invoice, ordered))]
                    for ordered in (lines, lines[::-1], random.sample(lines, len(lines)))
                ]
                self.assertEqual(left[1:], left[:1] * 2)
