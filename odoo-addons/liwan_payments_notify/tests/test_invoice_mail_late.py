# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The hourly run of ``liwan_payments`` mails what could not be mailed at once, and the credit note of each refund."""
import random
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_invoice_mail import PDF, InvoiceMailCase
from odoo.addons.liwan_notify.models.mail_mail import MAX_ENCODED_BYTES
from odoo.addons.liwan_payments.models import order_finish
from odoo.addons.liwan_payments.models.access_service import ORDERS_READ
from odoo.addons.liwan_payments.tests.invoice_mail_common import MailRuns
from odoo.addons.liwan_payments_notify.models.unmailed_notice import (
    KIND,
    TOO_LARGE_KIND,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

MAIL_LOGGER = 'odoo.addons.liwan_payments_notify.models.invoice_mail'


class LateMailCase(MailRuns, InvoiceMailCase):
    """What may hold a document back, each as a block it lasts for."""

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


@tagged('post_install', '-at_install', 'liwan')
class TestLateInvoiceMail(LateMailCase):

    def paid_invoices(self, count):
        return self.env['account.move'].union(*(self.paid_invoice() for _index in range(count)))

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


@tagged('post_install', '-at_install', 'liwan')
class TestCreditNoteMail(LateMailCase):
    """The credit note of a gateway refund reaches the customer once, like an invoice."""

    def cancelled(self, *amounts):
        """A cancelled order whose payments of ``amounts``, a deposit first, were all invoiced; its invoices were never mailed."""
        order = self.online_order(prepayment_percent=amounts[0] / 115.0)
        for amount in amounts:
            self.pay(order, amount)
        self.cancel_by_customer(order)
        return order

    def refund(self, order, amount=115.0):
        """The recorded refund of ``amount`` of ``order`` and its posted credit notes."""
        refund = self.env['payment.transaction'].browse(self.record(order, amount, f'NOTE-{order.id}').ids)
        notes = refund.invoice_ids
        self.assertEqual((set(notes.mapped('move_type')), set(notes.mapped('state'))), ({'out_refund'}, {'posted'}))
        return refund, notes

    def staff_note(self, order):
        """A credit note of the whole invoice of ``order`` that staff posted by hand."""
        note = order.invoice_ids._reverse_moves([order.invoice_ids._liwan_reversal_values()])
        note.action_post()
        return note

    def test_the_credit_note_of_a_refund_is_mailed_once_by_the_run_its_recording_asks_for(self):
        order = self.cancelled(115.0)
        with self.woken_to_finish() as asked:
            refund, note = self.refund(order)
        self.assertEqual(len(asked.records), 1)
        self.assertFalse(self.rendered, 'no PDF is made in the request of staff')
        self.run_jobs()
        mail = self.assert_mailed(note)
        self.assertEqual((mail.subject, mail.attachment_ids.raw), (f'إشعار دائن {note.name} / Credit note {note.name}', self.pdf))
        # The refund is finished again, its record is told again, and both crons run again.
        self.service_api._liwan_finish_refund(refund)
        refund._post_process()
        for state in ('outgoing', 'sent'):
            mail.state = state
            self.run_cron()
            self.run_jobs()
            self.assertEqual(self.assert_mailed(note), mail)
        self.assert_not_mailed(note.reversed_entry_id)

    def test_every_note_of_a_refund_over_two_payments_is_mailed_once(self):
        order = self.cancelled(34.5, 80.5)
        refunds, notes = self.refund(order)
        self.assertEqual((len(refunds), len(notes)), (2, 2))
        self.run_jobs()
        self.run_jobs()
        for note in notes:
            self.assert_mailed(note)

    @mute_logger(MAIL_LOGGER)
    def test_whatever_held_a_credit_note_back_may_end_within_thirty_days_and_mails_it_once(self):
        for holds in (self.no_sender, self.no_address, self.tenant_not_active, self.not_accepted_by_zatca):
            for days, mailed in ((3, True), (29, True), (31, False)):
                with self.subTest(holds=holds.__name__, days=days):
                    with holds():
                        refund, note = self.refund(self.cancelled(115.0))
                        self.run_jobs()
                        self.let_days_pass(refund, days)
                        self.run_jobs()
                        self.assert_not_mailed(note)
                    self.run_jobs()
                    self.run_jobs()
                    if mailed:
                        self.assert_mailed(note)
                    else:
                        self.assert_not_mailed(note)

    def test_a_note_staff_posted_is_mailed_once_it_is_matched_with_the_refund(self):
        order = self.cancelled(115.0)
        note = self.staff_note(order)
        self.run_jobs()
        self.assert_not_mailed(note)
        self.assertEqual(self.refund(order)[1], note)
        self.run_jobs()
        self.run_jobs()
        self.assert_mailed(note)

    def test_a_note_staff_mailed_themselves_is_not_mailed_again_with_the_refund(self):
        order = self.cancelled(115.0)
        note = self.staff_note(order)
        self.assertEqual(note._liwan_mail_to_customer()[note.id].code, 'queued')
        by_staff = self.assert_mailed(note)
        self.assertEqual(self.refund(order)[1], note)
        self.run_jobs()
        self.assertEqual(self.assert_mailed(note), by_staff)

    def test_a_note_whose_mail_was_taken_back_goes_to_the_new_address(self):
        _refund, note = self.refund(self.cancelled(115.0))
        self.run_jobs()
        old = self.assert_mailed(note)
        with self.woken_to_finish() as asked:
            self.customer.email = 'corrected@example.test'
            note._liwan_redirect_customer_mail()  # what Finance does by itself when it is installed
        self.assertEqual(len(asked.records), 1)
        self.run_jobs()
        self.assertEqual((old.state, note.is_move_sent), ('cancel', True))
        self.assertEqual((self.mails(note) - old).mapped('email_to'), ['corrected@example.test'])

    def test_a_note_without_an_address_rings_the_readers_once_and_names_itself(self):
        self.customer.email = False
        _refund, note = self.refund(self.cancelled(115.0))
        self.run_jobs()
        self.run_jobs()
        [title] = self.bell_titles(self.refunder)
        self.assertIn(f'الإشعار الدائن «{note.name}»', title)

    def test_a_note_too_large_to_mail_rings_the_readers_once_and_is_rendered_once(self):
        self.pdf = b'x' * MAX_ENCODED_BYTES
        _refund, note = self.refund(self.cancelled(115.0))
        with self.assertLogs(MAIL_LOGGER, 'WARNING') as logs:
            for _hour in range(3):
                self.run_jobs()
        self.assert_not_mailed(note)
        self.assertEqual(len(self.rendered), 1)
        self.assertEqual([record.getMessage() for record in logs.records], [
            f'payment document {note.id} not mailed: its PDF is over the mail limit',
        ])
        readers = self.env['liwan.access.service']._liwan_users_with_capability(note.company_id, ORDERS_READ)
        bells = self.bells(note, TOO_LARGE_KIND)
        self.assertEqual((len(bells), bells.partner_ids), (len(readers), readers.partner_id))
        [title] = self.bell_titles(self.refunder, kind=TOO_LARGE_KIND)
        self.assertIn(f'الإشعار الدائن «{note.name}» من «{note.company_id.name}»', title)
        self.assertNotIn(self.customer.name, title)
        self.assertFalse(self.bells(note))
        # Another note is not held back, and staff may still send this one.
        self.pdf = PDF
        _refund, other = self.refund(self.cancelled(115.0))
        self.run_jobs()
        self.assert_mailed(other)
        self.assert_not_mailed(note)
        self.assertEqual(note._liwan_mail_to_customer()[note.id].code, 'queued')

    def test_a_tenant_that_invoices_by_hand_mails_its_notes_by_hand(self):
        _refund, note = self.refund(self.cancelled(115.0))
        self.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'False')
        self.run_jobs()
        self.assert_not_mailed(note)


