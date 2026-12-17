# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta
from unittest.mock import patch

from odoo import SUPERUSER_ID, Command, api
from odoo.models import Model
from odoo.service import model as service_model
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models import fx_basis, fx_revaluation

DAY = date(2024, 3, 31)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceFxRace(TransactionCase):
    """Use committed rows in the scratch DB. A stale reader must retry before it can settle."""

    def session(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [self.env.ref('base.main_company').id]})

    def fixture(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'))
        with self.registry.cursor() as cursor:
            env = self.session(cursor)
            company, eur = env.company, env.ref('base.EUR')
            settings = env['liwan.finance.settings']._liwan_row(company)
            old = eur.active, settings.fx_reversal
            settings.fx_reversal = 'none'
            eur.active = True
            rate = env['res.currency.rate'].create({
                'company_id': company.id, 'currency_id': eur.id, 'name': DAY, 'rate': 1 / 4,
            })
            partner = company.partner_id
            account = partner.property_account_receivable_id
            journal = company.currency_exchange_journal_id
            moves = env['account.move'].create([{
                'journal_id': journal.id, 'date': day,
                'line_ids': [Command.create({
                    'account_id': account.id, 'partner_id': partner.id, 'date_maturity': day,
                    'currency_id': eur.id, 'amount_currency': amount, 'balance': balance,
                }), Command.create({'account_id': company.income_currency_exchange_account_id.id, 'balance': -balance})],
            } for day, amount, balance in [(DAY, 100, 375), (DAY + timedelta(days=3), -100, -375)]])
            moves.action_post()
            items = moves.line_ids.filtered(lambda item: item.account_id == account)
            saved = items.ids, rate.id, old
            cursor.commit()
            return saved

    def cleanup(self, ids, rate_id, old):
        with self.registry.cursor() as cursor:
            env = self.session(cursor)
            with fx_revaluation.operation(env):
                items = env['account.move.line'].browse(ids)
                runs = env[fx_revaluation.FX].search([('line_ids.item_id', 'in', ids)])
                moves = items.move_id | env['account.move'].search([('liwan_fx_revaluation_id', 'in', runs.ids)])
                events = env['liwan.finance.audit.event'].search([
                    ('res_model', '=', fx_revaluation.FX), ('res_id', 'in', runs.ids),
                ])
                Model.unlink(events)
                moves.line_ids.remove_move_reconcile()
                runs.write({'move_id': False, 'reversal_move_id': False})
                (moves - items.move_id).with_context(force_delete=True).unlink()
                runs.line_ids.unlink()
                runs.unlink()
                items.move_id.with_context(force_delete=True).unlink()
                env['res.currency.rate'].browse(rate_id).unlink()
                env.ref('base.EUR').active = old[0]
                env['liwan.finance.settings']._liwan_row(env.company).fx_reversal = old[1]
            cursor.commit()

    def test_run_fences_reconcile_and_other_run(self):
        ids, rate_id, old = self.fixture()
        try:
            with patch.object(fx_revaluation, 'can_manage', return_value=True), self.registry.cursor() as loser:
                reader = self.session(loser)
                self.assertFalse(reader['account.move.line'].browse(ids[0]).reconciled)
                digest = fx_basis.preview(reader.company, DAY)['basis_digest']
                with self.registry.cursor() as winner:
                    writer = self.session(winner)
                    run = writer[fx_revaluation.FX]._liwan_run(writer.company, DAY, digest)
                    with self.assertRaises(LiwanAccessRule), loser.savepoint():
                        reader[fx_revaluation.FX]._liwan_run(reader.company, DAY, digest)
                    winner.commit()
                service_model.retrying(lambda: reader['account.move.line'].browse(ids).reconcile(), env=reader)
                fx = reader['account.move.line'].search([('liwan_fx_line_id.run_id', '=', run.id)])
                self.assertEqual(len(fx), 2)
                self.assertEqual(sum(fx.mapped('balance')), 0)
                loser.rollback()
        finally:
            self.cleanup(ids, rate_id, old)
