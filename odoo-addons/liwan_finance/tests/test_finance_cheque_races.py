# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Race cheque bounce, deposit validate/delete, and cheque printing across separate DB transactions."""
from contextlib import contextmanager
from datetime import date
from uuid import uuid4

from psycopg2.errors import SerializationFailure
from psycopg2.extensions import (
    ISOLATION_LEVEL_READ_COMMITTED,
    ISOLATION_LEVEL_REPEATABLE_READ,
)

from odoo import SUPERUSER_ID, Command, api
from odoo.models import Model
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models import approval_control as control
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused

DAY = date(2026, 10, 19)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceChequeRaces(TransactionCase):
    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.ref('base.main_company').ids})

    @contextmanager
    def _read_committed_cursor(self):
        with self.registry.cursor() as cursor:
            cursor.connection.set_isolation_level(ISOLATION_LEVEL_READ_COMMITTED)
            try:
                yield cursor
            finally:
                cursor.rollback()
                cursor.connection.set_isolation_level(ISOLATION_LEVEL_REPEATABLE_READ)

    @contextmanager
    def fixtures(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        base_code = 810000 + (int(tag[:5], 16) % 8000) * 10
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            company = env.company
            settings = env['liwan.finance.settings']._liwan_ensure(company)
            previous_cheques = settings.module_cheques
            if not previous_cheques:
                settings.module_cheques = True
            accounts = env['account.account'].create([
                {'code': str(base_code + i), 'name': f'ChequeRace {tag} {label}',
                 'account_type': kind, 'reconcile': reconcile, 'company_ids': [Command.set(company.ids)]}
                for i, (label, kind, reconcile) in enumerate((
                    ('rcv_cash', 'asset_cash', False),
                    ('rcv_transit', 'asset_current', True),
                    ('bnk_cash', 'asset_cash', False),
                    ('bnk_in', 'asset_current', True),
                    ('bnk_out', 'asset_current', True),
                ))
            ])
            receiving = env['account.journal'].create({
                'company_id': company.id, 'name': f'CRCV {tag}', 'code': f'R{tag[:4]}', 'type': 'bank',
                'default_account_id': accounts[0].id,
            })
            cheque_method(receiving, 'inbound').payment_account_id = accounts[1]
            bank = env['account.journal'].create({
                'company_id': company.id, 'name': f'CBNK {tag}', 'code': f'B{tag[:4]}', 'type': 'bank',
                'default_account_id': accounts[2].id,
            })
            bank.set_bank_account(f'99{int(tag[:6], 16):08d}')
            bank_account_id = bank.bank_account_id.id
            cheque_method(bank, 'inbound').payment_account_id = accounts[3]
            cheque_method(bank, 'outbound').payment_account_id = accounts[4]
            partner = env['res.partner'].create({'name': f'ChequeRace Partner {tag}', 'liwan_party': True})
            inbound = env['account.payment'].create({
                'liwan_is_cheque': True, 'payment_type': 'inbound', 'partner_type': 'customer',
                'partner_id': partner.id, 'amount': 100, 'date': DAY, 'journal_id': receiving.id,
                'payment_method_line_id': cheque_method(receiving, 'inbound').id,
                'liwan_cheque_number': f'IN-{tag[:6]}', 'liwan_cheque_bank_name': 'Race Bank',
            })
            inbound.action_post()
            outbound = env['account.payment'].create({
                'liwan_is_cheque': True, 'payment_type': 'outbound', 'partner_type': 'supplier',
                'partner_id': partner.id, 'amount': 50, 'date': DAY, 'journal_id': bank.id,
                'payment_method_line_id': cheque_method(bank, 'outbound').id,
            })
            outbound.action_post()
            deposit = env['account.check.deposit'].create({
                'company_id': company.id, 'deposit_date': DAY,
                'journal_id': receiving.id, 'bank_journal_id': bank.id,
            })
            deposit._liwan_edit_batch({}, inbound)
            ids = {
                'inbound_id': inbound.id,
                'outbound_id': outbound.id,
                'deposit_id': deposit.id,
                'receiving_id': receiving.id,
                'bank_id': bank.id,
                'bank_account_id': bank_account_id,
                'account_ids': accounts.ids,
                'partner_id': partner.id,
            }
            cursor.commit()
        try:
            yield ids
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                payments = env['account.payment'].browse([ids['inbound_id'], ids['outbound_id']]).exists()
                deposits = env['account.check.deposit'].browse([ids['deposit_id']]).exists()
                bounced = env['account.move'].search([('liwan_bounced_payment_id', 'in', [ids['inbound_id'], ids['outbound_id']])])
                entries = payments.move_id | deposits.move_id | bounced
                (entries.line_ids.matched_debit_ids | entries.line_ids.matched_credit_ids).unlink()
                if payments:
                    Model.write(payments, {'liwan_cheque_bounced_move_id': False})
                if bounced:
                    Model.write(bounced, {'liwan_bounced_payment_id': False})
                if deposits:
                    Model.write(deposits, {'state': 'draft', 'move_id': False})
                if entries.line_ids:
                    Model.write(entries.line_ids, {'check_deposit_id': False})
                if payments:
                    Model.unlink(payments)
                if deposits:
                    Model.unlink(deposits)
                if entries:
                    Model.unlink(entries.with_context(force_delete=True))
                journals = env['account.journal'].browse([ids['receiving_id'], ids['bank_id']]).exists()
                if journals:
                    journals.write({'bank_account_id': False})
                    journals.unlink()
                env['res.partner.bank'].browse([ids['bank_account_id']]).exists().unlink()
                env['account.account'].browse(ids['account_ids']).exists().unlink()
                env['res.partner'].browse([ids['partner_id']]).exists().unlink()
                audit_events = env['liwan.finance.audit.event'].search([
                    '|',
                    '&', ('res_model', '=', 'account.payment'), ('res_id', 'in', [ids['inbound_id'], ids['outbound_id']]),
                    '&', ('res_model', '=', 'account.check.deposit'), ('res_id', '=', ids['deposit_id']),
                ])
                if audit_events:
                    Model.unlink(audit_events)
                if not previous_cheques:
                    env['liwan.finance.settings']._liwan_ensure(env.company).module_cheques = False
                cursor.commit()

    def assertConflict(self, operation):
        with self.assertRaises(LiwanAccessRule) as caught:
            operation()
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))

    def test_simultaneous_bounce_produces_one_bounce_move_and_refuses_stale_contender(self):
        with self.fixtures() as ids:
            with self.registry.cursor() as first, self.registry.cursor() as second, self._read_committed_cursor() as warm:
                winner = self._env(first)['account.payment'].browse(ids['inbound_id'])
                loser = self._env(second)['account.payment'].browse(ids['inbound_id'])
                warm_loser = self._env(warm)['account.payment'].browse(ids['inbound_id'])
                # Warm both contending cursors before first locks or commits.
                self.assertEqual(loser._liwan_cheque_status(), 'in_hand')
                self.assertEqual(warm_loser._liwan_cheque_status(), 'in_hand')
                self.assertFalse(warm_loser.liwan_cheque_bounced_move_id)
                # While first holds the lock, second gets 409 conflict.
                control.lock(winner)
                self.assertConflict(lambda: loser._liwan_bounce_cheque(DAY, 'Contender while locked'))
                second.rollback()
                # Re-read in REPEATABLE READ snapshot before first commits.
                loser = self._env(second)['account.payment'].browse(ids['inbound_id'])
                self.assertEqual(loser._liwan_cheque_status(), 'in_hand')
                winner._liwan_bounce_cheque(DAY, 'First bounce')
                first.commit()
                # Under REPEATABLE READ, second hits SerializationFailure (Odoo retries) and then refuses on fresh snapshot.
                with self.assertRaises(SerializationFailure):
                    loser._liwan_bounce_cheque(DAY, 'Stale repeatable read bounce')
                second.rollback()
                with self.assertRaises(PostingRefused) as retry_caught:
                    self._env(second)['account.payment'].browse(ids['inbound_id'])._liwan_bounce_cheque(DAY, 'Retry bounce')
                self.assertEqual(retry_caught.exception.code, 'cheque_bounced')
                second.rollback()
                # Under READ COMMITTED with warm ORM cache, lock()+invalidate_recordset() reloads and refuses duplicate bounce.
                with self.assertRaises(PostingRefused) as warm_caught:
                    warm_loser._liwan_bounce_cheque(DAY, 'Second bounce')
                self.assertEqual(warm_caught.exception.code, 'cheque_bounced')
            with self.registry.cursor() as fresh:
                env = self._env(fresh)
                cheque = env['account.payment'].browse(ids['inbound_id'])
                self.assertEqual(env['account.move'].search_count([('liwan_bounced_payment_id', '=', cheque.id)]), 1)
                self.assertEqual(cheque._liwan_cheque_status(), 'bounced')
                self.assertEqual(cheque.liwan_cheque_bounce_reason, 'First bounce')

    def test_simultaneous_deposit_validate_and_delete_cannot_delete_validated_deposit(self):
        with self.fixtures() as ids:
            with self.registry.cursor() as first, self.registry.cursor() as second, self._read_committed_cursor() as warm:
                winner = self._env(first)['account.check.deposit'].browse(ids['deposit_id'])
                loser = self._env(second)['account.check.deposit'].browse(ids['deposit_id'])
                warm_loser = self._env(warm)['account.check.deposit'].browse(ids['deposit_id'])
                self.assertEqual(loser.state, 'draft')
                self.assertEqual(warm_loser.state, 'draft')
                # While first holds batch locks, second delete gets 409 conflict.
                winner._liwan_lock_batch()
                self.assertConflict(loser.unlink)
                second.rollback()
                # Re-warm REPEATABLE READ snapshot before first validates and commits.
                loser = self._env(second)['account.check.deposit'].browse(ids['deposit_id'])
                self.assertEqual(loser.state, 'draft')
                winner.validate_deposit()
                first.commit()
                # Under REPEATABLE READ, second hits SerializationFailure and after rollback refuses delete.
                with self.assertRaises(SerializationFailure):
                    loser.unlink()
                second.rollback()
                with self.assertRaises(PostingRefused) as retry_caught:
                    self._env(second)['account.check.deposit'].browse(ids['deposit_id']).unlink()
                self.assertEqual(retry_caught.exception.code, 'invalid_state')
                second.rollback()
                # Under READ COMMITTED with warm ORM cache (draft), lock()+invalidate_recordset() refuses delete.
                with self.assertRaises(PostingRefused) as warm_caught:
                    warm_loser.unlink()
                self.assertEqual(warm_caught.exception.code, 'invalid_state')
            with self.registry.cursor() as fresh:
                env = self._env(fresh)
                deposit = env['account.check.deposit'].browse(ids['deposit_id'])
                self.assertTrue(deposit.exists())
                self.assertEqual(deposit.state, 'done')
                self.assertEqual(deposit.move_id.state, 'posted')
                self.assertEqual(env['account.payment'].browse(ids['inbound_id'])._liwan_cheque_status(), 'deposited')

    def test_bounce_rechecks_status_after_concurrent_deposit_validation_and_mark_printed_refuses_overwrite(self):
        with self.fixtures() as ids:
            with self.registry.cursor() as first, self._read_committed_cursor() as warm:
                deposit_first = self._env(first)['account.check.deposit'].browse(ids['deposit_id'])
                cheque_warm = self._env(warm)['account.payment'].browse(ids['inbound_id'])
                # Warm cache sees in_hand (draft deposit) before first validates deposit.
                self.assertEqual(cheque_warm._liwan_cheque_status(), 'in_hand')
                deposit_first.validate_deposit()
                first.commit()
                # Bounce locks+invalidates payment, deposit, moves, and lines BEFORE evaluating status,
                # so it detects the validated deposit and books the bounce on bank_journal_id.
                cheque_warm._liwan_bounce_cheque(DAY, 'Returned after deposit')
                warm.commit()
            with self.registry.cursor() as fresh:
                env = self._env(fresh)
                cheque = env['account.payment'].browse(ids['inbound_id'])
                deposit = env['account.check.deposit'].browse(ids['deposit_id'])
                self.assertEqual(cheque._liwan_cheque_status(), 'bounced')
                self.assertEqual(cheque.liwan_cheque_bounced_move_id.journal_id.id, ids['bank_id'])
                self.assertEqual(deposit.state, 'done')
                self.assertTrue(deposit.check_payment_ids)
            with self.registry.cursor() as first, self._read_committed_cursor() as warm:
                out_first = self._env(first)['account.payment'].browse(ids['outbound_id'])
                out_warm = self._env(warm)['account.payment'].browse(ids['outbound_id'])
                self.assertFalse(out_warm.check_number)
                out_first._liwan_mark_cheque_printed('000501')
                first.commit()
                with self.assertRaises(PostingRefused) as caught:
                    out_warm._liwan_mark_cheque_printed('000502')
                self.assertEqual((caught.exception.code, caught.exception.field), ('invalid', 'check_number'))
            with self.registry.cursor() as fresh:
                self.assertEqual(self._env(fresh)['account.payment'].browse(ids['outbound_id']).check_number, '000501')
