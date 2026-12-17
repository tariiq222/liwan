# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, SETTINGS, ChequeCase
from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import PASSWORD, PAYMENTS


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceChequePrintingAndApproval(ChequeCase):

    def test_printed_number_cannot_be_replaced_and_pdf_never_marks_printing(self):
        cheque = self.cheque('outbound')
        path = f'{CHEQUES}/{cheque["id"]}'
        self.assertRefused(self.api('GET', f'{path}/pdf'), 422, 'cheque_number_missing')
        self.assertEqual(self.answer('POST', f'{path}/mark-printed', {'check_number': '000170'})['cheque_number'], '000170')
        self.assertRefused(self.api('POST', f'{path}/mark-printed', json={'check_number': '000171'}), 422, 'invalid', 'check_number')
        another = self.cheque('outbound', cheque_number='000171')
        report_path = f'{CHEQUES}/{another["id"]}/pdf'
        report_class = type(self.env['ir.actions.report'])
        with patch.object(report_class, '_render_qweb_pdf', return_value=(b'%PDF-cheque-test', 'pdf')):
            for lang in ('ar', 'en'):
                result = self.api('GET', f'{report_path}?lang={lang}')
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.content, b'%PDF-cheque-test')
        self.assertFalse(self.env['account.payment'].browse(another['id']).is_sent)
        with patch.object(report_class, '_render_qweb_pdf', side_effect=OSError('test renderer failure')):
            self.assertRefused(self.api('GET', f'{report_path}?lang=ar'), 503, 'pdf_unavailable')
        html = self.env['ir.actions.report'].with_context(liwan_report_lang='ar')._render_qweb_html(
            'liwan_finance.action_report_cheque_voucher', [another['id']],
        )[0]
        self.assertIn('سند دفع بشيك'.encode(), html)
        self.assertIn(b'dir="rtl"', html)

    def test_draft_invoice_intent_and_sequence_post_once(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        self.bank.check_manual_sequencing = True
        invoice = self.invoice_without_vat(move_type='in_invoice')
        sequence = self.bank.check_sequence_id
        before = sequence.number_next_actual
        result = self.invoice_cheque(invoice, self.bank)
        self.assertEqual(result['cheque_status'], 'draft')
        self.assertEqual(len(result['intended_allocations']), 1)
        self.assertEqual(sequence.number_next_actual, before)
        self.assertEqual(invoice.amount_residual, 100)
        result = self.post_cheque(result)
        sequence.invalidate_recordset(['number_next_actual'])
        self.assertEqual(sequence.number_next_actual, before + 1)
        self.assertEqual(result['cheque_status'], 'issued')
        self.assertEqual(result['intended_allocations'], [])
        self.assertEqual(invoice.amount_residual, 0)

    def test_three_actor_payment_policy_freezes_both_kinds_before_numbering(self):
        process = '/api/v1/finance/approval-processes/payment'
        self.bank.check_manual_sequencing = True
        sequence = self.bank.check_sequence_id
        start = sequence.number_next_actual
        manage = ('finance.invoices.read', 'finance.payments.read', 'finance.payments.manage')
        reviewer = self.user_with('cheque_reviewer', ('finance.payments.read', 'finance.approvals.review'))
        poster = self.user_with('cheque_poster', (*manage, 'finance.payments.post'))
        settings = self.answer('PATCH', SETTINGS, {'revision': self.settings.revision, 'modules': {'approvals': True},
                                                   'payment_posting_mode': 'draft_then_post'})
        self.answer('POST', f'{process}/default', {'revision': settings['revision']}, status=201)
        self.answer('PATCH', SETTINGS, {'revision': self.answer('GET', SETTINGS)['revision'], 'policy': {
            'payment': {'approval': 'always', 'segregation': 'create_approve_post'},
        }})
        invoice = self.invoice_without_vat(move_type='in_invoice')
        for index, draft in enumerate((self.invoice_cheque(invoice, self.bank), self.cheque('outbound'))):
            with self.subTest(invoice_linked=index == 0):
                approval = f'{PAYMENTS}/{draft["id"]}/approval'
                path = f'{CHEQUES}/{draft["id"]}'
                self.authenticate(poster.login, PASSWORD)
                self.assertRefused(self.api('POST', f'{path}/post', json={}), 422, 'approval_required')
                self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
                pending = self.answer('POST', f'{approval}/submit', {'document_revision': draft['approval']['document_revision']}, status=201)
                self.assertRefused(self.api('PATCH', path, json={'cheque_bank_name': 'Frozen bank'}), 422, 'approval_frozen')
                self.authenticate(reviewer.login, PASSWORD)
                decision = {key: pending['approval'][key] for key in ('request_id', 'revision')}
                self.answer('POST', f'{approval}/approve', decision)
                sequence.invalidate_recordset(['number_next_actual'])
                self.assertEqual(sequence.number_next_actual, start + index)
                self.authenticate(poster.login, PASSWORD)
                self.assertEqual(self.post_cheque(draft)['cheque_status'], 'issued')
                self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)

    def test_draft_incoming_and_bounced_cheques_cannot_be_printed(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        draft = self.cheque('outbound', cheque_number='00091')
        path = f'{CHEQUES}/{draft["id"]}'
        self.assertRefused(self.api('GET', f'{path}/pdf'), 422, 'invalid_state')
        self.assertRefused(self.api('POST', f'{path}/mark-printed', json={'check_number': '00091'}), 422, 'invalid_state')
        self.settings.payment_posting_mode = 'immediate'
        incoming = self.cheque()
        incoming_path = f'{CHEQUES}/{incoming["id"]}'
        self.assertRefused(self.api('GET', f'{incoming_path}/pdf'), 422, 'invalid_state')
        self.assertRefused(self.api('POST', f'{incoming_path}/mark-printed', json={'check_number': '00092'}), 422, 'invalid_state')
        outgoing = self.cheque('outbound', cheque_number='00093')
        outgoing_path = f'{CHEQUES}/{outgoing["id"]}'
        self.assertEqual(self.answer('POST', f'{outgoing_path}/mark-printed', {})['is_sent'], True)
        self.assertEqual(self.return_cheque(outgoing)['cheque_status'], 'bounced')
        self.assertRefused(self.api('GET', f'{outgoing_path}/pdf'), 422, 'cheque_bounced')
        self.assertRefused(self.api('POST', f'{outgoing_path}/mark-printed', json={}), 422, 'cheque_bounced')

    def test_manage_and_post_capabilities_split_cheque_actions(self):
        incoming = self.cheque()
        outgoing = self.cheque('outbound', cheque_number='00061')
        self.settings.payment_posting_mode = 'draft_then_post'
        draft = self.cheque('outbound', cheque_number='00062')
        manager = self.user_with('cheque_manage_only', (
            'finance.invoices.read', 'finance.payments.read', 'finance.payments.manage'))
        poster = self.user_with('cheque_poster', (
            'finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post'))
        self.authenticate(manager.login, PASSWORD)
        created = self.answer('POST', CHEQUES, self.cheque_body('outbound', cheque_number='00063'), status=201)
        self.assertEqual(created['cheque_status'], 'draft')
        self.assertEqual(self.answer('PATCH', f'{CHEQUES}/{draft["id"]}', {'cheque_bank_name': 'Edited bank'})['cheque_bank_name'], 'Edited bank')
        self.assertTrue(self.answer('POST', f'{CHEQUES}/{outgoing["id"]}/mark-printed', {'check_number': '00061'})['is_sent'])
        self.assertRefused(self.api('POST', f'{CHEQUES}/{draft["id"]}/post', json={}), 403, 'forbidden')
        self.assertRefused(self.api('POST', f'{CHEQUES}/{incoming["id"]}/bounce', json={'bounce_date': DAY, 'reason': 'Returned'}),
                           403, 'forbidden')
        self.assertRefused(self.api('POST', f'{CHEQUES}/{outgoing["id"]}/cancel', json={}), 403, 'forbidden')
        self.assertEqual(self.answer('POST', f'{CHEQUES}/{created["id"]}/cancel', {})['cheque_status'], 'canceled')
        self.authenticate(poster.login, PASSWORD)
        self.assertEqual(self.answer('POST', f'{CHEQUES}/{created["id"]}/reset-to-draft', {})['cheque_status'], 'draft')
        self.assertEqual(self.answer('POST', f'{CHEQUES}/{created["id"]}/post', {})['cheque_status'], 'issued')
        bounced = self.api('POST', f'{CHEQUES}/{incoming["id"]}/bounce', json={'bounce_date': DAY, 'reason': 'Returned'})
        self.assertEqual((bounced.status_code, bounced.json()['cheque_status']), (200, 'bounced'), bounced.text)

    def test_payment_approval_routes_gate_cheques_on_module_and_hide_foreign_ids(self):
        self.settings.write({'module_approvals': True, 'payment_posting_mode': 'draft_then_post'})
        draft = self.cheque('outbound', cheque_number='00081')
        foreign_company = self.other_company
        self.env['liwan.finance.settings']._liwan_ensure(foreign_company).module_cheques = True
        self.other_bank.set_bank_account('2931611999')
        foreign_cheque = self.env['account.payment'].with_company(foreign_company).create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'amount': 100, 'date': DAY,
            'journal_id': self.other_bank.id, 'partner_id': self.vendor.id,
            'payment_method_line_id': self.other_bank.outbound_payment_method_line_ids.filtered(lambda line: line.code == 'check_printing')[:1].id,
            'check_number': '00082',
        })
        actor = self.user_with('cheque_approval_gate', (
            'finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.approvals.review',
        ))
        self.authenticate(actor.login, PASSWORD)
        self.settings.module_cheques = False
        routes = (
            ('GET', '', None),
            ('POST', '/submit', {'document_revision': draft['approval']['document_revision']}),
            ('POST', '/approve', {'request_id': 1, 'revision': 1}),
            ('POST', '/reject', {'request_id': 1, 'revision': 1, 'comment': 'no'}),
            ('POST', '/withdraw', {'request_id': 1, 'revision': 1, 'reason': 'no'}),
        )
        for method, suffix, payload in routes:
            with self.subTest(target='disabled_cheque', method=method, suffix=suffix):
                result = self.api(method, f'{PAYMENTS}/{draft["id"]}/approval{suffix}', json=payload)
                self.assertRefused(result, 403, 'module_disabled')
                self.assertEqual(result.json().get('details'), {'module': 'cheques'})
            for hidden_id in (999999, foreign_cheque.id):
                with self.subTest(target=hidden_id, method=method, suffix=suffix):
                    result = self.api(method, f'{PAYMENTS}/{hidden_id}/approval{suffix}', json=payload)
                    self.assertRefused(result, 404, 'not_found')
