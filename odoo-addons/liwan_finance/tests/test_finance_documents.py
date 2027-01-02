# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import (
    MANAGER_LOGIN,
    MANAGER_PASSWORD,
    OUTSIDER_LOGIN,
    OUTSIDER_PASSWORD,
    LiwanFinanceCase,
)
from odoo.addons.liwan_api.tests.common import set_probe_feature

INVOICES = '/api/v1/finance/invoices'
FAKE_PDF = b'%PDF-1.7 fake invoice'
READ_ONLY_LOGIN = 'finance_payments_only'
READ_ONLY_PASSWORD = 'finance_payments_only_pass_123'
INVOICES_ONLY_LOGIN = 'finance_invoices_only'
INVOICES_ONLY_PASSWORD = 'finance_invoices_only_pass_123'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoicePdf(LiwanFinanceCase):
    """The route hands the stock ``account.account_invoices`` report to ``_render_qweb_pdf``.

    wkhtmltopdf is not part of the test environment and Odoo renders HTML instead of a PDF under
    test, so most tests replace the renderer and pin what it is asked for; the last ones render the
    real stock template as the caller to prove it works without elevated rights.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.vat = '300000000000003'
        for login, password, capability in (
            (READ_ONLY_LOGIN, READ_ONLY_PASSWORD, 'finance.payments.read'),
            (INVOICES_ONLY_LOGIN, INVOICES_ONLY_PASSWORD, 'finance.invoices.read'),
        ):
            user = new_test_user(
                cls.env, login=login, password=password, name=login,
                groups='liwan_core.group_employee', company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
            )
            role = cls.env['liwan.access.role'].with_company(cls.company).create({
                'key': login, 'name_ar': login, 'name_en': login, 'type': 'custom',
                'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([
                    ('key', '=', capability),
                ]).ids)],
            })
            cls.env['liwan.access.service']._liwan_replace_assignments(
                user, [{'role_id': role.id, 'company_id': cls.company.id}],
            )

    def setUp(self):
        super().setUp()
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)

    def _pdf(self, invoice, query='', side_effect=None):
        with patch.object(
            type(self.env['ir.actions.report']), '_render_qweb_pdf', autospec=True,
            **({'side_effect': side_effect} if side_effect else {'return_value': (FAKE_PDF, 'pdf')}),
        ) as render:
            result = self.api('GET', f'{INVOICES}/{invoice.id}/pdf{query}')
        return result, render

    def test_a_posted_invoice_downloads_as_a_pdf_attachment(self):
        result, render = self._pdf(self.invoice)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers['Content-Type'], 'application/pdf')
        self.assertTrue(result.content.startswith(b'%PDF'))
        disposition = result.headers['Content-Disposition']
        self.assertTrue(disposition.startswith('attachment;'), disposition)
        # A Saudi sale document carries the ZATCA file name: <seller VAT>_<issue time>_<number>.
        self.assertIn('300000000000003_', disposition)
        self.assertIn('_INV-2026-00001.pdf', disposition)
        self.assertNotIn('/', disposition)
        (_report, report_ref, res_ids), _kwargs = render.call_args
        self.assertEqual((report_ref, res_ids), ('account.account_invoices', self.invoice.ids))

    def test_the_manager_who_reads_payments_gets_the_report_with_its_payments(self):
        _result, render = self._pdf(self.invoice)
        self.assertEqual(render.call_args[0][1], 'account.account_invoices')

    def test_explicit_a4_preserves_the_stock_report_and_inline_is_opt_in(self):
        for query, disposition in (
            ('?paper=a4', 'attachment;'), ('?paper=a4&inline=1', 'inline;'),
            ('?paper=a4&inline=true', 'attachment;'),
        ):
            with self.subTest(query=query):
                result, render = self._pdf(self.invoice, query)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertTrue(result.headers['Content-Disposition'].startswith(disposition))
                self.assertEqual(render.call_args[0][1], 'account.account_invoices')

    def test_roll_width_selects_a_dedicated_report_with_the_same_payment_policy(self):
        for width in (58, 80):
            with self.subTest(width=width):
                result, render = self._pdf(self.invoice, f'?paper={width}&inline=1')
                self.assertEqual(result.status_code, 200, result.text)
                self.assertTrue(result.headers['Content-Disposition'].startswith('inline;'))
                self.assertEqual(render.call_args[0][1], f'liwan_finance.action_invoice_roll_{width}')
                self.assertEqual(render.call_args.kwargs['data'], {'roll_width': width, 'print_with_payments': True})
                self.assertTrue(render.call_args[0][0].env.context['liwan_sa_invoice_money'])
        self.authenticate(INVOICES_ONLY_LOGIN, INVOICES_ONLY_PASSWORD)
        result, render = self._pdf(self.invoice, '?paper=80&inline=1')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(render.call_args.kwargs['data']['print_with_payments'])

    def test_unknown_paper_is_invalid_and_never_rendered(self):
        for paper in ('', '81', 'A4', 'https://example.invalid/report'):
            with self.subTest(paper=paper):
                result, render = self._pdf(self.invoice, f'?paper={paper}')
                self.assertEqual((result.status_code, result.json()['code']), (422, 'invalid'))
                self.assertEqual(result.json()['field'], 'paper')
                render.assert_not_called()

    def test_roll_refuses_foreign_company_and_non_sale_documents(self):
        result, render = self._pdf(self.other_invoice, '?paper=80')
        self.assertEqual(result.status_code, 404)
        render.assert_not_called()
        bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Paper', 'quantity': 1, 'price_unit': 10})],
        })
        bill.action_post()
        result, render = self._pdf(bill, '?paper=58')
        self.assertEqual((result.status_code, result.json()['code']), (422, 'invalid'))
        render.assert_not_called()

    def test_roll_report_rechecks_payment_permission_outside_the_controller(self):
        user = self.env['res.users'].search([('login', '=', INVOICES_ONLY_LOGIN)])
        values = self.env['report.liwan_finance.report_invoice_roll'].with_user(user)._get_report_values(
            self.invoice.ids, {'roll_width': 58, 'print_with_payments': True},
        )
        self.assertEqual(values['roll_width'], 58)
        self.assertFalse(values['print_with_payments'])
        self.assertTrue(values['docs'].env.context['liwan_sa_invoice_money'])

    def test_native_roll_report_refuses_unreadable_documents_and_missing_permissions(self):
        model = self.env['report.liwan_finance.report_invoice_roll'].with_user(self.manager)
        with self.assertRaises(AccessError):
            model._get_report_values(self.other_invoice.ids)
        outsider = self.env['res.users'].search([('login', '=', OUTSIDER_LOGIN)])
        with self.assertRaises(AccessError):
            model.with_user(outsider)._get_report_values(self.invoice.ids)
        draft = self._draft_sale_invoice(self.company, self.partner)
        with self.assertRaises(ValidationError):
            model._get_report_values(draft.ids)
        set_probe_feature(self, key='finance.enabled', enabled=False)
        with self.assertRaises(AccessError):
            model._get_report_values(self.invoice.ids)

    def test_native_roll_report_rejects_debit_notes_and_other_countries(self):
        model = self.env['report.liwan_finance.report_invoice_roll'].with_user(self.manager)
        # Only eligibility changes; no posting or ZATCA calculations are performed by printing.
        self.invoice.debit_origin_id = self._sale_invoice(self.company, self.partner)
        with self.assertRaises(ValidationError):
            model._get_report_values(self.invoice.ids)
        self.invoice.debit_origin_id = False
        self.company.country_id = self.env.ref('base.ae')
        with self.assertRaises(ValidationError):
            model._get_report_values(self.invoice.ids)

    def test_roll_paperformats_are_physical_and_never_mutated_for_rendering(self):
        for width in (58, 80):
            report = self.env.ref(f'liwan_finance.action_invoice_roll_{width}')
            self.assertFalse(report.binding_model_id)
            paper = report.get_paperformat()
            self.assertEqual((paper.format, paper.page_width), ('custom', width))
            self.assertEqual(paper.page_height, 600)
            self.assertEqual(report.with_context(liwan_invoice_roll_height=321).get_paperformat(), paper)

    def test_a_caller_without_payments_read_gets_the_report_without_payments(self):
        self.authenticate(INVOICES_ONLY_LOGIN, INVOICES_ONLY_PASSWORD)
        result, render = self._pdf(self.invoice)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(render.call_args[0][1], 'account.account_invoices_without_payment')

    def test_the_filename_keeps_arabic_and_cannot_inject_a_header(self):
        with patch.object(type(self.invoice), '_get_invoice_report_filename', return_value='فاتورة/2026/00001.pdf'):
            result, _render = self._pdf(self.invoice)
        self.assertIn("filename*=UTF-8''", result.headers['Content-Disposition'])
        self.assertIn('%D9%81%D8%A7%D8%AA%D9%88%D8%B1%D8%A9', result.headers['Content-Disposition'])
        self.assertNotIn('/', result.headers['Content-Disposition'])
        hostile = 'INV"; x=y\r\nSet-Cookie: a=b/1'
        with patch.object(type(self.invoice), '_get_invoice_report_filename', return_value=f'{hostile}.pdf'):
            result, _render = self._pdf(self.invoice)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertNotIn('Set-Cookie', result.headers)
        disposition = result.headers['Content-Disposition']
        self.assertTrue(disposition.startswith("attachment; filename*=UTF-8''"), disposition)
        self.assertNotIn('"', disposition)

    def test_a_failing_pdf_engine_is_a_503_pdf_unavailable(self):
        reports = type(self.env['ir.actions.report'])
        for error in (OSError('no binary'), UserError('Wkhtmltopdf failed (error code: 1)')):
            with self.subTest(error=type(error).__name__), patch.object(reports, 'get_wkhtmltopdf_state', return_value='broken'):
                result, _render = self._pdf(self.invoice, side_effect=error)
                self.assertEqual((result.status_code, result.json()['code']), (503, 'pdf_unavailable'))

    def test_another_render_error_is_not_a_503(self):
        reports = type(self.env['ir.actions.report'])
        with patch.object(reports, 'get_wkhtmltopdf_state', return_value='ok'):
            result, _render = self._pdf(self.invoice, side_effect=UserError('Only invoices could be printed.'))
        self.assertEqual((result.status_code, result.json()['code']), (422, 'invalid'))

    def test_a_posted_vendor_bill_downloads_too(self):
        bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Paper', 'quantity': 1, 'price_unit': 10})],
        })
        bill.action_post()
        result, _render = self._pdf(bill)
        self.assertEqual(result.status_code, 200, result.text)

    def test_a_draft_invoice_is_a_422_not_posted_and_nothing_is_rendered(self):
        draft = self._draft_sale_invoice(self.company, self.partner)
        result, render = self._pdf(draft)
        self.assertEqual((result.status_code, result.json()['code']), (422, 'not_posted'))
        self.assertEqual(result.headers['Content-Type'], 'application/json; charset=utf-8')
        render.assert_not_called()

    def test_a_cancelled_invoice_is_a_422_not_posted(self):
        draft = self._draft_sale_invoice(self.company, self.partner)
        draft.button_cancel()
        result, _render = self._pdf(draft)
        self.assertEqual((result.status_code, result.json()['code']), (422, 'not_posted'))

    def test_a_foreign_company_or_unknown_invoice_is_a_404_not_found(self):
        result, render = self._pdf(self.other_invoice)
        self.assertEqual((result.status_code, result.json()['code']), (404, 'not_found'))
        render.assert_not_called()
        unknown = self.api('GET', f'{INVOICES}/999999999/pdf')
        self.assertEqual((unknown.status_code, unknown.json()['code']), (404, 'not_found'))

    def test_a_user_without_invoices_read_gets_403_forbidden(self):
        for login, password in ((OUTSIDER_LOGIN, OUTSIDER_PASSWORD), (READ_ONLY_LOGIN, READ_ONLY_PASSWORD)):
            with self.subTest(login=login):
                self.authenticate(login, password)
                result, render = self._pdf(self.invoice)
                self.assertEqual((result.status_code, result.json()['code']), (403, 'forbidden'))
                render.assert_not_called()

    def test_a_closed_finance_feature_refuses_the_download(self):
        set_probe_feature(self, key='finance.enabled', enabled=False)
        result, render = self._pdf(self.invoice)
        self.assertEqual(result.status_code, 403)
        render.assert_not_called()

    def test_only_get_is_routed(self):
        self.assertEqual(self.url_open(f'{INVOICES}/{self.invoice.id}/pdf', data=b'{}').status_code, 405)

    def test_the_stock_template_renders_for_the_caller_with_the_zatca_qr_and_both_languages(self):
        # Under test the stock renderer returns the report HTML, which is what wkhtmltopdf would print.
        self.company.l10n_gcc_dual_language_invoice = True
        manager_env = self.env(user=self.manager)
        html, _type = manager_env['ir.actions.report']._render_qweb_pdf('account.account_invoices', self.invoice.ids)
        page = html.decode()
        self.assertIn(self.invoice.name, page)
        # The QR is inline: wkhtmltopdf fetches nothing from the closed /report/barcode route.
        # A real PNG drawn by reportlab's renderPM backend (rl-renderPM), the image that ends up in the PDF.
        self.assertIn('src="data:image/png;base64,iVBORw0KGgo', page)
        self.assertNotIn('/report/barcode', page)
        self.assertIn('Tax Invoice', page)
        self.assertRegex(page, '[\u0600-\u06ff]{3}')

    def test_the_route_serves_the_real_rendering_without_elevated_rights(self):
        result = self.api('GET', f'{INVOICES}/{self.invoice.id}/pdf')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn(self.invoice.name, result.text)
        self.assertIn('dir="ltr"', result.text)
