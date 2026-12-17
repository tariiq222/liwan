# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Two registrations of one withholding bill, or two refunds of one open credit, in separate transactions: the second
waits for nothing and settles nothing."""
from contextlib import contextmanager
from uuid import uuid4

from odoo import SUPERUSER_ID, Command, api
from odoo.models import Model
from odoo.service import model as service_model
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.account_tax import WITHHOLDING_SEQUENCE_CODE
from odoo.addons.liwan_finance.models.approval_control import lock
from odoo.addons.liwan_finance.models.fiscal_position import resolve_template_record
from odoo.addons.liwan_finance.models.payment_intent import pin_withholding_outstanding
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused
from odoo.addons.liwan_finance.models.vendor_withholding import (
    check_advance_payment,
    check_register,
)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceWithholdingRaces(TransactionCase):

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.ref('base.main_company').ids})

    @contextmanager
    def committed_bill(self):
        """A posted bill of a non-resident vendor carrying a deducted withholding tax, committed, removed afterwards."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            company = env.company
            tax = resolve_template_record(env, company, 'sa_withholding_tax_5_rental_d')
            if not tax:
                self.skipTest('the main company carries no Saudi chart')
            restore = {'active': tax.active, 'withholding_sequence_id': tax.withholding_sequence_id.id}
            known = env['ir.sequence'].search([('code', '=', WITHHOLDING_SEQUENCE_CODE), ('company_id', '=', company.id)])
            tax.active = True
            env['account.tax']._liwan_provision_withholding_sequences(company)
            created = env['ir.sequence'].search([('code', '=', WITHHOLDING_SEQUENCE_CODE), ('company_id', '=', company.id)]) - known
            partner = env['res.partner'].create({
                'name': f'Race vendor {tag}', 'liwan_party': True, 'liwan_non_resident': True, 'supplier_rank': 1,
            })
            bill = env['account.move'].create({
                'move_type': 'in_invoice', 'partner_id': partner.id, 'invoice_date': '2026-10-05', 'date': '2026-10-05',
                'invoice_line_ids': [Command.create({
                    'name': f'Rent {tag}', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [Command.set(tax.ids)],
                })],
            })
            bill.action_post()
            cursor.commit()
        try:
            yield bill.id
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                bill = env['account.move'].browse(bill.id)
                payments = env['account.payment'].search([('partner_id', '=', partner.id)])
                moves = bill | payments.move_id
                (moves.line_ids.matched_debit_ids | moves.line_ids.matched_credit_ids).unlink()
                Model.unlink(payments)
                Model.unlink(moves.with_context(force_delete=True))
                # The register wizards are transient rows that still name the vendor.
                env['account.payment.register'].search([('partner_id', '=', partner.id)]).unlink()
                env['res.partner'].browse(partner.id).unlink()
                env['account.tax'].browse(tax.id).write(restore)
                env['ir.sequence'].browse(created.ids).unlink()
                cursor.commit()

    def _register(self, env, bill):
        """What ``POST /payments`` does for one bill, in ``env``'s transaction."""
        lock(bill)
        journal = env['account.journal'].search([('company_id', '=', bill.company_id.id), ('type', '=', 'bank')], limit=1)
        wizard = env['account.payment.register'].with_context(active_model='account.move', active_ids=bill.ids).create({
            'journal_id': journal.id, 'payment_date': '2026-10-10', 'amount': bill.amount_residual, 'group_payment': True,
        })
        pin_withholding_outstanding(wizard)
        check_register(wizard, bill)
        return wizard.action_create_payments()

    def test_the_second_registration_is_refused_while_the_first_settles_once(self):
        with self.committed_bill() as bill_id:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first)['account.move'].browse(bill_id)
                loser = self._env(second)['account.move'].browse(bill_id)
                self.assertEqual(loser.amount_residual, 1000)
                self._register(winner.env, winner)
                with self.assertRaises(LiwanAccessRule) as caught:
                    self._register(loser.env, loser)
                self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))
                second.rollback()
                first.commit()
            with self.registry.cursor() as fresh:
                bill = self._env(fresh)['account.move'].browse(bill_id)
                payments = self._env(fresh)['account.payment'].search([('partner_id', '=', bill.partner_id.id)])
                self.assertEqual(bill.amount_residual, 0)
                self.assertEqual(len(payments), 1)
                self.assertEqual(len(payments.withholding_line_ids), 1)
                self.assertTrue(payments.withholding_line_ids.name.startswith('WHT/'))
                self.assertEqual(payments.withholding_line_ids.amount, 50)

    @contextmanager
    def committed_credit(self):
        """A non-resident customer with an open credit note of 500 under ``enforce``, committed, removed afterwards."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            settings = env['liwan.finance.settings']._liwan_current()
            mode = settings.vendor_withholding
            settings.vendor_withholding = 'enforce'
            partner = env['res.partner'].create({'name': f'Race customer {tag}', 'liwan_party': True, 'liwan_non_resident': True})
            credit = env['account.move'].create({
                'move_type': 'out_refund', 'partner_id': partner.id, 'invoice_date': '2026-10-05', 'date': '2026-10-05',
                'invoice_line_ids': [Command.create({
                    'name': f'Returned {tag}', 'quantity': 1, 'price_unit': 500, 'tax_ids': [Command.clear()],
                })],
            })
            credit.action_post()
            cursor.commit()
        try:
            yield partner.id
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                payments = env['account.payment'].search([('partner_id', '=', partner.id)])
                Model.unlink(payments)
                Model.unlink(env['account.move'].browse(credit.id).with_context(force_delete=True))
                env['res.partner'].browse(partner.id).unlink()
                env['liwan.finance.settings'].browse(settings.id).vendor_withholding = mode
                cursor.commit()

    def _refund(self, env, partner_id):
        """What ``POST /payments/standalone`` does for a refund of 300 to the customer, in ``env``'s transaction."""
        journal = env['account.journal'].search([('company_id', '=', env.company.id), ('type', '=', 'bank')], limit=1)
        payment = env['account.payment'].create({
            'payment_type': 'outbound', 'partner_type': 'customer', 'partner_id': partner_id, 'amount': 300,
            'date': '2026-10-10', 'journal_id': journal.id,
        })
        check_advance_payment(payment)
        return payment

    def test_the_second_refund_of_one_open_credit_is_refused_while_the_first_is_checked(self):
        with self.committed_credit() as partner_id:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                self._refund(self._env(first), partner_id)
                with self.assertRaises(LiwanAccessRule) as caught:
                    self._refund(self._env(second), partner_id)
                self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))
                second.rollback()
                first.rollback()

    def test_a_refund_that_read_before_another_committed_is_retried_and_refused(self):
        """The later refund took its snapshot before the first committed: it fails at the fence, runs again on fresh
        data and is refused with what the first left open (500 - 300 < 300)."""
        with self.committed_credit() as partner_id:
            with self.registry.cursor() as late:
                stale = self._env(late)
                self.assertTrue(stale['res.partner'].browse(partner_id).liwan_non_resident)
                with self.registry.cursor() as first:
                    self._refund(self._env(first), partner_id)
                    first.commit()
                with mute_logger('odoo.sql_db'), self.assertRaises(PostingRefused) as caught:
                    service_model.retrying(lambda: self._refund(stale, partner_id), env=stale)
                self.assertEqual(caught.exception.code, 'withholding_bill_first')
                late.rollback()
