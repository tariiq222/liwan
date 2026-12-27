# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Payment reminders: the schedule on the Finance settings route and the daily run that mails the pay link."""
from datetime import date
from unittest.mock import MagicMock, patch

from odoo import Command
from odoo.tests import tagged

from .write_common import INVOICES, PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.models.payment_reminder import DEFAULT_OFFSETS, MAIL_KIND
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused

SETTINGS = '/api/v1/finance/settings'
SENDER = 'no-reply@liwanos.example'
TODAY = date(2026, 11, 20)
READER_LOGIN = 'reminders_setup_reader'


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentReminders(LiwanFinanceWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        cls.customer = cls.env['res.partner'].create({
            'name': 'Reminder Customer', 'email': 'customer@example.com', 'liwan_party': True,
        })
        cls.reader = cls.user_with(READER_LOGIN, ['finance.setup.read'])
        cls.reminders = cls.env['liwan.finance.payment.reminder']
        cls.send = cls.env['liwan.mail.send']

    # --- helpers ---------------------------------------------------------------------------------------

    def row(self, company=None):
        return self.env['liwan.finance.settings'].search([('company_id', '=', (company or self.company).id)])

    def enable(self, company=None, offsets=None):
        row = self.row(company)
        row.write({'payment_reminders_enabled': True})
        if offsets is not None:
            row.payment_reminder_step_ids.unlink()
            row.write({'payment_reminder_step_ids': [Command.create({'offset_days': offset}) for offset in offsets]})

    def new_invoice(self, due='2026-11-20', company=None, partner=None, move_type='out_invoice', post=True, dated='2026-10-18'):
        move = self.env['account.move'].with_company(company or self.company).create({
            'move_type': move_type,
            'partner_id': (partner or self.customer).id,
            'invoice_date': dated,
            'invoice_date_due': due,
            'invoice_line_ids': [Command.create({'name': 'Consulting', 'quantity': 1, 'price_unit': 1000, 'tax_ids': []})],
        })
        if post:
            move.action_post()
        return move

    def pay(self, move, amount):
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=move.ids).create({
            'amount': amount, 'payment_date': '2026-11-01', 'journal_id': self._journal(move.company_id, 'bank').id,
        }).action_create_payments()

    def run_reminders(self, today=TODAY):
        with patch.object(type(self.reminders), '_liwan_today', lambda _self, _company: today), \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=float('inf')):
            self.reminders._liwan_run_payment_reminders()

    def mails(self, move):
        return self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', move.id), ('liwan_kind', '=', MAIL_KIND),
        ])

    def logs(self, move):
        return self.reminders.search([('move_id', '=', move.id)])

    def read(self):
        result = self.api('GET', SETTINGS)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def patch_settings(self, **values):
        return self.api('PATCH', SETTINGS, json={'revision': self.row().revision, **values})

    # --- the run ---------------------------------------------------------------------------------------

    def test_the_setting_off_sends_nothing(self):
        move = self.new_invoice()
        self.run_reminders()
        self.assertFalse(self.mails(move))
        self.assertFalse(self.logs(move))

    def test_an_unpaid_invoice_gets_the_due_step_with_its_pay_link(self):
        set_probe_feature(self, key='payments.enabled', enabled=True)
        self.enable()
        move = self.new_invoice()
        self.run_reminders()
        mail = self.mails(move)
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail.liwan_kind, 'finance.payment_reminder')
        self.assertEqual(mail.email_to, 'customer@example.com')
        self.assertIn(move.name, mail.subject)
        self.assertIn(f'/pay/invoice/{move.id}?access_token=', str(mail.body_html))
        self.assertIn('dir="rtl"', str(mail.body_html))
        log = self.logs(move)
        self.assertEqual((log.offset_days, log.due_date, log.mail_id, log.company_id), (0, TODAY, mail, self.company))

    def email_missing(self, move):
        result = self.api('GET', f'{INVOICES}/{move.id}')
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()['reminder_email_missing']

    def test_the_invoice_says_that_its_reminder_has_no_address(self):
        silent = self.env['res.partner'].create({'name': 'Silent Customer', 'liwan_party': True})
        unpaid = self.new_invoice(partner=silent)
        self.assertIs(self.email_missing(unpaid), False)  # the schedule is off
        self.enable()
        self.assertIs(self.email_missing(unpaid), True)
        self.run_reminders()
        self.assertFalse(self.mails(unpaid))
        self.pay(unpaid, 100)
        self.assertEqual(unpaid.payment_state, 'partial')
        self.assertIs(self.email_missing(unpaid), True)
        silent.email = 'not an address'
        self.assertIs(self.email_missing(unpaid), True)
        silent.email = 'silent@example.com'
        self.assertIs(self.email_missing(unpaid), False)
        self.run_reminders()
        self.assertEqual(self.mails(unpaid).email_to, 'silent@example.com')

    def test_an_invoice_that_gets_no_reminder_never_asks_for_an_address(self):
        self.enable()
        silent = self.env['res.partner'].create({'name': 'Silent Customer', 'liwan_party': True})
        paid = self.new_invoice(partner=silent)
        self.pay(paid, paid.amount_total)
        draft = self.new_invoice(partner=silent, post=False)
        credit_note = self.new_invoice(partner=silent, move_type='out_refund')
        bill = self.new_invoice(partner=silent, move_type='in_invoice', post=False)
        bill.ref = 'BILL-1'
        bill.action_post()
        for move in (paid, draft, credit_note, bill):
            self.assertIs(self.email_missing(move), False, move.display_name)

    def test_a_contact_without_an_address_uses_the_one_of_its_company(self):
        self.enable()
        contact = self.env['res.partner'].create({'name': 'Contact', 'liwan_party': True, 'parent_id': self.customer.id, 'type': 'contact'})
        invoice = self.new_invoice(partner=contact)
        self.assertIs(self.email_missing(invoice), False)
        self.customer.email = False
        self.assertIs(self.email_missing(invoice), True)

    def switch_unseen(self, mode):
        """Put the company in another ZATCA environment as another transaction does: nothing cached here knows."""
        self.env.cr.execute('UPDATE res_company SET l10n_sa_api_mode = %s WHERE id = %s', [mode, self.company.id])

    def zatca_accepted(self, move):
        """The document of ``move`` that the environment its company is in now accepted."""
        return self.env['account.edi.document'].create({
            'move_id': move.id, 'edi_format_id': self.env.ref('l10n_sa_edi.edi_sa_zatca').id, 'state': 'sent',
        })

    def deliver(self, mails, on_delivery=lambda: None):
        """The subjects one run of the real delivery path gives to the transport."""
        delivered = []

        def transport(_server, message, **_kwargs):
            delivered.append(str(message['Subject']))
            on_delivery()
            return '<reminder@liwanos.example>'
        server = type(self.env['ir.mail_server'])
        with patch.object(server, '_connect__', return_value=MagicMock()), \
                patch.object(server, '_disable_send', return_value=False), \
                patch.object(server, 'send_email', transport):
            mails.sudo().send()
        return delivered

    def test_a_reminder_that_waited_never_leaves_after_the_company_switched_its_zatca_environment(self):
        self.enable()
        outside = self.new_invoice()  # no ZATCA document
        waited = {
            'a held domain': {'state': 'exception', 'failure_type': 'unknown', 'failure_reason': 'mail_paused'},
            'a ceiling': {'scheduled_date': '2026-11-21 00:00:00'},
        }
        tests = [self.new_invoice() for _wait in waited]
        for move in tests:
            self.zatca_accepted(move)
        self.run_reminders()
        for move, values in zip(tests, waited.values(), strict=True):
            self.mails(move).sudo().write(values)
        self.switch_unseen('prod')
        self.env['mail.mail'].sudo()._liwan_retry_failed()
        queued = self.mails(outside).union(*(self.mails(move) for move in tests))
        self.assertEqual(queued.mapped('state'), ['outgoing'] * 3)
        self.assertEqual(self.deliver(queued), [self.mails(outside).subject])
        self.assertEqual([self.mails(move).state for move in tests], ['cancel', 'cancel'])

    def test_a_switch_in_the_middle_of_a_run_stops_the_reminders_not_sent_yet(self):
        self.enable()
        first, second = moves = [self.new_invoice(), self.new_invoice()]
        for move in moves:
            self.zatca_accepted(move)
        self.run_reminders()
        first_mail, second_mail = self.mails(first), self.mails(second)
        delivered = self.deliver(first_mail | second_mail, on_delivery=lambda: self.switch_unseen('prod'))
        self.assertEqual(delivered, [first_mail.subject])
        self.assertEqual((first_mail.state, second_mail.state), ('sent', 'cancel'))

    def test_an_invoice_of_another_zatca_environment_is_never_reminded(self):
        self.enable()
        silent = self.env['res.partner'].create({'name': 'Silent Customer', 'liwan_party': True})
        for company_mode, document_mode in (('prod', 'sandbox'), ('sandbox', 'prod')):
            with self.subTest(company=company_mode, document=document_mode):
                self.switch_unseen(company_mode)
                self.company.invalidate_recordset(['l10n_sa_api_mode'])
                other, own, unreachable = self.new_invoice(), self.new_invoice(), self.new_invoice(partner=silent)
                for move, mode in ((other, document_mode), (own, company_mode), (unreachable, document_mode)):
                    self.zatca_accepted(move).liwan_zatca_environment = mode
                self.run_reminders()
                self.assertEqual((len(self.mails(other)), len(self.logs(other))), (0, 0))
                self.assertEqual(len(self.mails(own)), 1)
                self.assertIs(unreachable._liwan_reminder_email_missing(), False)

    def test_the_same_step_is_not_sent_twice(self):
        self.enable()
        move = self.new_invoice()
        self.run_reminders()
        self.run_reminders()
        self.assertEqual(len(self.mails(move)), 1)

    def test_a_concurrent_run_that_already_logged_the_step_sends_nothing(self):
        self.enable()
        move = self.new_invoice()
        self.reminders.create({'move_id': move.id, 'offset_days': 0, 'due_date': move.invoice_date_due})
        self.assertTrue(self.reminders._liwan_remind_invoice(move, 0, TODAY, False))
        self.assertFalse(self.mails(move))
        self.assertEqual(len(self.logs(move)), 1)

    def test_a_paid_invoice_gets_none_and_a_partly_paid_one_does(self):
        self.enable()
        paid = self.new_invoice()
        self.pay(paid, paid.amount_total)
        partial = self.new_invoice()
        self.pay(partial, 100)
        self.assertEqual(partial.payment_state, 'partial')
        self.run_reminders()
        self.assertFalse(self.mails(paid))
        self.assertEqual(len(self.mails(partial)), 1)

    def test_an_invoice_in_payment_gets_none(self):
        self.enable()
        move = self.new_invoice()
        move.write({'payment_state': 'in_payment'})
        self.run_reminders()
        self.assertFalse(self.mails(move))
        self.assertFalse(self.logs(move))

    def test_a_payment_made_during_the_run_stops_the_reminder(self):
        self.enable()
        move = self.new_invoice()
        model = type(self.reminders)
        original = model._liwan_due_step

        def pay_then_choose(record, due_date, invoice_date, offsets, today):
            self.pay(move, move.amount_total)
            return original(record, due_date, invoice_date, offsets, today)

        with patch.object(model, '_liwan_due_step', pay_then_choose):
            self.run_reminders()
        self.assertIn(move.payment_state, ('paid', 'in_payment'))
        self.assertFalse(self.mails(move))
        self.assertFalse(self.logs(move))

    def test_the_company_name_and_invoice_number_are_escaped_in_the_body(self):
        script = '<script>alert(1)</script>'
        self.enable()
        self.company.name = f'Acme {script}'
        move = self.new_invoice()
        self.env.flush_all()
        self.env.cr.execute('UPDATE account_move SET name = %s WHERE id = %s', (f'INV {script}', move.id))
        move.invalidate_recordset(['name'])
        self.run_reminders()
        body = str(self.mails(move).body_html)
        self.assertNotIn(script, body)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', body)

    def test_without_online_payments_the_reminder_has_no_pay_link(self):
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.enable()
        move = self.new_invoice()
        self.run_reminders()
        body = str(self.mails(move).body_html)
        self.assertIn(move.name, body)
        self.assertNotIn('/pay/invoice/', body)

    def test_a_payment_cancels_the_reminder_still_in_the_queue(self):
        self.enable()
        move = self.new_invoice()
        self.run_reminders()
        mail = self.mails(move)
        self.assertEqual(mail.state, 'outgoing')
        self.pay(move, move.amount_total)
        self.assertEqual(mail.state, 'cancel')

    def queued_reminder(self):
        self.enable()
        move = self.new_invoice()
        self.run_reminders()
        mail = self.mails(move)
        self.assertEqual(mail.state, 'outgoing')
        return move, mail

    def test_a_reset_to_draft_cancels_the_reminder_still_in_the_queue(self):
        move, mail = self.queued_reminder()
        move.button_draft()
        self.assertEqual(mail.state, 'cancel')

    def test_cancelling_the_invoice_cancels_the_reminder_still_in_the_queue(self):
        move, mail = self.queued_reminder()
        move.button_cancel()
        self.assertEqual((move.state, mail.state), ('cancel', 'cancel'))

    def test_a_full_credit_note_cancels_the_reminder_still_in_the_queue(self):
        move, mail = self.queued_reminder()
        move._reverse_moves(cancel=True)
        self.assertEqual((move.payment_state, mail.state), ('reversed', 'cancel'))

    def test_a_partial_credit_note_keeps_the_reminder(self):
        move, mail = self.queued_reminder()
        refund = move._reverse_moves()
        refund.invoice_line_ids.price_unit = 100
        refund.action_post()
        (move + refund).line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').reconcile()
        self.assertEqual((move.payment_state, mail.state), ('partial', 'outgoing'))

    def test_a_held_reminder_is_cancelled_with_the_invoice_and_a_sent_one_is_kept(self):
        move, held = self.queued_reminder()
        held.sudo().write({'state': 'exception', 'failure_type': 'unknown', 'failure_reason': 'mail_paused'})
        sent = self.send._liwan_send(move._name, move.id, MAIL_KIND, ['customer@example.com'], 'S', '<p>B</p>').sudo()
        sent.write({'state': 'sent'})
        move.button_draft()
        self.assertEqual((held.state, sent.state), ('cancel', 'sent'))

    def test_the_run_stops_once_the_cron_time_is_up(self):
        self.enable()
        self.enable(self.other_company)
        own = self.new_invoice()
        other = self.new_invoice(company=self.other_company)
        with patch.object(type(self.reminders), '_liwan_today', lambda _self, _company: TODAY), \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=0.0):
            self.reminders._liwan_run_payment_reminders()
        self.assertEqual(len(self.mails(own) + self.mails(other)), 1)

    def test_a_busy_invoice_is_left_to_the_next_run(self):
        self.enable()
        move = self.new_invoice()
        with patch.object(type(move), 'try_lock_for_update', lambda records, **_kw: records.browse()):
            self.run_reminders()
        self.assertFalse(self.mails(move))
        self.assertFalse(self.logs(move))
        self.run_reminders()
        self.assertEqual(len(self.mails(move)), 1)

    def test_a_malformed_customer_email_is_skipped(self):
        self.enable()
        self.customer.email = 'ali@'
        move = self.new_invoice()
        self.run_reminders()
        self.assertFalse(self.mails(move))
        self.assertFalse(self.logs(move))

    def test_no_reminder_goes_before_the_invoice_date(self):
        self.enable()
        move = self.new_invoice(due='2026-11-21', dated='2026-11-20')
        self.run_reminders()
        self.assertFalse(self.mails(move))
        self.assertFalse(self.logs(move))

    def test_drafts_cancelled_vendor_bills_and_credit_notes_get_none(self):
        self.enable()
        draft = self.new_invoice(post=False)
        cancelled = self.new_invoice(post=False)
        cancelled.button_cancel()
        bill = self.new_invoice(move_type='in_invoice')
        refund = self.new_invoice(move_type='out_refund')
        self.run_reminders()
        for move in (draft, cancelled, bill, refund):
            with self.subTest(move_type=move.move_type, state=move.state):
                self.assertFalse(self.mails(move))

    def test_each_company_follows_its_own_setting(self):
        self.enable(self.other_company)
        own = self.new_invoice()
        other = self.new_invoice(company=self.other_company)
        self.run_reminders()
        self.assertFalse(self.mails(own))
        self.assertEqual(len(self.mails(other)), 1)
        self.assertEqual(self.logs(other).company_id, self.other_company)

    def test_one_mail_per_invoice_per_run_the_latest_due_step(self):
        self.enable(offsets=[0, 1, 2])
        move = self.new_invoice(due='2026-11-18')
        self.run_reminders()
        self.assertEqual(len(self.mails(move)), 1)
        self.assertEqual(self.logs(move).offset_days, 2)
        self.run_reminders(date(2026, 11, 21))
        self.assertEqual(len(self.mails(move)), 1)

    def test_a_step_older_than_three_days_is_not_sent(self):
        self.enable(offsets=[0])
        late = self.new_invoice(due='2026-11-16')
        recent = self.new_invoice(due='2026-11-17')
        self.run_reminders()
        self.assertFalse(self.mails(late))
        self.assertEqual(len(self.mails(recent)), 1)

    def test_a_step_before_the_due_date_is_sent_when_its_day_comes(self):
        self.enable()
        move = self.new_invoice(due='2026-11-23')
        self.run_reminders()
        self.assertEqual(self.logs(move).offset_days, -3)

    def test_a_customer_without_email_is_skipped(self):
        self.enable()
        move = self.new_invoice(partner=self.partner)
        self.run_reminders()
        self.assertFalse(self.mails(move))
        self.assertFalse(self.logs(move))

    def test_a_refused_domain_logs_nothing_and_retries_next_day(self):
        self.enable()
        move = self.new_invoice()
        refusal = LiwanMailRefused('paused', 'mail_paused')
        with patch.object(type(self.send), '_liwan_send', side_effect=refusal):
            self.run_reminders()
        self.assertFalse(self.logs(move))
        with patch.object(type(self.send), '_liwan_sender_or_refusal', return_value=(None, refusal)):
            self.run_reminders()
        self.assertFalse(self.logs(move))
        self.run_reminders(date(2026, 11, 21))
        self.assertEqual(len(self.mails(move)), 1)

    def test_no_sender_configured_sends_nothing_and_logs_nothing(self):
        self.enable()
        move = self.new_invoice()
        with patch.object(type(self.send), '_liwan_sender', return_value=None):
            self.run_reminders()
        self.assertFalse(self.mails(move))
        self.assertFalse(self.logs(move))

    def test_the_feature_off_sends_nothing(self):
        self.enable()
        move = self.new_invoice()
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.run_reminders()
        self.assertFalse(self.mails(move))

    # --- the settings route ----------------------------------------------------------------------------

    def test_the_settings_read_the_defaults(self):
        body = self.read()
        self.assertEqual((body['payment_reminders_enabled'], body['payment_reminder_offsets']), (False, list(DEFAULT_OFFSETS)))

    def test_a_manager_switches_reminders_on_with_a_schedule_stored_sorted(self):
        result = self.patch_settings(payment_reminders_enabled=True, payment_reminder_offsets=[14, -7, 0])
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['payment_reminders_enabled'], body['payment_reminder_offsets']), (True, [-7, 0, 14]))
        self.assertEqual(self.row().payment_reminder_step_ids.mapped('offset_days'), [-7, 0, 14])
        self.assertEqual(self.read()['payment_reminder_offsets'], [-7, 0, 14])

    def test_an_invalid_schedule_is_refused_naming_the_field(self):
        for offsets in ([-31], [91], [0, 0], [1, 2, 3, 4, 5, 6, 7], [], [1.5], 'soon'):
            with self.subTest(offsets=offsets):
                self.assertRefused(
                    self.patch_settings(payment_reminders_enabled=True, payment_reminder_offsets=offsets),
                    422, 'invalid', 'payment_reminder_offsets',
                )
        self.assertRefused(self.patch_settings(payment_reminders_enabled='yes'), 422, 'invalid', 'payment_reminders_enabled')
        self.assertFalse(self.row().payment_reminders_enabled)
        self.assertEqual(self.row().payment_reminder_step_ids.mapped('offset_days'), list(DEFAULT_OFFSETS))

    def test_a_reader_cannot_change_the_schedule(self):
        self.authenticate(READER_LOGIN, PASSWORD)
        self.assertEqual(self.read()['payment_reminders_enabled'], False)
        self.assertRefused(self.patch_settings(payment_reminders_enabled=True), 403, 'forbidden')
        self.assertFalse(self.row().payment_reminders_enabled)

    def test_the_feature_off_closes_the_settings_route(self):
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.assertRefused(self.api('GET', SETTINGS), 403, 'feature_not_included')
        self.assertRefused(self.patch_settings(payment_reminders_enabled=True), 403, 'feature_not_included')

    def test_a_new_branch_starts_with_its_parent_schedule(self):
        self.enable(offsets=[-1, 5])
        branch = self.env['res.company'].create({'name': 'Reminder Branch', 'parent_id': self.company.id})
        row = self.row(branch)
        self.assertTrue(row.payment_reminders_enabled)
        self.assertEqual(row.payment_reminder_step_ids.mapped('offset_days'), [-1, 5])
