# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The ZATCA invoice chain of a journal survives a second onboarding.

Stock restarts the chain sequence of an onboarded journal at 1 and finds the chain head by the highest chain index
(``l10n_sa_edi/models/account_journal.py:395-445``). The guard that refuses to send an invoice while its predecessor
is unanswered (``l10n_sa_edi/models/account_edi_format.py:308-311``) relies on that head, so the chain must go on
after the new certificate: no index is used twice on the journal and an unanswered invoice blocks the next one.
The invoice counter (ICV) and the previous-invoice hash (PIH) are read from the XML the gateway receives.
"""
import base64
import json
from collections import Counter

from lxml import etree

from odoo.tests import tagged

from .zatca_common import (
    ERROR,
    FakeZatca,
    LiwanZatcaCase,
    answer,
    reply,
    results,
    unreachable,
)

CLEARANCE = 'invoices/clearance/single'
MODE = '/api/v1/finance/zatca/mode'
STATUS = '/api/v1/finance/zatca/status'
# Stock's previous-invoice hash for a journal that has no submission hash (``account_edi_xml_ubl_21_zatca.py:192-196``).
INITIAL_PIH = 'NWZlY2ViNjZmZmM4NmYzOGQ5NTI3ODZjNmQ2OTZjNzljMmRiYzIzOWRkNGU5MWI0NjcyOWQ3M2EyN2ZiNTdlOQ=='
SIMULATION_PATH = '/e-invoicing/simulation/'
SANDBOX_PATH = '/e-invoicing/developer-portal/'


class ChainGateway(FakeZatca):
    """The fake gateway that also keeps the uuid, the ICV and the PIH of every invoice sent to the clearance endpoint.

    The simulation gateway is answered like the sandbox one; the stock URL table is the only difference between them here.
    """

    def __init__(self):
        super().__init__()
        self.sent = []

    def __call__(self, method, url, data=None, **kwargs):
        if url.endswith(CLEARANCE):
            self.sent.append(self._received(data))
        return super().__call__(method, url.replace(SIMULATION_PATH, SANDBOX_PATH), data=data, **kwargs)

    @staticmethod
    def _received(body):
        payload = json.loads(body)
        root = etree.fromstring(base64.b64decode(payload['invoice']))

        def reference(name):
            return root.xpath(f'//*[local-name()="AdditionalDocumentReference"][*[local-name()="ID"]="{name}"]')[0]

        return {
            'uuid': payload['uuid'],
            'icv': int(reference('ICV').xpath('*[local-name()="UUID"]')[0].text),
            'pih': reference('PIH').xpath('.//*[local-name()="EmbeddedDocumentBinaryObject"]')[0].text,
        }


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaReonboardChain(LiwanZatcaCase):

    ANSWERED = 2

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.environment_holder = cls.user_with(
            'zatca_chain_environment_holder', ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment'],
        )

    def setUp(self):
        super().setUp()
        self.zatca = ChainGateway()

    def _sent(self):
        return self.zatca.endpoints().count(CLEARANCE)

    def _move(self, invoice):
        move = self.env['account.move'].browse(invoice['id'])
        move.invalidate_recordset(['l10n_sa_chain_index'])
        return move

    def _chain_indexes(self, journal=None):
        """The chain index of every document of the journal that holds one, one entry per document."""
        journal = journal or self.sale_journal
        moves = self.env['account.move'].search([('journal_id', '=', journal.id), ('l10n_sa_chain_index', '!=', 0)])
        return moves.mapped('l10n_sa_chain_index')

    def _counter(self, journal=None):
        """The next chain index the journal hands out."""
        self.env.invalidate_all()
        return (journal or self.sale_journal).sudo().l10n_sa_chain_sequence_id.number_next_actual

    def assertChainContinues(self, journal=None, sent=None):  # noqa: N802
        """No chain index repeats on the journal, no ICV went to two documents, and the counter is above every number used."""
        journal = journal or self.sale_journal
        sent = self.zatca.sent if sent is None else sent
        indexes = self._chain_indexes(journal)
        repeated = sorted(index for index, count in Counter(indexes).items() if count > 1)
        self.assertEqual(repeated, [], f'chain indexes of the journal: {sorted(indexes)}')
        documents_by_icv = {}
        for entry in sent:
            documents_by_icv.setdefault(entry['icv'], set()).add(entry['uuid'])
        reused = sorted(icv for icv, documents in documents_by_icv.items() if len(documents) > 1)
        self.assertEqual(reused, [], 'an ICV reached ZATCA for two different documents')
        self.assertGreater(self._counter(journal), max([*indexes, *documents_by_icv], default=0))

    def _invoice_in(self, journal):
        body = self.invoice_body(partner_id=self.b2b_buyer.id, invoice_date=self.today())
        draft = self.create_invoice(body)
        self.env['account.move'].browse(draft['id']).write({'journal_id': journal.id})
        with self.zatca.patched():
            return self.post_invoice(draft['id'])

    def _accept(self, journal=None):
        invoice = self.sale_invoice() if journal is None else self._invoice_in(journal)
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        return invoice

    def _answer_invoices(self, journal=None, count=None):
        """ZATCA answers the first invoices of the journal: they hold the indexes 1..count."""
        for _position in range(count or self.ANSWERED):
            self._accept(journal)
        self.assertEqual(sorted(self._chain_indexes(journal)), list(range(1, (count or self.ANSWERED) + 1)))

    def _switch(self, mode, **extra):
        """The environment holder changes the environment and acknowledges the test documents the page shows."""
        confirmations = {'preprod': 'SIMULATION', 'prod': 'PRODUCTION'}
        self.login_as(self.environment_holder.login)
        test_documents = self.api('GET', STATUS).json()['test_documents']
        acknowledgement = {'acknowledge_test_documents': True, 'test_documents': test_documents} if test_documents else {}
        response = self.api('POST', MODE, json={'mode': mode, 'confirmation': confirmations[mode], **acknowledgement, **extra})
        self.assertEqual(response.status_code, 200, response.text)
        self.login_as('finance_manager')

    def _reonboard_after_expiry(self, journal=None):
        self.expire_certificate(journal)
        self.assertEqual(self.onboard(journal).status_code, 200)

    def _check_the_chain_after_reonboarding(self, expected_pih):
        """Post an invoice that gets no answer, then the next one: the chain must hold the second back, with fresh indexes."""
        answered = self._sent()
        sent_before = len(self.zatca.sent)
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
        with self.subTest('the XML carries the next ICV and the previous-invoice hash of the chain'):
            self.assertEqual(self.zatca.sent[sent_before]['icv'], self.ANSWERED + 1)
            self.assertEqual(self.zatca.sent[sent_before]['pih'], expected_pih)
        with self.subTest('the chain invariant holds'):
            self.assertChainContinues()

    def test_an_unanswered_invoice_blocks_the_next_after_the_certificate_ended(self):
        self.force_api_mode('prod')
        self.onboarded_journal()
        self._answer_invoices()
        last_accepted_hash = self.sale_journal.sudo().l10n_sa_latest_submission_hash
        self.assertTrue(last_accepted_hash)
        self.assertNotEqual(last_accepted_hash, INITIAL_PIH)
        self._reonboard_after_expiry()
        self._check_the_chain_after_reonboarding(last_accepted_hash)

    def test_an_unanswered_invoice_blocks_the_next_after_the_switch_to_production(self):
        self.onboarded_journal()
        self._answer_invoices()
        self._switch('prod', acknowledge_responsibility=True)
        # Stock clears the hash on an environment change: the chain of the new environment starts from the initial hash.
        self.assertFalse(self.sale_journal.sudo().l10n_sa_latest_submission_hash)
        self.assertEqual(self.onboard().status_code, 200)
        self._check_the_chain_after_reonboarding(INITIAL_PIH)

    def test_the_first_onboarding_starts_the_chain_at_one(self):
        self.onboarded_journal()
        self.assertEqual(self._counter(), 1)
        invoice = self._accept()
        self.assertEqual(self._move(invoice).l10n_sa_chain_index, 1)
        self.assertEqual((self.zatca.sent[0]['icv'], self.zatca.sent[0]['pih']), (1, INITIAL_PIH))
        self.assertChainContinues()

    def test_a_re_onboarding_without_invoices_keeps_the_counter(self):
        self.force_api_mode('prod')
        self.onboarded_journal()
        self.assertEqual(self._counter(), 1)
        self._reonboard_after_expiry()
        self.assertEqual(self._counter(), 1)
        self.assertEqual(self._move(self._accept()).l10n_sa_chain_index, 1)
        self.assertChainContinues()

    def test_a_re_onboarding_after_a_rejection_does_not_reuse_the_rejected_number(self):
        # The rejected invoice took the index 3 and gave it up, so the highest index is 2 but the counter is at 4.
        # Continuing from the highest index alone would hand out 3 again, a number ZATCA already received.
        self.force_api_mode('prod')
        self.onboarded_journal()
        self._answer_invoices()
        rejected = self.sale_invoice()
        self.zatca.answers[CLEARANCE] = answer(400, {'validationResults': results('ERROR', errors=[ERROR])})
        self.assertRefused(self.submit(rejected), 422, 'zatca_rejected')
        self.assertFalse(self._move(rejected).l10n_sa_chain_index)
        self.assertEqual(self._counter(), self.ANSWERED + 2)
        self.zatca.answers.clear()
        self._reonboard_after_expiry()
        self.assertEqual(self._counter(), self.ANSWERED + 2)
        fresh = self._accept()
        self.assertEqual(self._move(fresh).l10n_sa_chain_index, self.ANSWERED + 2)
        self.assertEqual(self.zatca.sent[-1]['icv'], self.ANSWERED + 2)
        self.assertChainContinues()

    def test_a_certificate_zatca_refused_is_replaced_and_the_released_document_takes_a_new_number(self):
        self.force_api_mode('prod')
        self.onboarded_journal()
        self._answer_invoices()
        refused = self.sale_invoice()
        self.zatca.answers[CLEARANCE] = lambda _body: reply(401, None, text='RAW-ZATCA-401-BODY')
        self.assertRefused(self.submit(refused), 422, 'zatca_unauthorized')
        self.assertEqual(self._move(refused).l10n_sa_chain_index, self.ANSWERED + 1)
        self.assertEqual(self.onboard().status_code, 200)
        self.assertFalse(self._move(refused).l10n_sa_chain_index)
        self.assertEqual(self._counter(), self.ANSWERED + 2)
        self.zatca.answers.clear()
        self.elapse_retry_spacing(refused)
        self.assertEqual(self.submit(refused).json()['state'], 'accepted')
        self.assertEqual(self._move(refused).l10n_sa_chain_index, self.ANSWERED + 2)
        self.assertChainContinues()

    def test_a_re_onboarding_lifts_a_counter_below_the_chain_head(self):
        """Covers a journal damaged before the fix: the old onboarding had reset its counter below the highest index in use."""
        self.force_api_mode('prod')
        self.onboarded_journal()
        self._answer_invoices()
        self.sale_journal.sudo().l10n_sa_chain_sequence_id.number_next = 1
        self.assertEqual(self._counter(), 1)
        self._reonboard_after_expiry()
        self.assertEqual(self._counter(), self.ANSWERED + 1)
        fresh = self._accept()
        self.assertEqual(self._move(fresh).l10n_sa_chain_index, self.ANSWERED + 1)
        self.assertEqual(self.zatca.sent[-1]['icv'], self.ANSWERED + 1)
        self.assertChainContinues()

    def test_two_re_onboardings_in_a_row_keep_the_counter(self):
        self.force_api_mode('prod')
        self.onboarded_journal()
        self._answer_invoices()
        for _round in range(2):
            self._reonboard_after_expiry()
            self.assertEqual(self._counter(), self.ANSWERED + 1)
        self.assertEqual(self._move(self._accept()).l10n_sa_chain_index, self.ANSWERED + 1)
        self.assertChainContinues()

    def test_each_journal_keeps_its_own_counter(self):
        self.force_api_mode('prod')
        second = self.env['account.journal'].create({
            'name': 'Sales ZATCA 2', 'code': 'SZ2', 'type': 'sale', 'company_id': self.company.id,
        })
        second.edi_format_ids = self.env.ref('l10n_sa_edi.edi_sa_zatca')
        self.onboarded_journal()
        self.assertEqual(self.onboard(second).status_code, 200)
        self._answer_invoices(self.sale_journal, 2)
        self._answer_invoices(second, 3)
        self.assertEqual((self._counter(self.sale_journal), self._counter(second)), (3, 4))
        self._reonboard_after_expiry(self.sale_journal)
        self.assertEqual((self._counter(self.sale_journal), self._counter(second)), (3, 4))
        self._reonboard_after_expiry(second)
        self.assertEqual((self._counter(self.sale_journal), self._counter(second)), (3, 4))
        for journal in (self.sale_journal, second):
            self._accept(journal)
            self.assertChainContinues(journal, sent=())
        self.assertEqual((self._counter(self.sale_journal), self._counter(second)), (4, 5))

    def test_a_failed_onboarding_leaves_the_counter_unchanged(self):
        self.force_api_mode('prod')
        self.onboarded_journal()
        self._answer_invoices()
        self.expire_certificate()
        self.zatca.answers['compliance'] = answer(400, {'errors': [{'code': 'Invalid-OTP', 'message': 'Invalid OTP'}]})
        self.assertRefused(self.onboard(), 422, 'zatca_rejected')
        self.assertEqual(self._counter(), self.ANSWERED + 1)
        self.assertEqual(sorted(self._chain_indexes()), [1, 2])
        self.zatca.answers.clear()
        self.assertEqual(self.onboard().status_code, 200)
        self.assertEqual(self._counter(), self.ANSWERED + 1)
        self.assertChainContinues()

    def test_an_unanswered_invoice_blocks_the_next_after_the_switch_to_simulation(self):
        self.onboarded_journal()
        self._answer_invoices()
        self._switch('preprod')
        self.assertFalse(self.sale_journal.sudo().l10n_sa_latest_submission_hash)
        self.assertEqual(self.onboard().status_code, 200)
        self._check_the_chain_after_reonboarding(INITIAL_PIH)
