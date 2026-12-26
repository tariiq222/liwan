# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import zatca_test_documents
from .write_common import INVOICES, LiwanFinanceWriteCase


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaMapping(LiwanFinanceWriteCase):
    """The post refusal and the journal readiness helper are patched in; the mapping under
    test (``write_support.refusal``) is the real one. The real refusal is covered by
    ``TestFinanceZatcaRealModule``.
    """

    REFUSAL = 'Invalid invoice configuration:\n\n- The Journal (Customer Invoices) is not onboarded yet.'

    def _post(self, ready):
        draft = self.create_invoice()
        # The fixtures sell through journals without the format; the refusal is the one of a journal that sends ZATCA.
        self.env['account.move'].browse(draft['id']).journal_id.edi_format_ids = [
            Command.link(self.env.ref('l10n_sa_edi.edi_sa_zatca').id),
        ]
        journal = type(self.env['account.journal'])
        move = type(self.env['account.move'])

        def refuse(moves, *args, **kwargs):
            raise UserError(self.REFUSAL)

        with (
            zatca_test_documents(),
            patch.object(journal, '_l10n_sa_ready_to_submit_einvoices', lambda records: ready),
            patch.object(move, 'action_post', refuse),
        ):
            return draft, self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={})

    def test_a_post_refused_for_an_unonboarded_zatca_journal_is_422_zatca_not_onboarded(self):
        draft, result = self._post(ready=False)
        self.assertRefused(result, 422, 'zatca_not_onboarded')
        body = result.json()
        self.assertEqual(body['details'], {'detail': self.REFUSAL})
        self.assertEqual(self.env['account.move'].browse(draft['id']).state, 'draft')

    def test_the_same_refusal_with_an_onboarded_journal_stays_a_plain_invalid(self):
        _draft, result = self._post(ready=True)
        self.assertRefused(result, 422, 'invalid')
        self.assertEqual(result.json()['message'], self.REFUSAL)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceCreateRefusal(LiwanFinanceWriteCase):
    """A create Odoo rejects outside a locked period is a plain 422 ``invalid``, never a server error."""

    def test_a_create_odoo_rejects_in_an_open_period_is_422_invalid(self):
        refusal = UserError('The journal entry cannot be created.')
        with patch.object(type(self.env['account.move']), 'create', side_effect=refusal):
            result = self.api('POST', INVOICES, json=self.invoice_body())
        self.assertRefused(result, 422, 'invalid')
        self.assertEqual(result.json()['message'], str(refusal))
