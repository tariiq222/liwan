# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A subscription invoice that money paid reaches its customer once, by mail, from the hourly run.

``liwan_payments_notify``, installed with the addons this bridge depends on, queues the mail."""
from unittest.mock import patch

from odoo.tests import RecordCapturer, tagged
from odoo.tools import mute_logger

from .cheque_common import ChequeCase
from .common import BILLING_CRON, SubscriptionsFinanceCase
from .test_autocharge import RenewalCase
from odoo.addons.liwan_payments.models.account_move import MailOutcome
from odoo.addons.liwan_subscriptions.tests.common import billing_period

BILLING_LOGGER = 'odoo.addons.liwan_subscriptions_finance.models.subscription'
MAIL_KIND = 'payments.invoice'
PDF = b'%PDF-1.4 subscription invoice'


class PaidInvoiceMailCase(SubscriptionsFinanceCase):
    """The bridge fixture with a sender, the real mail queue and a stand-in for the PDF engine."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].set_param('mail.default.from', 'no-reply@liwanos.example')

    def setUp(self):
        # The Subscriptions fixture replaces the queue: keep the real one here.
        send = type(self.env['liwan.mail.send'])._liwan_send
        super().setUp()
        self.patch(type(self.env['liwan.mail.send']), '_liwan_send', send)
        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', lambda *_args, **_kwargs: (PDF, 'pdf'))

    def paid(self):
        """A subscription and its first invoice, paid by a transfer and not mailed yet."""
        subscription, invoice = self.billed()
        self.register_payment(invoice)
        self.assertEqual((subscription.charge_ids.settlement, invoice.is_move_sent), ('paid', False))
        return subscription, invoice

    def two_billed(self):
        """The unpaid invoices of two subscriptions: billing one more runs the mail, so both are billed before a payment."""
        return self.billed()[1], self.billed()[1]

    def invoice_mails(self, invoice):
        return self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', 'in', invoice.ids), ('liwan_kind', '=', MAIL_KIND),
        ])

    def assert_mailed(self, invoice):
        """One mail with the PDF waits for the customer of ``invoice``; the mail."""
        mail = self.invoice_mails(invoice)
        self.assertEqual((len(mail), mail.state, mail.email_to), (1, 'outgoing', invoice.partner_id.email))
        self.assertEqual((mail.attachment_ids.raw, invoice.is_move_sent), (PDF, True))
        return mail

    def assert_not_mailed(self, invoice):
        self.assertEqual((len(self.invoice_mails(invoice)), any(invoice.mapped('is_move_sent'))), (0, False))

    def assert_told(self, subscription, times):
        """The seller got ``times`` bells, sent-log rows and log rows about an invoice that was not mailed."""
        event = 'invoice_not_mailed'
        bells = self.env['mail.message'].search_count([
            ('model', '=', 'liwan.subscription'), ('res_id', '=', subscription.id), ('liwan_subscriptions_event', '=', event),
        ])
        notices = self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id), ('kind', '=', event)])
        self.assertEqual((bells, notices.mapped('audience')), (times, ['seller'] * times))
        self.assertEqual(self.log_kinds(subscription).count('alert'), times)

    def runs_asked(self):
        """Captures the wake-ups of the hourly run."""
        return RecordCapturer(self.env['ir.cron.trigger'], [('cron_id', '=', self.env.ref(BILLING_CRON).id)])

    def run_billing_with_budget(self, seconds):
        """A real cron call's progress; its first billing row consumes the controlled soft time budget."""
        billing_cron = self.env.ref(BILLING_CRON)
        cron, progress = billing_cron.with_context(cron_id=billing_cron.id)._add_progress()

        def commit_progress(_cron, processed=0, *, remaining=None, **_kwargs):
            progress.write({
                'remaining': max(progress.remaining - processed, 0) if remaining is None else remaining,
                'done': progress.done + processed,
            })
            return 0 if progress.done else seconds

        with patch.object(type(self.env['ir.cron']), '_commit_progress', commit_progress):
            self.env['liwan.subscription'].with_context(cron.env.context)._liwan_run_billing()
        self.env.invalidate_all()
        return progress


