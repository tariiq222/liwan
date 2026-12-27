# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shared entry that mails a customer document: every outcome, how a mail stands, a resend and a redirect."""
from datetime import timedelta
from unittest.mock import patch

from psycopg2.errors import SerializationFailure

from odoo import fields
from odoo.tests import new_test_user, tagged

from .test_invoice_mail import PDF, InvoiceMailCase
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_mail import (
    MAX_ATTEMPTS,
    MAX_ENCODED_BYTES,
    MINUTE_CEILING_PARAM,
)
from odoo.addons.liwan_notify.tests.common import make_demo
from odoo.addons.liwan_payments.models.account_move import MailOutcome
from odoo.addons.liwan_payments_notify.models import invoice_mail
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

QUEUED = MailOutcome('queued')
HELD = {'state': 'exception', 'failure_type': 'unknown', 'failure_reason': 'mail_paused'}
FAILED = {'state': 'exception', 'failure_type': 'mail_email_invalid', 'failure_reason': 'refused'}


@tagged('post_install', '-at_install', 'liwan')
class TestMailToCustomer(InvoiceMailCase):

    def outcome(self, move, **options):
        """The outcome of one call for ``move`` alone."""
        outcomes = move._liwan_mail_to_customer(**options)
        self.assertEqual(list(outcomes), move.ids)
        return outcomes[move.id]

    def assert_refused(self, move, code, reason=None, **options):
        """``move`` is answered ``code`` and nothing of it is queued or marked."""
        before = self.mails(move), move.is_move_sent
        self.assertEqual(self.outcome(move, **options), (code, reason))
        self.assertEqual((self.mails(move), move.is_move_sent), before)

    def delivery(self, move):
        return move._liwan_mail_delivery()[move.id]

    # --- the outcomes ----------------------------------------------------------------------------------

    def test_an_invoice_is_mailed_once_and_again_only_when_asked(self):
        self.assertEqual(self.outcome(self.invoice), QUEUED)
        first = self.assert_mailed(self.invoice)
        self.assert_refused(self.invoice, 'already_sent')
        self.assert_refused(self.invoice, 'waiting', resend=True)
        first.state = 'sent'
        self.assertEqual(self.outcome(self.invoice, resend=True), QUEUED)
        second = self.mails(self.invoice) - first
        self.assertEqual((len(second), second.state, self.invoice.is_move_sent), (1, 'outgoing', True))
        self.assert_refused(self.invoice, 'waiting', resend=True)

    def test_resend_mails_a_document_that_was_never_sent(self):
        self.assertEqual(self.outcome(self.invoice, resend=True), QUEUED)
        self.assert_mailed(self.invoice)

    def test_a_credit_note_is_mailed_with_its_own_wording(self):
        note = self.customer_invoice(move_type='out_refund')
        self.assertEqual(self.outcome(note), QUEUED)
        mail = self.assert_mailed(note)
        self.assertEqual((mail.subject, mail.attachment_ids.raw), (f'إشعار دائن {note.name} / Credit note {note.name}', PDF))
        body = str(mail.body_html)
        for words in ('إشعارك الدائن رقم', 'تاريخ الإشعار', 'Your credit note', 'Credit note date'):
            self.assertIn(words, body)
        for words in ('فاتورتك', 'تاريخ الفاتورة', 'Your invoice', 'Invoice date'):
            self.assertNotIn(words, body)
        self.outcome(self.invoice)
        body = str(self.mails(self.invoice).body_html)
        self.assertIn('فاتورتك رقم', body)
        self.assertNotIn('الدائن', body)

    def test_a_large_credit_note_is_refused_and_a_large_invoice_goes_as_its_link(self):
        self.pdf = PDF + b'x' * MAX_ENCODED_BYTES
        note = self.customer_invoice(move_type='out_refund')
        outcomes = (note | self.invoice)._liwan_mail_to_customer()
        self.assertEqual(outcomes, {note.id: ('too_large', None), self.invoice.id: QUEUED})
        self.assert_not_mailed(note)
        self.assertIn(f'/pay/invoice/{self.invoice.id}', str(self.assert_mailed(self.invoice).body_html))
        self.assertIs(self.delivery(self.invoice)['with_document'], False)

    def test_only_a_posted_customer_document_is_ready(self):
        draft = self.customer_invoice(post=False)
        bill = self.customer_invoice(move_type='in_invoice')
        for move in (draft, bill):
            for resend in (False, True):
                self.assert_refused(move, 'not_ready', resend=resend)
        self.assertFalse(self.rendered)

    def test_a_document_whose_electronic_document_waits_is_not_ready(self):
        with patch.object(type(self.invoice), '_is_ready_to_be_sent', lambda _move: False):
            self.assert_refused(self.invoice, 'not_ready')
        zatca = self.env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
        if zatca:  # the bridge alone has no ZATCA at all
            document = self.env['account.edi.document'].create({
                'move_id': self.invoice.id, 'edi_format_id': zatca.id, 'state': 'to_send',
            })
            self.assert_refused(self.invoice, 'not_ready')
            document.state = 'sent'
            if 'liwan_zatca_environment' in document._fields:  # Finance knows the environments
                document.liwan_zatca_environment = 'preprod'
                self.assertEqual(self.invoice.company_id.l10n_sa_api_mode, 'sandbox')
                for resend in (False, True):
                    self.assert_refused(self.invoice, 'not_ready', resend=resend)
                document.liwan_zatca_environment = 'sandbox'
        self.assertEqual(self.outcome(self.invoice), QUEUED)

    def test_a_customer_without_an_address_is_told_to_the_caller_only(self):
        self.customer.email = False
        self.assert_refused(self.invoice, 'no_address')
        self.assertFalse(self.bells(self.invoice))
        self.assertFalse(self.rendered)

    def test_the_reasons_nothing_can_be_mailed(self):
        def refusal(code):
            def refuse(*_args, **_kwargs):
                message = 'refused'
                raise LiwanMailRefused(message, code)
            return refuse
        send = type(self.env['liwan.mail.send'])
        for method in ('_liwan_sender', '_liwan_send'):  # known before anything is rendered, or only when the mail is queued
            for reason in ('mail_domain_unverified', 'mail_paused'):
                with self.subTest(method=method, reason=reason), patch.object(send, method, refusal(reason)):
                    self.assert_refused(self.invoice, 'unavailable', reason)
        for method, nothing in (('_liwan_sender', None), ('_liwan_send', self.env['mail.mail'])):
            with self.subTest(method=method), patch.object(send, method, lambda *_args, _nothing=nothing, **_kwargs: _nothing):
                self.assert_refused(self.invoice, 'unavailable', 'no_sender')

    def test_a_suspended_tenant_and_a_demo_are_not_active(self):
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        profile.write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        self.assert_refused(self.invoice, 'unavailable', 'tenant_inactive')
        profile.write({'status': 'active', 'suspension_reason': False})
        make_demo(self.env)
        self.assert_refused(self.invoice, 'unavailable', 'tenant_inactive')
        self.assertFalse(self.rendered)

    def test_a_document_another_transaction_holds_or_just_changed_is_busy(self):
        def changed(*_args, **_kwargs):
            raise SerializationFailure
        for lock in (lambda moves, **_: moves.browse(), changed):
            with patch.object(type(self.invoice), 'try_lock_for_update', lock):
                self.assert_refused(self.invoice, 'busy')
        self.assertFalse(self.rendered)

    def test_a_document_that_cannot_be_rendered_failed(self):
        self.unrenderable = self.invoice
        self.assert_refused(self.invoice, 'failed')

    def test_every_document_of_one_call_has_its_own_outcome(self):
        sent, draft, *others = (self.customer_invoice(post=index != 1) for index in range(5))
        sent.is_move_sent = True
        moves = self.env['account.move'].union(sent, draft, *others)
        with patch.object(invoice_mail, 'MAX_INVOICES_PER_RUN', 2):
            outcomes = moves._liwan_mail_to_customer()
        self.assertEqual((outcomes[sent.id].code, outcomes[draft.id].code), ('already_sent', 'not_ready'))
        self.assertCountEqual([outcomes[move.id].code for move in others], ['queued', 'queued', 'busy'])
        self.assertEqual(moves.browse()._liwan_mail_to_customer(), {})

    def test_a_person_who_may_invoice_mails_and_reads_with_their_own_rights(self):
        clerk = new_test_user(self.env, 'mail_clerk', groups='account.group_account_invoice')
        self.assertFalse(self.env['mail.mail'].with_user(clerk).has_access('read'))
        invoice = self.invoice.with_user(clerk)
        self.assertEqual(self.outcome(invoice), QUEUED)
        self.assertEqual((self.delivery(invoice)['status'], self.delivery(invoice)['to']), ('waiting', 'payer@example.test'))
        self.assertEqual(self.assert_mailed(self.invoice).author_id, clerk.partner_id)

    # --- the time of one run ---------------------------------------------------------------------------

    def test_a_run_stops_rendering_in_time_and_the_next_one_takes_the_rest(self):
        invoices = self.env['account.move'].union(*(self.paid_invoice() for _index in range(5)))
        # Every PDF takes 25 seconds: the fourth would start after the minute.
        with patch.object(invoice_mail, 'monotonic', lambda: 25 * len(self.rendered)):
            for mailed, wakes in ((3, True), (5, False)):
                with self.woken() as woken:
                    self.run_cron()
                self.assertEqual((len(self.mails(invoices)), len(self.rendered), bool(woken.records)), (mailed, mailed, wakes))
        for invoice in invoices:
            self.assert_mailed(invoice)

    # --- how a mail stands -----------------------------------------------------------------------------

    def test_the_delivery_follows_the_mail(self):
        nothing = {'at': None, 'to': None, 'with_document': None}
        self.assertEqual(self.delivery(self.invoice), {'status': 'not_sent', **nothing})
        self.outcome(self.invoice)
        mail = self.assert_mailed(self.invoice)
        known = {'at': mail.scheduled_date, 'to': 'payer@example.test', 'with_document': True}
        self.assertEqual(self.delivery(self.invoice), {'status': 'waiting', **known})
        transient = {**HELD, 'failure_type': 'mail_smtp', 'failure_reason': 'relay down'}
        for values in (HELD, transient):
            mail.write(values)
            self.assertEqual(self.delivery(self.invoice), {'status': 'waiting', **known, 'at': None})
        for values in ({'liwan_attempts': MAX_ATTEMPTS}, FAILED):
            mail.write(values)
            self.assertEqual(self.delivery(self.invoice), {'status': 'failed', **known})
        mail.state = 'sent'
        self.assertEqual(self.delivery(self.invoice), {'status': 'sent', **known})
        # A resend that was cancelled leaves the mail that went before it.
        self.outcome(self.invoice, resend=True)
        self.assertEqual(self.delivery(self.invoice)['status'], 'waiting')
        (self.mails(self.invoice) - mail).state = 'cancel'
        self.assertEqual(self.delivery(self.invoice), {'status': 'sent', **known})
        # Its rows are past the retention.
        self.mails(self.invoice).unlink()
        self.assertEqual(self.delivery(self.invoice), {'status': 'sent', **nothing})

    def test_a_mail_a_ceiling_deferred_waits_until_its_planned_time(self):
        self.env['ir.config_parameter'].set_param(MINUTE_CEILING_PARAM, '1')
        self.outcome(self.invoice)
        later = self.customer_invoice()
        self.outcome(later)
        delivery = self.delivery(later)
        self.assertEqual(delivery['status'], 'waiting')
        self.assertGreater(delivery['at'], self.delivery(self.invoice)['at'])

    def test_a_mail_that_failed_for_good_is_sent_again_only_by_a_resend(self):
        invoice = self.paid_invoice()
        self.run_cron()
        failed = self.assert_mailed(invoice)
        failed.write(FAILED)
        self.run_cron()
        self.assert_refused(invoice, 'already_sent')
        self.assertEqual(self.assert_mailed(invoice), failed)
        self.assertEqual(self.outcome(invoice, resend=True), QUEUED)
        self.assertEqual((self.mails(invoice) - failed).state, 'outgoing')
        self.assertEqual((failed.state, invoice.is_move_sent), ('exception', True))

    # --- a document addressed to another partner ---------------------------------------------------------

    def readdress(self, move):
        """Give ``move`` another partner, as Finance does for a contact that left its customer, and return that partner."""
        former = self.env['res.partner'].create({'name': 'Booked customer', 'email': 'booked@example.test'})
        move.with_context(skip_readonly_check=True, skip_invoice_sync=True).partner_id = former
        move._liwan_redirect_customer_mail()
        return former

    def test_a_mail_that_waits_goes_to_the_new_address_instead(self):
        tomorrow = fields.Datetime.now() + timedelta(days=1)
        for waiting in ({'scheduled_date': tomorrow}, HELD):
            with self.subTest(waiting=waiting):
                invoice = self.paid_invoice()
                self.run_cron()
                held = self.assert_mailed(invoice)
                held.write(waiting)
                with self.woken() as woken:
                    self.readdress(invoice)
                self.assertTrue(woken.records)
                self.assertEqual((held.state, invoice.is_move_sent), ('cancel', False))
                self.assertEqual(self.delivery(invoice)['status'], 'not_sent')
                self.run_cron()
                self.run_cron()
                self.assertTrue(invoice.is_move_sent)
                self.assertEqual((self.mails(invoice) - held).mapped('email_to'), ['booked@example.test'])

    def test_a_mail_that_left_or_failed_or_keeps_its_address_is_left_alone(self):
        for state in ({'state': 'sent'}, FAILED):
            with self.subTest(state=state):
                invoice = self.customer_invoice()
                self.outcome(invoice)
                mail = self.assert_mailed(invoice)
                mail.write(state)
                self.readdress(invoice)
                self.assertEqual((self.assert_mailed(invoice).state, invoice.is_move_sent), (state['state'], True))
        self.outcome(self.invoice)
        with self.woken() as woken:
            self.invoice._liwan_redirect_customer_mail()
        self.assertFalse(woken.records)
        self.assertEqual(self.assert_mailed(self.invoice).state, 'outgoing')

    def test_a_resend_taken_back_leaves_the_document_sent(self):
        self.outcome(self.invoice)
        left = self.assert_mailed(self.invoice)
        left.state = 'sent'
        self.outcome(self.invoice, resend=True)
        self.readdress(self.invoice)
        self.assertEqual((self.mails(self.invoice) - left).state, 'cancel')
        self.assertEqual((left.state, self.invoice.is_move_sent), ('sent', True))
