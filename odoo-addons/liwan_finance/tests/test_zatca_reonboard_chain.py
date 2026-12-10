# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The ZATCA invoice chain of a journal survives a second onboarding.

Stock restarts the chain sequence of an onboarded journal at 1 and finds the chain head by the highest chain index
(``l10n_sa_edi/models/account_journal.py:395-445``). The guard that refuses to send an invoice while its predecessor
is unanswered (``l10n_sa_edi/models/account_edi_format.py:308-311``) relies on that head, so the chain must go on
after the new certificate: no index is used twice on the journal and an unanswered invoice blocks the next one.
"""
from collections import Counter

from odoo.tests import tagged

from .zatca_common import LiwanZatcaCase, unreachable

CLEARANCE = 'invoices/clearance/single'
MODE = '/api/v1/finance/zatca/mode'


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaReonboardChain(LiwanZatcaCase):

    ANSWERED = 2

    def _sent(self):
        return self.zatca.endpoints().count(CLEARANCE)

    def _move(self, invoice):
        move = self.env['account.move'].browse(invoice['id'])
        move.invalidate_recordset(['l10n_sa_chain_index'])
        return move

    def _chain_indexes(self):
        """The chain index of every document of the journal that holds one, one entry per document."""
        moves = self.env['account.move'].search([('journal_id', '=', self.sale_journal.id), ('l10n_sa_chain_index', '!=', 0)])
        return moves.mapped('l10n_sa_chain_index')

    def _answer_invoices(self):
        """ZATCA answers the first invoices of the journal: they hold the indexes 1..ANSWERED."""
        for _position in range(self.ANSWERED):
            invoice = self.sale_invoice()
            self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self.assertEqual(sorted(self._chain_indexes()), list(range(1, self.ANSWERED + 1)))

    def _check_the_chain_after_reonboarding(self):
        """Post an invoice that gets no answer, then the next one: the chain must hold the second back, with fresh indexes."""
        answered = self._sent()
        unanswered = self.sale_invoice()
        self.zatca.answers[CLEARANCE] = unreachable
        self.assertRefused(self.submit(unanswered), 502, 'zatca_unavailable')
        # Fixture check: the timeout keeps the invoice waiting for its answer, so ZATCA may have it.
        self.assertEqual(self._sent(), answered + 1)
        self.assertTrue(self._move(unanswered).l10n_sa_chain_index)
        self.assertEqual(self._move(unanswered).edi_document_ids.state, 'to_send')

        follower = self.sale_invoice()
        self.zatca.answers.clear()
        self.submit(follower)

        with self.subTest('the invoice behind an unanswered one is not sent'):
            self.assertEqual(self._sent(), answered + 1, 'the follower reached ZATCA while its predecessor is unanswered')
            self.assertFalse(self._move(follower).l10n_sa_chain_index)
            self.assertEqual(self._move(follower).edi_document_ids.state, 'to_send')
        with self.subTest('no chain index repeats on the journal'):
            indexes = self._chain_indexes()
            repeated = sorted(index for index, count in Counter(indexes).items() if count > 1)
            self.assertEqual(repeated, [], f'chain indexes of the journal after the re-onboarding: {sorted(indexes)}')

    def test_an_unanswered_invoice_blocks_the_next_after_the_certificate_ended(self):
        self.force_api_mode('prod')
        self.onboarded_journal()
        self._answer_invoices()
        self.expire_certificate()
        self.assertEqual(self.onboard().status_code, 200)
        self._check_the_chain_after_reonboarding()

    def test_an_unanswered_invoice_blocks_the_next_after_the_switch_to_production(self):
        holder = self.user_with(
            'zatca_chain_environment_holder', ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment'],
        )
        self.onboarded_journal()
        self._answer_invoices()
        self.login_as(holder.login)
        switched = self.api('POST', MODE, json={'mode': 'prod', 'confirmation': 'PRODUCTION', 'acknowledge_responsibility': True})
        self.assertEqual(switched.status_code, 200, switched.text)
        self.login_as('finance_manager')
        self.assertEqual(self.onboard().status_code, 200)
        self._check_the_chain_after_reonboarding()
