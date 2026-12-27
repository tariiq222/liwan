# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The once-only claim of ``finance.invoice.paid`` between two real database transactions, not one TestCursor."""
import base64
import ipaddress
import os
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api
from odoo.models import Model
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method
from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE

ANNOUNCEMENT = 'liwan.finance.paid.announcement'
PUBLIC_ADDRESS = '93.184.216.34'
COUNTER = 'SELECT last_sequence FROM liwan_integration_event_counter WHERE company_id = %s'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoicePaidRace(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        key_patch = patch.dict(os.environ, {secret_box.KEYS_ENV: f'k1:{key}', secret_box.KEY_ID_ENV: 'k1'})
        key_patch.start()
        cls.addClassCleanup(key_patch.stop)

    def setUp(self):
        super().setUp()
        # The features are opened here and not in the tenant profile: a committed policy would outlive the test.
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_feature_included', lambda model, key: True)
        self.patch(
            type(self.env['liwan.integration.webhook']), '_liwan_resolve',
            lambda model, host, port: [ipaddress.ip_address(PUBLIC_ADDRESS)],
        )

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.ref('base.main_company').ids})

    def outbox_state(self, env):
        """What the committed fixtures would leave changed in the outbox of the company: ``(counter, last trigger id)``."""
        env.cr.execute(COUNTER, [env.company.id])
        return env.cr.fetchone(), env['ir.cron.trigger'].search([], order='id desc', limit=1).id

    def restore_outbox(self, env, endpoint_id, state):
        counter, last_trigger = state
        self.stored_events(env).unlink()
        env['liwan.integration.endpoint'].browse(endpoint_id).unlink()
        env['ir.cron.trigger'].search([('id', '>', last_trigger)]).unlink()
        if counter:
            env.cr.execute(
                'UPDATE liwan_integration_event_counter SET last_sequence = %s WHERE company_id = %s',
                [counter[0], env.company.id],
            )
        else:
            env.cr.execute('DELETE FROM liwan_integration_event_counter WHERE company_id = %s', [env.company.id])

    def subscribed_endpoint(self, env, tag):
        endpoint, _secret = env['liwan.integration.endpoint']._liwan_create_endpoint({
            'name': f'Paid race {tag}', 'url': 'https://hooks.example.com/in', 'event_types': [EVENT_TYPE],
        })
        return endpoint.id

    def sale_journal(self, env, tag, income):
        journal = env['account.journal'].create({
            'company_id': env.company.id, 'name': f'Paid race {tag}', 'code': 'R' + tag[:4], 'type': 'sale',
            'default_account_id': income.id,
        })
        # A company registered for VAT sends ZATCA e-invoices, which a journal that is not onboarded refuses.
        zatca = env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
        if zatca:
            journal.edi_format_ids = [Command.unlink(zatca.id)]
        return journal

    def remove_journals(self, journals):
        checks = journals.check_sequence_id  # every journal creates one and does not remove it
        journals.unlink()
        checks.unlink()

    @contextmanager
    def unannounced_invoice(self):
        """Commit a paid, unannounced customer invoice (zero total, so it needs no payment) and a subscribed endpoint,
        yield the invoice id, and remove everything that was committed."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            outbox = self.outbox_state(env)
            accounts = env['account.account'].create([
                {'code': f'RACE{tag}{i}', 'name': f'Paid race {tag} {kind}', 'account_type': kind,
                 'reconcile': kind == 'asset_receivable', 'company_ids': [Command.set(env.company.ids)]}
                for i, kind in enumerate(('income', 'asset_receivable'))
            ])
            journal = self.sale_journal(env, tag, accounts[0])
            partner = env['res.partner'].create({'name': f'Paid race {tag}', 'property_account_receivable_id': accounts[1].id})
            move = env['account.move'].create({
                'move_type': 'out_invoice', 'partner_id': partner.id, 'journal_id': journal.id,
                'invoice_date': '2026-10-18', 'invoice_date_due': '2026-10-18',
                'invoice_line_ids': [Command.create(
                    {'name': 'Free of charge', 'account_id': accounts[0].id, 'price_unit': 0, 'tax_ids': []},
                )],
            })
            move.action_post()
            # Posting announced it while nobody listened: take the announcement and its claim back, then subscribe.
            env[ANNOUNCEMENT].search([('move_id', '=', move.id)]).unlink()
            move.write({'liwan_paid_announced_at': False})
            endpoint_id = self.subscribed_endpoint(env, tag)
            cursor.commit()
        try:
            yield move.id
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                self.restore_outbox(env, endpoint_id, outbox)
                entry = env['account.move'].browse(move.id)
                entry.button_draft()
                entry.with_context(force_delete=True).unlink()
                env['res.partner'].browse(partner.id).unlink()
                self.remove_journals(env['account.journal'].browse(journal.id))
                env['account.account'].browse(accounts.ids).unlink()
                cursor.commit()

    @contextmanager
    def invoices_awaiting_a_cheque(self):
        """Commit two paid invoices of 200 that wait for the bank, and what the races reconcile, all posted beforehand so
        that a race creates no entry (a journal's next number would conflict by itself):

        * ``cheques``: settled by two cheques;
        * ``mixed``: half settled by a cheque, with a posted card payment of the other half, not allocated yet.

        Each cheque is alone in a validated deposit, with the bank entry that will match it. A deposit clears without
        writing anything on its cheques, so nothing but the announcement makes two transactions conflict.

        Yields the ids of the invoices and the pairs of lines to reconcile, and removes everything that was committed.
        """
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            company = env.company
            outbox = self.outbox_state(env)
            settings = env['liwan.finance.settings']._liwan_ensure(company)
            section = settings.module_cheques
            settings.module_cheques = True
            accounts = env['account.account'].create([
                {'code': f'CHQ{tag}{i}', 'name': f'Cheque race {tag} {i}', 'account_type': kind, 'reconcile': reconcile,
                 'company_ids': [Command.set(company.ids)]}
                for i, (kind, reconcile) in enumerate((
                    ('income', False), ('asset_receivable', True), ('asset_cash', False), ('asset_current', True),
                    ('asset_cash', False), ('asset_current', True),
                ))
            ])
            income, receivable, drawer, in_hand, cash, in_bank = accounts
            sales = self.sale_journal(env, tag, income)
            receiving, bank = env['account.journal'].create([
                {'company_id': company.id, 'name': f'{name} {tag}', 'code': name[:1] + tag[:4], 'type': 'bank',
                 'default_account_id': account.id}
                for name, account in (('Cheques', drawer), ('Bank', cash))
            ])
            bank.set_bank_account(f'98{int(tag[:6], 16):08d}')
            bank_account = bank.bank_account_id
            cheque_method(receiving, 'inbound').payment_account_id = in_hand
            cheque_method(bank, 'inbound').payment_account_id = in_bank
            partner = env['res.partner'].create({
                'name': f'Cheque race {tag}', 'property_account_receivable_id': receivable.id, 'liwan_party': True,
            })
            invoices = env['account.move'].create([{
                'move_type': 'out_invoice', 'partner_id': partner.id, 'journal_id': sales.id,
                'invoice_date': '2026-10-18', 'invoice_date_due': '2026-10-18',
                'invoice_line_ids': [Command.create(
                    {'name': 'Service', 'account_id': income.id, 'price_unit': 200, 'tax_ids': []},
                )],
            } for _index in range(2)])
            invoices.action_post()

            def pay(journal, **values):
                payment = env['account.payment'].create({
                    'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': partner.id, 'amount': 100,
                    'date': '2026-10-19', 'journal_id': journal.id,
                    'payment_method_line_id': cheque_method(journal, 'inbound').id, **values,
                })
                payment.action_post()
                return payment

            def on(account, records):
                return records.line_ids.filtered(lambda line: line.account_id == account)

            def bank_entry(line):
                """The posted bank entry that matches ``line``, and the pair to reconcile."""
                entry = env['account.move'].create({'journal_id': bank.id, 'date': '2026-10-19', 'line_ids': [
                    Command.create({'account_id': line.account_id.id, 'credit': 100, 'name': 'bank match'}),
                    Command.create({'account_id': cash.id, 'debit': 100, 'name': 'bank match'}),
                ]})
                entry.action_post()
                return line | on(line.account_id, entry)

            cheques = env['account.payment'].union(*(
                pay(receiving, liwan_is_cheque=True, liwan_cheque_number=f'{tag}-{i}', liwan_cheque_bank_name='Race Bank')
                for i in range(3)
            ))
            card = pay(bank)
            paid_by_cheques, mixed = invoices
            (on(receivable, paid_by_cheques) | on(receivable, cheques[:2].move_id)).reconcile()
            (on(receivable, mixed) | on(receivable, cheques[2].move_id)).reconcile()
            deposits = env['account.check.deposit'].create([{
                'company_id': company.id, 'deposit_date': '2026-10-19', 'journal_id': receiving.id, 'bank_journal_id': bank.id,
            } for _cheque in cheques])
            for deposit, cheque in zip(deposits, cheques):
                deposit._liwan_edit_batch({}, cheque)
            deposits.validate_deposit()
            matches = [bank_entry(deposit._liwan_deposit_counterpart()).ids for deposit in deposits]
            fixture = {
                'cheques': paid_by_cheques.id, 'cheque_matches': matches[:2], 'mixed': mixed.id, 'deposit_match': matches[2],
                'card_match': (on(receivable, mixed) | on(receivable, card.move_id)).ids,
            }
            payments, partner_id, journals = cheques | card, partner.id, sales | receiving | bank
            endpoint_id = self.subscribed_endpoint(env, tag)
            cursor.commit()
        try:
            yield fixture
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                self.restore_outbox(env, endpoint_id, outbox)
                payments, deposits = payments.with_env(env), deposits.with_env(env)
                entries = env['account.move'].search([('journal_id', 'in', journals.ids)])
                (entries.line_ids.matched_debit_ids | entries.line_ids.matched_credit_ids).unlink()
                Model.write(deposits, {'state': 'draft', 'move_id': False})
                Model.write(entries.line_ids, {'check_deposit_id': False})
                Model.unlink(payments)
                Model.unlink(deposits)
                Model.unlink(entries.with_context(force_delete=True))
                journals = journals.with_env(env)
                journals.write({'bank_account_id': False})
                self.remove_journals(journals)
                bank_account.with_env(env).unlink()
                env['res.partner'].browse(partner_id).unlink()
                accounts.with_env(env).unlink()
                Model.unlink(env['liwan.finance.audit.event'].search([
                    '|', '&', ('res_model', '=', 'account.payment'), ('res_id', 'in', payments.ids),
                    '&', ('res_model', '=', 'account.check.deposit'), ('res_id', 'in', deposits.ids),
                ]))
                env['liwan.finance.settings'].browse(settings.id).module_cheques = section
                cursor.commit()

    def stored_events(self, env):
        return env['liwan.integration.event'].search([('company_id', '=', env.company.id), ('event_type', '=', EVENT_TYPE)])

    def assertOneEvent(self, move_id):  # noqa: N802
        """One event and one announcement of the invoice are committed."""
        with self.registry.cursor() as fresh:
            env = self._env(fresh)
            self.assertEqual(len(self.stored_events(env)), 1)
            self.assertEqual(env[ANNOUNCEMENT].search_count([('move_id', '=', move_id)]), 1)

    def test_a_loser_with_an_older_snapshot_fails_to_serialize_and_its_retry_emits_nothing(self):
        with self.unannounced_invoice() as move_id:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first)['account.move'].browse(move_id)
                loser = self._env(second)['account.move'].browse(move_id)
                self.assertFalse(loser.liwan_paid_announced_at)  # opens the loser's snapshot
                winner._liwan_announce_paid()
                first.commit()
                with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                    loser._liwan_announce_paid()
                second.rollback()
            self.assertOneEvent(move_id)
            with self.registry.cursor() as retry:
                self._env(retry)['account.move'].browse(move_id)._liwan_announce_paid()
                retry.commit()
            self.assertOneEvent(move_id)

    def test_the_other_transaction_emits_once_when_the_first_claim_is_rolled_back(self):
        with self.unannounced_invoice() as move_id:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                abandoned = self._env(first)['account.move'].browse(move_id)
                other = self._env(second)['account.move'].browse(move_id)
                self.assertFalse(other.liwan_paid_announced_at)  # opens the other snapshot
                abandoned._liwan_announce_paid()
                first.rollback()
                other._liwan_announce_paid()
                second.commit()
            self.assertOneEvent(move_id)

    def assertRaceAnnouncedOnce(self, invoice_id, first_match, second_match):  # noqa: N802
        """Both matches start from the same snapshot, in which the other one did not happen. The first commits and
        announces nothing; the second must not overlook it: it fails to serialize and its retry announces the invoice."""
        with self.registry.cursor() as first, self.registry.cursor() as second:
            winner = self._env(first)['account.move.line'].browse(first_match)
            loser = self._env(second)['account.move.line'].browse(second_match)
            self.assertFalse(self._env(second)['account.move'].browse(invoice_id).liwan_paid_announced_at)  # opens the snapshot
            winner.reconcile()
            self.assertFalse(self.stored_events(winner.env))
            first.commit()
            with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                loser.reconcile()
            second.rollback()
            loser = self._env(second)['account.move.line'].browse(second_match)
            loser.reconcile()
            second.commit()
        self.assertOneEvent(invoice_id)
        with self.registry.cursor() as fresh:
            self.assertTrue(self._env(fresh)['account.move'].browse(invoice_id).liwan_paid_announced_at)

    def test_two_cheques_clearing_at_once_announce_the_invoice(self):
        with self.invoices_awaiting_a_cheque() as fixture:
            self.assertRaceAnnouncedOnce(fixture['cheques'], *fixture['cheque_matches'])

    def test_the_last_payment_and_a_clearing_deposit_at_once_announce_the_invoice(self):
        with self.invoices_awaiting_a_cheque() as fixture:
            self.assertRaceAnnouncedOnce(fixture['mixed'], fixture['card_match'], fixture['deposit_match'])

    def test_a_clearing_deposit_and_the_last_payment_at_once_announce_the_invoice(self):
        with self.invoices_awaiting_a_cheque() as fixture:
            self.assertRaceAnnouncedOnce(fixture['mixed'], fixture['deposit_match'], fixture['card_match'])
