# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""CL1 at delivery (D-I4-4): block mode holds the delivery of an order whose customer is already above the limit without it."""
from datetime import timedelta

from odoo import Command
from odoo.tests import tagged

from .common import SalesFinanceCase
from .test_credit_limit import _set_company_credit_mode
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.credit_limit import credit_verdict


class DeliveryHoldCase(SalesFinanceCase):

    def confirmed(self, partner, price, **values):
        """A confirmed staff order of ``partner`` for ``price`` (credit mode off while confirming, as a delivery follows it)."""
        _set_company_credit_mode(self.env, self.fin, 'off')
        order = self.make_order(None, self.fin, lines=[self.line(self.free_item, 1.0, price=price)], partner_id=partner.id, **values)
        order.action_confirm()
        self.assertEqual(order.state, 'sale')
        self.assertGreater(order.amount_to_invoice, 0)
        return order

    def customer_at(self, limit, name='Hold customer'):
        partner = self.party(name)
        partner.with_company(self.fin).write({'credit_limit': limit})
        return partner

    def assertHeld(self, order, user=None):
        with self.assertRaises(LiwanAccessRule) as caught:
            (order.with_user(user) if user else order)._liwan_delivery_hold()
        error = caught.exception
        self.assertEqual((error.code, error.status), ('credit_limit_hold', 422))
        for secret in ('50', '100', '20', order.partner_id.name):
            self.assertNotIn(secret, str(error.message))


