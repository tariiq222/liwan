# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Race the real model actions in separate transactions, not two wrappers around HttpCase's TestCursor."""
from contextlib import contextmanager
from uuid import uuid4

from odoo import SUPERUSER_ID, Command, api
from odoo.models import Model
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models import approval_control as control


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceApprovalRaces(TransactionCase):
    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.ref('base.main_company').ids})

    @contextmanager
    def drafts(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            accounts = env['account.account'].create([
                {'code': str(800000 + int(tag[:6], 16) * 10 + i), 'name': f'Approval {tag} {kind}',
                 'account_type': kind, 'reconcile': kind == 'asset_current', 'company_ids': [Command.set(env.company.ids)]}
                for i, kind in enumerate(('income', 'asset_current', 'asset_cash', 'asset_cash'))
            ])
            journals = env['account.journal'].create([
                {'company_id': env.company.id, 'name': f'{prefix} {tag}', 'code': prefix + tag[:4], 'type': kind,
                 'default_account_id': account.id}
                for prefix, kind, account in (('G', 'general', accounts[0]), ('B', 'bank', accounts[2]), ('C', 'cash', accounts[3]))
            ])
            move = env['account.move'].create({
                'date': '2026-01-01', 'journal_id': journals[0].id,
                'line_ids': [Command.create({'account_id': accounts[0].id, 'credit': 1}),
                             Command.create({'account_id': accounts[1].id, 'debit': 1})],
            })
            legs = env['account.payment'].create([
                {'payment_type': flow, 'journal_id': journal.id, 'destination_account_id': accounts[1].id,
                 'amount': 1, 'date': '2026-01-01'}
                for flow, journal in zip(('outbound', 'inbound'), journals[1:])
            ])
            legs[0]._liwan_pair(legs[1])
            cursor.commit()
        try:
            yield move.id, legs.ids
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                payments = env['account.payment'].browse(legs.ids)
                entries = env['account.move'].browse(move.id) | payments.move_id
                (entries.line_ids.matched_debit_ids | entries.line_ids.matched_credit_ids).unlink()
                Model.unlink(payments)
                Model.unlink(entries.with_context(force_delete=True))
                env['account.journal'].browse(journals.ids).unlink()
                env['account.account'].browse(accounts.ids).unlink()
                cursor.commit()

    def assertConflict(self, operation):
        with self.assertRaises(LiwanAccessRule) as caught:
            operation()
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))

    def test_winner_posts_once_loser_cannot_post_or_edit_the_locked_draft(self):
        with self.drafts() as (move_id, _legs):
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first)['account.move'].browse(move_id)
                loser = self._env(second)['account.move'].browse(move_id)
                self.assertEqual(loser.state, 'draft')
                control.lock_documents(winner)
                self.assertConflict(loser.action_post)
                self.assertConflict(lambda: loser.line_ids[0].write({'name': 'Late change'}))
                second.rollback()
                winner.action_post()
                number = winner.name
                first.commit()
            with self.registry.cursor() as fresh:
                posted = self._env(fresh)['account.move'].browse(move_id)
                self.assertEqual((posted.state, posted.name), ('posted', number))
                self.assertNotIn('Late change', posted.line_ids.mapped('name'))

    def test_opposite_legs_and_policy_writes_serialize_with_the_first_transfer(self):
        with self.drafts() as (_move_id, leg_ids):
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first)['account.payment'].browse(leg_ids)
                loser = self._env(second)['account.payment'].browse(leg_ids[::-1])
                self.assertEqual(loser.mapped('state'), ['draft', 'draft'])
                control.lock_documents(winner[0])
                self.assertConflict(loser.action_post)
                self.assertConflict(lambda: control.lock_policies(loser.company_id))
                second.rollback()
                winner.action_post()
                first.commit()
            with self.registry.cursor() as fresh:
                posted = self._env(fresh)['account.payment'].browse(leg_ids)
                self.assertEqual(len(posted.move_id), 2)
                self.assertEqual(posted.move_id.mapped('state'), ['posted', 'posted'])
                self.assertEqual(len(posted.move_id.line_ids.matched_debit_ids), 1)
