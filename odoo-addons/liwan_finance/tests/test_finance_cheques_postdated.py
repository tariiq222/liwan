# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, DEPOSITS, MATURE, SETTINGS, ChequeCase
from .common import MANAGER_PASSWORD


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceChequesPostdated(ChequeCase):

    def test_postdating_and_module_disable_are_refused_until_settlement(self):
        self.settings.cheques_postdated = 'off'
        self.assertRefused(self.api('POST', CHEQUES, json=self.cheque_body(maturity_date=MATURE)), 422, 'postdated_cheques_disabled', 'maturity_date')
        self.settings.cheques_postdated = 'on'
        self.assertRefused(self.api('POST', CHEQUES, json=self.cheque_body(maturity_date=DAY)), 422, 'invalid', 'maturity_date')
        cheque = self.cheque(maturity_date=MATURE)
        self.assertEqual(cheque['date'], DAY)
        settings = self.answer('GET', SETTINGS)
        self.assertRefused(self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'cheques_postdated': 'off'}),
                           422, 'postdated_cheques_open', 'cheques_postdated')
        patch = {'revision': settings['revision'], 'modules': {'cheques': False}}
        self.assertRefused(self.api('PATCH', SETTINGS, json=patch), 422, 'cheques_unsettled', 'modules.cheques')
        self.return_cheque(cheque)
        stored = self.answer('PATCH', SETTINGS, patch)
        self.assertEqual(stored['cheques_postdated'], 'off')
        self.assertFalse(stored['modules']['cheques'])
        self.assertRefused(self.api('PATCH', SETTINGS, json={'revision': stored['revision'], 'cheques_postdated': 'on'}),
                           422, 'module_disabled', 'cheques_postdated')
        presets = self.answer('GET', f'{SETTINGS}/presets')
        for row in presets['items']:
            self.assertEqual(row['values']['cheques_postdated'], 'off' if row['key'] == 'services' else 'on')

    def test_eligible_excludes_immature_cheques_and_native_get_all_skips_other_payments(self):
        mature = self.cheque()
        immature = self.cheque(maturity_date=MATURE)
        bounced = self.cheque()
        self.return_cheque(bounced)
        manual = self.answer('POST', '/api/v1/finance/payments/standalone', {
            'payment_type': 'inbound', 'partner_id': self.partner.id, 'payment_date': DAY, 'amount': 100, 'journal_id': self.receiving.id,
        }, status=201)
        query = f'{DEPOSITS}/eligible?journal_id={self.receiving.id}&deposit_date={DAY}'
        self.assertEqual([row['id'] for row in self.answer('GET', query)['items']], [mature['id']])
        draft = self.deposit()
        batch = self.env['account.check.deposit'].browse(draft['id'])
        path = f'{DEPOSITS}/{batch.id}'
        self.assertRefused(self.api('PATCH', path, json={'cheque_ids': [immature['id']]}), 422, 'cheque_not_mature')
        batch.with_user(self.manager).with_company(self.company).get_all_checks()
        self.assertEqual(batch.check_payment_ids.move_id.origin_payment_id.ids, [mature['id']])
        self.assertNotIn(manual['id'], batch.check_payment_ids.move_id.origin_payment_id.ids)
        self.assertNotIn(bounced['id'], batch.check_payment_ids.move_id.origin_payment_id.ids)
        planned = self.answer('PATCH', path, {'deposit_date': MATURE, 'cheque_ids': [immature['id']]})
        self.assertEqual([row['id'] for row in planned['cheques']], [immature['id']])
        self.assertEqual(self.answer('POST', f'{path}/validate', {})['state'], 'done')

    def test_draft_postdated_cheque_and_uncleared_deposit_block_the_switches(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        draft = self.cheque(maturity_date=MATURE)
        self.assertEqual(draft['cheque_status'], 'draft')
        settings = self.answer('GET', SETTINGS)
        self.assertRefused(self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'cheques_postdated': 'off'}),
                           422, 'postdated_cheques_open', 'cheques_postdated')
        self.assertRefused(self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'modules': {'cheques': False}}),
                           422, 'cheques_unsettled', 'modules.cheques')
        self.answer('POST', f'{CHEQUES}/{draft["id"]}/cancel', {})
        self.settings.payment_posting_mode = 'immediate'
        batch = self.deposit(self.cheque())
        path = f'{DEPOSITS}/{batch["id"]}'
        self.assertEqual(self.answer('POST', f'{path}/validate', {})['state'], 'done')
        settings = self.answer('GET', SETTINGS)
        self.assertRefused(self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'modules': {'cheques': False}}),
                           422, 'cheques_unsettled', 'modules.cheques')
        counterpart = self.env['account.check.deposit'].browse(batch['id'])._liwan_deposit_counterpart()
        matching = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': counterpart.account_id.id, 'credit': 100, 'name': 'bank match'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': 100, 'name': 'bank match'}),
            ],
        })
        matching.action_post()
        (counterpart | matching.line_ids.filtered(lambda line: line.account_id == counterpart.account_id)).reconcile()
        stored = self.answer('PATCH', SETTINGS, {'revision': settings['revision'], 'modules': {'cheques': False}})
        self.assertFalse(stored['modules']['cheques'])
        self.assertEqual(stored['cheques_postdated'], 'off')

    def test_branch_presets_keep_postdated_when_policy_is_read_only(self):
        branch = self.env['res.company'].create({'name': 'Postdated preset branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.link(branch.id)]
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'company_id': branch.id,
            'role_id': self.env.ref('liwan_finance.role_finance_manager').id,
        })
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        switched = self.api('POST', '/api/v1/me/company', {'company_id': branch.id})
        self.assertEqual(switched.status_code, 200, switched.text)
        presets = self.answer('GET', f'{SETTINGS}/presets')
        for row in presets['items']:
            self.assertNotIn('policy', row['values'])
            self.assertEqual(row['values']['modules'], {'cheques': row['key'] != 'services', 'multi_currency': True})
            self.assertEqual(row['values']['cheques_postdated'], 'off' if row['key'] == 'services' else 'on')