@tagged('post_install', '-at_install', 'liwan')
class TestUnpaidPartNoteMail(LateMailCase):
    """The credit note of what nobody paid of a cancelled order, which no refund is linked to, reaches the customer like the others."""

    def unpaid_note(self, post=True):
        """The credit note of the 85 nobody paid of a cancelled order, made with no money to give back."""
        order, final = self.beside_an_unpaid_invoice(self.pay)
        note = order._liwan_credit_notes(0.0, {final: 85.0})
        self.assertEqual((note.amount_total, note.reversed_entry_id, len(note.transaction_ids)), (85.0, final, 0))
        if post:
            self.service_api._liwan_post_order_documents(order, note)
        return note

    def test_the_note_of_an_unpaid_part_is_mailed_once_it_is_posted_and_never_again(self):
        note = self.unpaid_note(post=False)
        self.run_jobs()
        self.assert_not_mailed(note)
        note.action_post()
        self.run_jobs()
        mail = self.assert_mailed(note)
        self.assertEqual((mail.subject, mail.attachment_ids.raw), (f'إشعار دائن {note.name} / Credit note {note.name}', self.pdf))
        for state in ('outgoing', 'sent'):
            mail.state = state
            self.run_cron()
            self.run_jobs()
            self.assertEqual(self.assert_mailed(note), mail)

    def test_a_note_reset_to_draft_is_mailed_again_only_once_it_is_posted_again(self):
        note = self.unpaid_note()
        self.run_jobs()
        old = self.assert_mailed(note)
        note.button_draft()
        self.run_jobs()
        self.assertEqual((self.mails(note), old.state, note.is_move_sent), (old, 'cancel', False))
        note.action_post()
        self.run_jobs()
        self.run_jobs()
        self.assertEqual(((self.mails(note) - old).mapped('state'), note.is_move_sent), (['outgoing'], True))

    def test_the_notes_of_an_unpaid_part_and_of_the_refund_are_mailed_once_each_in_the_order_they_were_posted(self):
        for batch in (order_finish.MAIL_BATCH, 1):
            with self.subTest(batch=batch):
                order, final = self.beside_an_unpaid_invoice(self.pay)
                refund = self.env['payment.transaction'].browse(self.record(order, 30.0, f'BOTH-{batch}').ids)
                unpaid, given_back = notes = self.credit_notes(order).sorted('id')
                self.assertEqual((unpaid.reversed_entry_id, unpaid.amount_total, len(unpaid.transaction_ids)), (final, 85.0, 0))
                self.assertEqual((given_back.amount_total, given_back.transaction_ids), (30.0, refund))
                with (
                    patch.object(order_finish, 'MAIL_BATCH', batch),
                    patch.object(random, 'sample', lambda population, size: list(population)[::-1][:size]),
                ):
                    self.run_jobs()
                    self.service_api._liwan_finish_refund(refund)
                    self.run_jobs()
                for note in notes:
                    self.assert_mailed(note)
                self.assertEqual(self.mails(notes).sorted('id').mapped('res_id'), notes.ids)

    @mute_logger(MAIL_LOGGER)
    def test_whatever_held_the_note_back_may_end_within_thirty_days_of_its_date_and_mails_it_once(self):
        for holds in (self.no_sender, self.no_address, self.tenant_not_active, self.not_accepted_by_zatca):
            for days, mailed in ((29, True), (31, False)):
                with self.subTest(holds=holds.__name__, days=days):
                    note = self.unpaid_note()
                    with holds():
                        self.run_jobs()
                        self.age_documents(note, days)
                        self.run_jobs()
                        self.assert_not_mailed(note)
                    self.run_jobs()
                    self.run_jobs()
                    if mailed:
                        self.assert_mailed(note)
                    else:
                        self.assert_not_mailed(note)

    @mute_logger(MAIL_LOGGER)
    def test_a_note_that_cannot_be_mailed_rings_the_readers_once(self):
        silent = self.unpaid_note()
        with self.no_address():
            self.run_jobs()
            self.run_jobs()
        # It is mailed now that there is an address, so only the next note meets the limit.
        self.run_jobs()
        self.assert_mailed(silent)
        self.pdf = b'x' * MAX_ENCODED_BYTES
        large = self.unpaid_note()
        self.run_jobs()
        self.run_jobs()
        self.assert_not_mailed(large)
        readers = self.env['liwan.access.service']._liwan_users_with_capability(large.company_id, ORDERS_READ)
        for note, kind in ((silent, KIND), (large, TOO_LARGE_KIND)):
            bells = self.bells(note, kind)
            self.assertEqual((len(bells), bells.partner_ids), (len(readers), readers.partner_id))

    def test_a_note_of_staff_is_not_mailed_by_itself(self):
        """One of an invoice without an order, and one beside the finished refund of an online order that no refund took."""
        plain = self.customer_invoice()
        order, final = self.beside_an_unpaid_invoice(self.pay)
        deposit = order.invoice_ids - final  # before the refund: the credit notes join the documents of the order
        self.record(order, 10.0, 'STAFF-BESIDE')
        by_flow = self.credit_notes(order)
        self.assertEqual((len(deposit), sorted(by_flow.mapped('amount_total'))), (1, [10.0, 85.0]))
        by_staff = self.env['account.move']
        for invoice, amount in ((plain, 115.0), (deposit, 5.0)):
            by_staff |= invoice._liwan_reversal(amount, by_flow.filtered(lambda note, invoice=invoice: note.reversed_entry_id == invoice))
        by_staff.action_post()
        self.run_jobs()
        for note in by_flow:
            self.assert_mailed(note)
        self.assertFalse(by_staff.transaction_ids)
        self.assert_not_mailed(by_staff)