@tagged('post_install', '-at_install', 'liwan')
class TestDeliveryHold(DeliveryHoldCase):

    def test_block_mode_holds_the_delivery_when_the_others_already_pass_the_limit(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertHeld(mine)
        self.assertEqual(credit_verdict(mine, operation='deliver'), 'block')

    def test_the_order_itself_is_left_out_of_its_own_exposure(self):
        partner = self.customer_at(50.0)
        alone = self.confirmed(partner, 100.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertIsNone(alone._liwan_delivery_hold())
        self.assertEqual(credit_verdict(alone, operation='deliver'), 'allow')

    def test_equality_after_leaving_the_order_out_is_allowed(self):
        partner = self.customer_at(100.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 500.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertIsNone(mine._liwan_delivery_hold())

    def test_under_the_limit_the_delivery_passes(self):
        partner = self.customer_at(1000.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertIsNone(mine._liwan_delivery_hold())

    def test_warn_and_off_modes_never_hold_a_delivery(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        for mode in ('warn', 'off'):
            with self.subTest(mode=mode):
                _set_company_credit_mode(self.env, self.fin, mode, default_limit=0.0)
                self.assertIsNone(mine._liwan_delivery_hold())
                self.assertEqual(credit_verdict(mine, operation='deliver'), 'allow')

    def test_a_customer_without_a_ceiling_is_never_held(self):
        partner = self.customer_at(0.0)
        self.confirmed(partner, 100000.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertIsNone(mine._liwan_delivery_hold())

    def test_a_draft_order_is_not_judged_here(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        draft = self.make_order(None, self.fin, lines=[self.line(self.free_item, 1.0, price=20.0)], partner_id=partner.id)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertEqual(credit_verdict(draft, operation='deliver'), 'allow')
        self.assertIsNone(draft._liwan_delivery_hold())

    def test_without_the_finance_feature_nothing_holds(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        set_probe_feature(self, 'finance.enabled', False)
        try:
            self.assertIsNone(mine._liwan_delivery_hold())
        finally:
            set_probe_feature(self, 'finance.enabled', True)

    def test_a_keeper_without_sales_or_finance_rights_is_held_with_the_same_refusal(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        keeper = self.custom_user('delivery_keeper', [], company=self.fin)
        self.assertHeld(mine, keeper)

    def test_a_cancelled_exposure_no_longer_holds(self):
        partner = self.customer_at(50.0)
        other = self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertHeld(mine)
        other._action_cancel()
        self.assertIsNone(mine._liwan_delivery_hold())


@tagged('post_install', '-at_install', 'liwan')
class TestDeliveryHoldOwnInvoices(DeliveryHoldCase):
    """What the order's own posted invoices still owe is no exposure of the others; each case also shows the others still count."""

    def invoiced(self, orders, **values):
        """The posted invoice of ``orders``, made by stock from their lines."""
        invoice = orders._create_invoices()
        self.assertEqual(len(invoice), 1)
        invoice.write({'invoice_date': self.today(), **values})
        invoice.action_post()
        self.env.invalidate_all()
        return invoice

    def credit_note(self, invoice, amount, linked=True):
        """A posted credit note of ``amount`` on the one-line ``invoice``, left open beside it."""
        note = invoice._reverse_moves([{'invoice_date': self.today()}])
        note.invoice_line_ids.write({'price_unit': amount, **({} if linked else {'sale_line_ids': [Command.clear()]})})
        note.action_post()
        self.receivable(note).remove_move_reconcile()
        self.env.invalidate_all()
        return note

    @staticmethod
    def receivable(move):
        return move.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')

    def block(self):
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)

    def assertOnlyOthersHold(self, partner, order):
        """``order`` leaves while only its own debt stands, and is held once the others alone pass the limit of 50."""
        self.block()
        self.assertIsNone(order._liwan_delivery_hold())
        self.confirmed(partner, 60.0)
        self.block()
        self.assertHeld(order)

    def test_the_unpaid_final_invoice_of_a_backorder_is_left_out(self):
        partner = self.customer_at(50.0)
        mine = self.confirmed(partner, 100.0)
        self.invoiced(mine)
        self.assertEqual(partner.with_company(self.fin).credit, 100.0)
        self.assertOnlyOthersHold(partner, mine)

    def test_the_unpaid_down_payment_is_left_out(self):
        partner = self.customer_at(50.0)
        mine = self.confirmed(partner, 400.0)
        wizard = self.env['sale.advance.payment.inv'].with_context(active_model='sale.order', active_ids=mine.ids).create({
            'advance_payment_method': 'fixed', 'fixed_amount': 100.0,
        })
        wizard.create_invoices()
        mine.invoice_ids.invoice_date = self.today()
        mine.invoice_ids.action_post()
        self.assertEqual(partner.with_company(self.fin).credit, 100.0)
        self.assertOnlyOthersHold(partner, mine)

    def test_a_partly_paid_invoice_leaves_out_only_what_it_still_owes(self):
        partner = self.customer_at(50.0)
        mine = self.confirmed(partner, 200.0)
        self.pay_invoice(self.invoiced(mine).id, 80.0)
        self.assertEqual(partner.with_company(self.fin).credit, 120.0)
        self.assertOnlyOthersHold(partner, mine)

    def test_an_open_credit_note_of_the_order_frees_nothing_for_the_others(self):
        for linked in (True, False):
            with self.subTest(linked=linked):
                partner = self.customer_at(50.0, f'Credit note customer {linked}')
                mine = self.confirmed(partner, 100.0)
                self.credit_note(self.invoiced(mine), 30.0, linked=linked)
                self.assertEqual(partner.with_company(self.fin).credit, 70.0)
                self.assertOnlyOthersHold(partner, mine)

    def test_a_foreign_invoice_is_left_out_at_its_booked_amount_after_the_rate_moved(self):
        partner = self.customer_at(50.0)
        eur = self.env.ref('base.EUR')
        eur.active = True
        self.env['res.currency.rate'].search([('currency_id', '=', eur.id)]).unlink()
        day = self.today() - timedelta(days=5)
        Rate = self.env['res.currency.rate'].with_company(self.fin)
        Rate.create({'name': day, 'currency_id': eur.id, 'company_id': self.fin.id, 'inverse_company_rate': 4.0})
        pricelist = self.env['product.pricelist'].create({'name': 'EUR', 'currency_id': eur.id, 'company_id': self.fin.id})
        mine = self.confirmed(partner, 100.0, pricelist_id=pricelist.id)
        self.invoiced(mine, invoice_date=day)
        self.assertAlmostEqual(partner.with_company(self.fin).credit, 400.0)
        Rate.create({'name': self.today(), 'currency_id': eur.id, 'company_id': self.fin.id, 'inverse_company_rate': 5.0})
        self.assertOnlyOthersHold(partner, mine)

    def test_an_invoice_of_two_orders_is_shared_by_their_lines(self):
        partner = self.customer_at(50.0)
        small = self.confirmed(partner, 20.0)
        large = self.confirmed(partner, 100.0)
        self.invoiced(small | large)
        self.block()
        self.assertIsNone(large._liwan_delivery_hold(), 'the other order owes 20')
        self.assertHeld(small)

    def test_the_invoice_of_a_sibling_branch_is_left_out_as_it_is_counted(self):
        partner = self.customer_at(50.0)
        mine = self.confirmed(partner, 100.0)
        line = mine.order_line
        invoice = self.env['account.move'].with_company(self.fin_branch).create({
            'move_type': 'out_invoice', 'partner_id': partner.id, 'invoice_date': self.today(), 'company_id': self.fin_branch.id,
            'invoice_line_ids': [Command.create({
                'name': 'Branch billing', 'quantity': 1, 'price_unit': 100.0, 'tax_ids': [Command.clear()],
                'sale_line_ids': [Command.link(line.id)],
            })],
        })
        invoice.action_post()
        self.env.invalidate_all()
        self.assertEqual(partner.with_company(self.fin).credit, 100.0)
        self.assertOnlyOthersHold(partner, mine)

    def test_an_order_billed_to_another_customer_takes_nothing_from_this_one(self):
        partner = self.customer_at(50.0)
        payer = self.party('Paying customer')
        unbilled = self.confirmed(partner, 100.0, partner_invoice_id=payer.id)
        billed = self.confirmed(partner, 100.0, partner_invoice_id=payer.id)
        self.invoiced(billed)
        self.assertEqual(partner.with_company(self.fin).credit, 0.0)
        for order in (unbilled, billed):
            self.block()
            self.assertIsNone(order._liwan_delivery_hold())
        self.confirmed(partner, 60.0)
        self.block()
        for order in (unbilled, billed):
            self.assertHeld(order)

    def test_float_noise_does_not_turn_equality_into_a_hold(self):
        partner = self.customer_at(250.35)
        self.confirmed(partner, 250.35)
        mine = self.confirmed(partner, 20.0)
        self.assertGreater(250.35 + 20.0 - 20.0, 250.35, 'the figures of this test carry float noise')
        self.block()
        self.assertIsNone(mine._liwan_delivery_hold())
        partner.with_company(self.fin).credit_limit = 250.34
        self.env.invalidate_all()
        self.assertHeld(mine)

    def test_an_allowed_delivery_touches_the_credit_fence_once_and_a_held_one_does_not(self):
        partner = self.customer_at(50.0)
        mine = self.confirmed(partner, 100.0)
        self.block()
        row = self.env['liwan.finance.settings']._liwan_ensure(self.fin)
        before = row.approval_fence, row.revision
        mine._liwan_delivery_hold()
        self.assertEqual((row.approval_fence, row.revision), (before[0] + 1, before[1]))
        self.confirmed(partner, 60.0)
        self.block()
        self.assertHeld(mine)
        self.assertEqual(row.approval_fence, before[0] + 1)