@tagged('post_install', '-at_install', 'liwan')
class TestAutomaticChargeMail(PaidInvoiceMailCase, RenewalCase):

    def test_the_invoice_of_a_paid_automatic_charge_is_mailed_once_with_its_pdf(self):
        _subscription, charge = self.renewal()
        invoice = self.env['account.move'].browse(charge.invoice_id)
        self.assert_not_mailed(invoice)
        self.run_autocharges()
        self.assertEqual((charge.settlement, invoice.payment_state), ('paid', 'paid'))
        self.assert_not_mailed(invoice)
        self.run_billing()
        mail = self.assert_mailed(invoice)
        self.run_billing()
        self.assertEqual(self.assert_mailed(invoice), mail)


@tagged('post_install', '-at_install', 'liwan')
class TestChequeMail(PaidInvoiceMailCase, ChequeCase):

    def test_a_cheque_mails_nothing_until_the_bank_collects_it(self):
        _subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.run_billing()
        self.assert_not_mailed(invoice)
        self.collect(cheque)
        self.run_billing()
        self.run_billing()
        self.assert_mailed(invoice)


@tagged('post_install', '-at_install', 'liwan')
class TestPaidInvoiceMail(PaidInvoiceMailCase):

    # ---- once ----

    def test_a_payment_asks_for_the_run_that_mails_its_invoice_once(self):
        _subscription, invoice = self.billed()
        self.run_billing()
        self.assert_not_mailed(invoice)
        with self.runs_asked() as asked:
            self.register_payment(invoice, user=self.accountant)
        self.assertEqual(len(asked.records), 1)
        self.assert_not_mailed(invoice)
        self.run_billing()
        mail = self.assert_mailed(invoice)
        mail.state = 'sent'
        with self.runs_asked() as asked:
            invoice._invoice_paid_hook()
            self.run_billing()
        self.assertEqual((self.invoice_mails(invoice), len(asked.records)), (mail, 0))

    def test_an_invoice_staff_sent_before_the_payment_is_not_mailed_again(self):
        _subscription, sent = self.billed()
        sent._liwan_mail_to_customer()
        by_staff = self.assert_mailed(sent)
        self.register_payment(sent)
        _other, invoice = self.paid()
        self.run_billing()
        self.assertEqual(self.assert_mailed(sent), by_staff)
        self.assert_mailed(invoice)

    def test_an_invoice_whose_money_came_back_before_the_run_is_not_mailed(self):
        bounced, invoice = self.two_billed()
        for move in (bounced, invoice):
            self.register_payment(move)
        self.env['account.move.line'].search([
            ('move_id', '=', bounced.id), ('account_id.account_type', '=', 'asset_receivable'),
        ]).remove_move_reconcile()
        self.run_billing()
        self.assert_not_mailed(bounced)
        self.assert_mailed(invoice)

    def test_an_invoice_already_mailed_is_not_checked_for_money_again(self):
        _subscription, invoice = self.paid()
        self.run_billing()
        self.assert_mailed(invoice)
        Move = type(self.env['account.move'])
        with patch.object(Move, '_liwan_paid_by_money', autospec=True, side_effect=Move._liwan_paid_by_money) as checked:
            self.env['liwan.subscription']._liwan_mail_paid_invoices()
        self.assertEqual(checked.call_count, 0)

    # ---- held back ----

    def test_nothing_is_mailed_while_the_customer_notices_are_off_and_once_when_they_are_on_again(self):
        _subscription, invoice = self.paid()
        self.settings.customer_notices_enabled = False
        self.run_billing()
        self.assert_not_mailed(invoice)
        self.settings.customer_notices_enabled = True
        self.today = self.day(30)
        self.run_billing()
        self.run_billing()
        self.assert_mailed(invoice)

    def test_nothing_is_mailed_while_the_tenant_is_inactive_and_once_when_it_is_active_again(self):
        subscription, invoice = self.paid()
        self.outward = False
        self.run_billing()
        self.assert_not_mailed(invoice)
        self.assert_told(subscription, 0)
        self.outward = True
        self.today = self.day(30)
        self.run_billing()
        self.run_billing()
        self.assert_mailed(invoice)

    def test_an_invoice_of_another_zatca_environment_is_not_mailed(self):
        subscription, invoice = self.paid()
        document = self.env['account.edi.document'].create({
            'move_id': invoice.id, 'edi_format_id': self.env.ref('l10n_sa_edi.edi_sa_zatca').id, 'state': 'sent',
        })
        own = invoice.company_id.l10n_sa_api_mode
        self.assertEqual(document.liwan_zatca_environment, own)
        document.liwan_zatca_environment = 'prod'
        self.assertNotEqual(own, 'prod')
        self.run_billing()
        self.assert_not_mailed(invoice)
        self.assert_told(subscription, 0)
        document.liwan_zatca_environment = own
        self.run_billing()
        self.assert_mailed(invoice)

    def test_an_invoice_settled_31_days_ago_is_not_mailed(self):
        old, recent = self.two_billed()
        self.register_payment(old)
        self.today = self.day(1)
        self.register_payment(recent)
        self.today = self.day(30)
        self.run_billing()
        self.assert_not_mailed(old)
        self.assert_mailed(recent)

    # ---- the seller ----

    def test_a_customer_without_an_address_rings_the_seller_once_and_is_mailed_later(self):
        subscription, invoice = self.paid()
        email, invoice.partner_id.email = invoice.partner_id.email, False
        for _run in range(2):
            self.today = self.day(1)
            self.run_billing()
            self.assert_not_mailed(invoice)
            self.assert_told(subscription, 1)
        invoice.partner_id.email = email
        self.run_billing()
        self.assert_mailed(invoice)
        self.run_billing()
        self.assert_mailed(invoice)
        self.assert_told(subscription, 1)

    def test_a_mail_that_failed_for_good_rings_the_seller_once_and_is_not_sent_again(self):
        subscription, invoice = self.paid()
        self.run_billing()
        mail = self.assert_mailed(invoice)
        self.assert_told(subscription, 0)
        mail.write({'state': 'exception', 'failure_type': 'mail_email_invalid', 'failure_reason': 'refused'})
        for _run in range(2):
            self.today = self.day(1)
            self.run_billing()
            self.assertEqual((self.invoice_mails(invoice), invoice.is_move_sent), (mail, True))
            self.assert_told(subscription, 1)

    # ---- never by itself ----

    def test_a_founding_and_a_free_period_mail_nothing(self):
        _subscription, invoice = self.paid()
        founding = self.make(founding_in=14)
        free = self.make(
            founding_in=0, lines=[{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 100.0, 'free_until': self.day(31)}],
        )
        self.run_billing()
        free._liwan_settle_timers()
        self.run_billing()
        self.assertEqual(free.charge_ids.settlement, 'free')
        self.assertFalse(self.invoices_of(founding) | self.invoices_of(free))
        self.assertEqual(self.env['mail.mail'].search([('liwan_kind', '=', MAIL_KIND)]), self.assert_mailed(invoice))

    def test_a_payment_on_an_ended_subscription_mails_nothing(self):
        ended, late = self.billed()
        ended._liwan_end('the customer left')
        self.register_payment(late)
        self.assertTrue(ended.charge_ids.paid_on_ended)
        # Paid while it was live: its end does not take the invoice away from the customer.
        left, invoice = self.paid()
        left._liwan_end('the customer left')
        self.run_billing()
        self.assert_not_mailed(late)
        self.assert_mailed(invoice)

    def test_a_payment_the_seller_was_told_to_look_at_mails_nothing(self):
        """The period was covered by hand before its invoice was paid."""
        subscription, covered = self.billed()
        period = billing_period(subscription.founding_ends_on)
        subscription.with_user(self.manager)._liwan_manual_settle('paid in cash', 'activate', *period)
        self.register_payment(covered)
        self.assertEqual(subscription.charge_ids.settlement, 'paid')
        _other, invoice = self.paid()
        self.run_billing()
        self.assert_not_mailed(covered)
        self.assert_mailed(invoice)

    def test_a_refunded_invoice_is_not_mailed(self):
        refunded, invoice = self.two_billed()
        for move in (refunded, invoice):
            self.register_payment(move)
        self.env['liwan.subscription']._liwan_report_invoice_refunded(refunded.id)
        self.assertTrue(refunded.liwan_subscription_id.charge_ids.refunded_on)
        self.run_billing()
        self.assert_not_mailed(refunded)
        self.assert_mailed(invoice)

    # ---- the run ----

    def test_a_call_without_time_left_mails_nothing(self):
        _subscription, invoice = self.paid()
        with patch.object(type(self.env['ir.cron']), '_commit_progress', lambda _cron, *_args, **_kwargs: 0), \
                self.runs_asked() as asked:
            self.run_billing()
        self.assert_not_mailed(invoice)
        self.assertFalse(asked.records)
        self.run_billing()
        self.assert_mailed(invoice)

    def test_the_last_billing_turn_keeps_unmailed_paid_invoices_scheduled_when_time_runs_out(self):
        subscription, invoice = self.paid()
        subscription._liwan_visit_first('billing_visited_at')
        with self.runs_asked() as asked:
            progress = self.run_billing_with_budget(60)
            self.assertTrue(subscription.billing_visited_at)
            self.assert_not_mailed(invoice)
            self.assertGreater(progress.remaining, 0, 'Paid invoice mail needs a continuation after the final turn')
            # Odoo calls again with the same exhausted deadline before handing this pass to a fresh job.
            handoff = self.run_billing_with_budget(0)
            self.assertEqual((handoff.done, handoff.remaining), (0, 1))
            self.assert_not_mailed(invoice)
            completed = self.run_billing_with_budget(60)
        self.assertEqual((completed.done, completed.remaining, len(asked.records)), (0, 0, 0))
        self.assert_mailed(invoice)

    def test_an_exhausted_mail_continuation_does_not_keep_scheduling_without_progress(self):
        subscription, invoice = self.paid()
        subscription._liwan_visit_first('billing_visited_at')
        self.run_billing_with_budget(60)
        self.run_billing_with_budget(0)
        with self.runs_asked() as asked:
            stopped = self.run_billing_with_budget(0)
        self.assertEqual((stopped.done, stopped.remaining, len(asked.records)), (0, 0, 0))
        self.assert_not_mailed(invoice)

    def test_a_mail_continuation_that_finds_no_customer_address_finishes(self):
        subscription, invoice = self.paid()
        invoice.partner_id.email = False
        subscription._liwan_visit_first('billing_visited_at')
        self.run_billing_with_budget(60)
        self.run_billing_with_budget(0)
        with self.runs_asked() as asked:
            completed = self.run_billing_with_budget(60)
        self.assertEqual((completed.done, completed.remaining, len(asked.records)), (0, 0, 0))
        self.assert_not_mailed(invoice)
        self.assert_told(subscription, 1)

    def test_pending_mail_does_not_replace_the_remaining_billing_backlog(self):
        subscription, invoice = self.paid()
        subscription._liwan_visit_first('billing_visited_at')
        self.make(founding_in=0)
        self.make(founding_in=0)
        progress = self.run_billing_with_budget(60)
        self.assertEqual((progress.done, progress.remaining), (1, 2))
        self.assert_not_mailed(invoice)

    def test_a_failed_pending_mail_read_does_not_undo_or_poison_billing_progress(self):
        subscription, invoice = self.paid()
        subscription._liwan_visit_first('billing_visited_at')

        def broken_selection():
            self.env.cr.execute('SELECT 1 / 0', log_exceptions=False)

        with patch.object(type(subscription), '_liwan_charges_to_mail', side_effect=broken_selection), mute_logger(BILLING_LOGGER):
            progress = self.run_billing_with_budget(60)
        self.assertEqual((progress.done, progress.remaining), (1, 0))
        self.assertTrue(subscription.billing_visited_at)
        self.assert_not_mailed(invoice)

    def test_the_run_is_asked_for_again_only_when_it_queued_a_mail_and_left_another(self):
        one, other = self.two_billed()
        for move in (one, other):
            self.register_payment(move)
        for code, asked_again in (('queued', 1), ('failed', 0)):
            outcomes = {one.id: MailOutcome(code), other.id: MailOutcome('busy')}
            with patch.object(type(one), '_liwan_mail_to_customer', return_value=outcomes), self.runs_asked() as asked:
                self.run_billing()
            self.assertEqual(len(asked.records), asked_again, code)

    def test_a_mail_pass_that_fails_does_not_undo_the_billing(self):
        self.paid()
        fresh = self.make(founding_in=0)
        with patch.object(type(self.env['account.move']), '_liwan_mail_to_customer', side_effect=ZeroDivisionError), \
                mute_logger(BILLING_LOGGER):
            self.run_billing()
        self.assertEqual(self.invoices_of(fresh).state, 'posted')
