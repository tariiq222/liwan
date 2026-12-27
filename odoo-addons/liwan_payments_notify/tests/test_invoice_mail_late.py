# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An invoice that could not be mailed when it was paid is mailed by the hourly run of ``liwan_payments`` once it can."""
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_invoice_mail import InvoiceMailCase
from odoo.addons.liwan_payments.tests.invoice_mail_common import MailRuns
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

MAIL_LOGGER = 'odoo.addons.liwan_payments_notify.models.invoice_mail'


@tagged('post_install', '-at_install', 'liwan')
class TestLateInvoiceMail(MailRuns, InvoiceMailCase):

    def paid_invoices(self, count):
        return self.env['account.move'].union(*(self.paid_invoice() for _index in range(count)))

    # --- what holds an invoice back --------------------------------------------------------------------

    @contextmanager
    def no_sender(self):
        with patch.object(type(self.env['liwan.mail.send']), '_liwan_sender', lambda _service: None):
            yield

    @contextmanager
    def no_address(self):
        self.customer.email = False
        yield
        self.customer.email = 'payer@example.test'

    @contextmanager
    def tenant_not_active(self):
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        profile.write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        yield
        profile.write({'status': 'active', 'suspension_reason': False})

    @contextmanager
    def not_accepted_by_zatca(self):
        with patch.object(type(self.env['account.move']), '_is_ready_to_be_sent', lambda _move: False):
            yield

    @mute_logger(MAIL_LOGGER)
    def test_whatever_held_an_invoice_back_may_end_within_thirty_days_and_mails_it_once(self):
        for holds in (self.no_sender, self.no_address, self.tenant_not_active, self.not_accepted_by_zatca):
            for days, mailed in ((3, True), (29, True), (31, False)):
                with self.subTest(holds=holds.__name__, days=days):
                    invoice = self.paid_invoice()
                    with holds():
                        self.run_cron()
                        self.run_jobs()
                        self.let_days_pass(invoice.transaction_ids, days)
                        self.run_jobs()
                        self.assert_not_mailed(invoice)
                    self.run_cron()
                    self.assert_not_mailed(invoice)
                    self.run_jobs()
                    self.run_jobs()
                    if mailed:
                        self.assert_mailed(invoice)
                    else:
                        self.assert_not_mailed(invoice)

    # --- many invoices ---------------------------------------------------------------------------------

    def test_more_invoices_than_one_call_takes_all_leave_at_once(self):
        invoices = self.paid_invoices(25)
        self.let_days_pass(invoices.transaction_ids, 5)
        jobs, offers = self.run_jobs(offers=1)
        self.assertEqual((jobs, offers), (3, 3))
        self.assertEqual(self.run_jobs(), (1, 0))
        for invoice in invoices:
            self.assert_mailed(invoice)
        self.assertEqual(len(self.rendered), 25)

    @mute_logger(MAIL_LOGGER)
    def test_invoices_that_can_never_be_mailed_hold_no_other_back_and_let_the_run_end(self):
        invoices = self.paid_invoices(26)
        self.let_days_pass(invoices.transaction_ids, 5)
        good, silent, pending = invoices[13], invoices[:9], invoices[17:]
        self.unrenderable = invoices - good - silent - pending
        move = type(good)
        address, ready = move._liwan_mail_address, move._is_ready_to_be_sent
        self.patch(move, '_liwan_mail_address', lambda invoice: None if invoice in silent else address(invoice))
        self.patch(move, '_is_ready_to_be_sent', lambda invoice: invoice not in pending and ready(invoice))
        self.assertEqual(self.run_jobs()[0], 1)
        self.assert_mailed(good)
        self.assert_not_mailed(invoices - good)
        # Nothing changes in the next hour: each is offered once, and only those that failed are rendered again.
        self.rendered.clear()
        self.assertEqual(self.run_jobs(), (1, 3))
        self.assertCountEqual([invoice for _report, invoice, _company in self.rendered], self.unrenderable.ids)
        self.assertEqual(len(self.mails(invoices)), 1)

    @mute_logger(MAIL_LOGGER)
    def test_a_run_that_can_mail_nothing_costs_few_queries(self):
        invoices = self.paid_invoices(20)
        self.let_days_pass(invoices.transaction_ids, 5)
        for holds, most in ((self.tenant_not_active, 15), (self.no_sender, 80), (self.not_accepted_by_zatca, 80)):
            with self.subTest(holds=holds.__name__), holds():
                self.env.flush_all()
                self.env.invalidate_all()
                before = self.env.cr.sql_log_count
                self.run_jobs()
                self.assertLessEqual(self.env.cr.sql_log_count - before, most)
        self.assertFalse(self.rendered)

    # --- an old payment --------------------------------------------------------------------------------

    def test_the_late_invoice_of_an_old_payment_is_mailed_and_an_old_invoice_is_not(self):
        fresh, old = invoices = self.paid_invoices(2)
        self.let_days_pass(old.transaction_ids, 90)
        self.age(fresh.transaction_ids, days=90)
        invoices.transaction_ids.liwan_invoice_tried_at = fields.Datetime.now() - timedelta(minutes=5)
        self.run_jobs()
        self.assert_mailed(fresh)
        self.assert_not_mailed(old)
