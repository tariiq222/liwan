# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Staff send a posted document to its customer: the route, the state on the detail, and the action that offers it."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import INVOICES, PASSWORD, LiwanFinanceWriteCase
from .zatca_common import LiwanZatcaCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_mail import MAX_ENCODED_BYTES

MAIL_KIND = 'payments.invoice'
SENDER_PARAM = 'mail.default.from'
PDF = b'%PDF-1.7 fake invoice'
ADDRESS = 'buyer@example.test'
NOT_SENT = {'status': 'not_sent', 'at': None, 'to': None, 'with_document': None}
# What a role needs before it may hold ``finance.invoices.post``.
MANAGE = ('finance.invoices.read', 'finance.invoices.manage')
MAIL_LOGGER = 'odoo.addons.liwan_payments_notify.models.invoice_mail'
CUSTOMERS = '/api/v1/customers'
NEW_ADDRESS = 'corrected@example.test'


class InvoiceSendMixin:
    """The calls and the evidence of a send; the PDF engine is replaced."""

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].set_param(SENDER_PARAM, 'no-reply@liwanos.example')
        self.pdf = PDF
        self.render_error = None

        def render(_reports, _report_ref, _res_ids=None, **_kwargs):
            if self.render_error:
                raise self.render_error
            return self.pdf, 'pdf'
        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', render)

    def send(self, invoice, **body):
        return self.api('POST', f'{INVOICES}/{invoice["id"]}/send', json=body)

    def sent(self, invoice, **body):
        result = self.send(invoice, **body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def detail(self, invoice):
        result = self.api('GET', f'{INVOICES}/{invoice["id"]}')
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def offer(self, invoice):
        """``'allowed'``, the reason ``send`` is blocked for, or None when it is not offered."""
        body = self.detail(invoice)
        if 'send' in body['allowed_actions']:
            return 'allowed'
        return next((item['reason'] for item in body['blocked_actions'] if item['action'] == 'send'), None)

    def mails(self, invoice):
        return self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', invoice['id']), ('liwan_kind', '=', MAIL_KIND),
        ], order='id')

    def audits(self, invoice):
        return self.env['liwan.finance.audit.event'].search([
            ('action', '=', 'invoice_sent'), ('res_model', '=', 'account.move'), ('res_id', '=', invoice['id']),
        ], order='id')

    def assert_send_refused(self, invoice, status, code, **body):
        """The refusal, which queues, marks and audits nothing."""
        move = self.env['account.move'].browse(invoice['id'])
        before = self.mails(invoice), self.audits(invoice), move.is_move_sent
        result = self.send(invoice, **body)
        self.assertRefused(result, status, code)
        move.invalidate_recordset(['is_move_sent'])
        self.assertEqual((self.mails(invoice), self.audits(invoice), move.is_move_sent), before)
        return result.json()


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoiceSend(InvoiceSendMixin, LiwanFinanceWriteCase):

    def setUp(self):
        super().setUp()
        self.partner.email = ADDRESS

    # --- the send and its state ------------------------------------------------------------------------

    def test_a_send_queues_one_mail_with_the_document_and_audits_it_once(self):
        invoice = self.posted_invoice()
        self.assertEqual(invoice['delivery'], NOT_SENT)
        body = self.sent(invoice)
        mail = self.mails(invoice)
        self.assertEqual((len(mail), mail.email_to, mail.state, mail.attachment_ids.raw), (1, ADDRESS, 'outgoing', PDF))
        delivery = body['delivery']
        self.assertRegex(delivery.pop('at'), r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertEqual(delivery, {'status': 'waiting', 'to': ADDRESS, 'with_document': True})
        event = self.audits(invoice)
        self.assertEqual(
            (len(event), event.create_uid, event.company_id, event.fields_written, event.outcome),
            (1, self.manager, self.company, 'is_move_sent', 'sent'),
        )

    def test_the_delivery_follows_the_mail_until_it_left_or_failed_for_good(self):
        invoice = self.posted_invoice()
        self.sent(invoice)
        mail = self.mails(invoice)
        for values, status in (
            ({'state': 'outgoing'}, 'waiting'),
            ({'state': 'exception', 'failure_type': 'mail_smtp'}, 'waiting'),
            ({'state': 'exception', 'failure_type': 'mail_email_invalid'}, 'failed'),
            ({'state': 'sent', 'failure_type': False}, 'sent'),
        ):
            with self.subTest(**values):
                mail.write(values)
                delivery = self.detail(invoice)['delivery']
                self.assertEqual((delivery['status'], delivery['to']), (status, ADDRESS))
                self.assertEqual(self.offer(invoice), 'mail_waiting' if status == 'waiting' else 'allowed')

    def test_a_sent_or_failed_document_is_mailed_again_only_when_asked(self):
        for values in ({'state': 'sent'}, {'state': 'exception', 'failure_type': 'mail_email_invalid'}):
            with self.subTest(**values):
                invoice = self.posted_invoice()
                self.sent(invoice)
                self.mails(invoice).write(values)
                self.assert_send_refused(invoice, 422, 'already_sent')
                self.assertEqual(self.sent(invoice, resend=True)['delivery']['status'], 'waiting')
                self.assertEqual(len(self.mails(invoice)), 2)
                self.assertEqual(self.audits(invoice).mapped('outcome'), ['sent', 'resent'])

    def test_a_credit_note_and_a_debit_note_are_sent_too(self):
        origin = self.posted_invoice()
        debit = self.api('POST', f'{INVOICES}/{origin["id"]}/debit-note', json={}).json()
        line = {'name': 'Extra', 'quantity': 1, 'price_unit': 10, 'tax_ids': [self.sale_vat.id]}
        self.assertEqual(self.api('PATCH', f'{INVOICES}/{debit["id"]}', json={'lines': [line]}).status_code, 200)
        for document in (self.post_invoice(debit['id']), self.posted_invoice(self.invoice_body(move_type='out_refund'))):
            with self.subTest(move_type=document['move_type']):
                self.assertEqual(self.offer(document), 'allowed')
                self.sent(document)
                self.assertEqual(len(self.mails(document)), 1)

    def test_a_large_invoice_goes_as_its_link_and_a_large_credit_note_is_refused(self):
        self.pdf = PDF + b'x' * MAX_ENCODED_BYTES
        self.assertIs(self.sent(self.posted_invoice())['delivery']['with_document'], False)
        note = self.posted_invoice(self.invoice_body(move_type='out_refund'))
        self.assert_send_refused(note, 422, 'document_too_large')

    # --- who may send ----------------------------------------------------------------------------------

    def test_only_a_holder_is_offered_the_send_and_may_send(self):
        invoice = self.posted_invoice()
        self.assertEqual(self.offer(invoice), 'allowed')
        self.user_with('send_manager', MANAGE)
        self.authenticate('send_manager', PASSWORD)
        self.assertIsNone(self.offer(invoice))
        self.assert_send_refused(invoice, 403, 'forbidden')
        self.user_with('send_poster', [*MANAGE, 'finance.invoices.post'])
        self.authenticate('send_poster', PASSWORD)
        self.assertEqual(self.offer(invoice), 'allowed')
        self.sent(invoice)
        self.assertEqual(len(self.mails(invoice)), 1)

    def test_a_document_of_another_company_or_an_unknown_one_is_not_found(self):
        self.assert_send_refused({'id': self.other_invoice.id}, 404, 'not_found')
        self.assertRefused(self.send({'id': 999999999}), 404, 'not_found')

    def test_a_tenant_that_cannot_write_sends_nothing(self):
        invoice = self.posted_invoice()
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_effective_state', return_value='expired'):
            reason = self.offer(invoice)
            self.assertEqual(reason, 'tenant_read_only')
            self.assert_send_refused(invoice, 403, reason)
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.assertEqual(self.send(invoice).status_code, 403)
        self.assertFalse(self.mails(invoice))

    def test_the_body_takes_a_boolean_resend_and_nothing_else(self):
        invoice = self.posted_invoice()
        for body, field in (({'resend': 'yes'}, 'resend'), ({'to': 'other@example.test'}, 'to')):
            with self.subTest(field=field):
                self.assertRefused(self.send(invoice, **body), 422, 'invalid', field)
        self.assertFalse(self.mails(invoice))

    def test_only_who_mails_documents_or_reads_customers_sees_the_address(self):
        invoice = self.posted_invoice()
        self.sent(invoice)
        delivery = self.detail(invoice)['delivery']
        self.assertEqual(delivery['to'], ADDRESS)
        for login, keys, address in (
            ('address_reader', MANAGE[:1], None), ('address_manager', MANAGE, None),
            ('address_poster', [*MANAGE, 'finance.invoices.post'], ADDRESS),
            ('address_customers', [MANAGE[0], 'customers.read'], ADDRESS),
        ):
            with self.subTest(login=login):
                self.user_with(login, keys)
                self.authenticate(login, PASSWORD)
                self.assertEqual(self.detail(invoice)['delivery'], {**delivery, 'to': address})

    # --- a corrected address ---------------------------------------------------------------------------

    def correct(self, partner, address):
        """The email of ``partner`` is corrected by a person who holds no finance right."""
        if not self.env['res.users'].search_count([('login', '=', 'address_corrector')]):
            self.user_with('address_corrector', ['customers.read', 'customers.manage'])
        self.authenticate('address_corrector', PASSWORD)
        result = self.api('PATCH', f'{CUSTOMERS}/{partner.id}', json={'email': address})
        self.assertEqual(result.status_code, 200, result.text)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.env.invalidate_all()

    def test_a_waiting_mail_is_taken_back_when_the_address_is_corrected(self):
        invoice, note = self.posted_invoice(), self.posted_invoice(self.invoice_body(move_type='out_refund'))
        for document in (invoice, note):
            self.sent(document)
        self.correct(self.partner, NEW_ADDRESS)
        for document in (invoice, note):
            with self.subTest(move_type=document['move_type']):
                old = self.mails(document)
                self.assertEqual((len(old), old.state, old.email_to), (1, 'cancel', ADDRESS))
                self.assertEqual((self.detail(document)['delivery'], self.offer(document)), (NOT_SENT, 'allowed'))
                self.assertEqual(self.sent(document)['delivery']['to'], NEW_ADDRESS)
                self.assertEqual((self.mails(document) - old).mapped('state'), ['outgoing'])
        self.correct(self.partner, None)
        self.assertEqual(set(self.mails(invoice).mapped('state')), {'cancel'})
        self.assertEqual(self.offer(invoice), 'customer_email_missing')

    def test_a_mail_that_left_and_a_mail_to_another_address_are_left_alone(self):
        invoice = self.posted_invoice()
        self.sent(invoice)
        self.mails(invoice).state = 'sent'
        contact = self.env['res.partner'].create({
            'name': 'Contact', 'parent_id': self.partner.id, 'liwan_party': True, 'email': 'contact@example.test',
        })
        to_contact = self.posted_invoice(self.invoice_body(partner_id=contact.id))
        self.sent(to_contact)
        self.correct(self.partner, NEW_ADDRESS)
        self.assertEqual((self.mails(invoice).mapped('state'), self.detail(invoice)['delivery']['status']), (['sent'], 'sent'))
        self.assertEqual(self.mails(to_contact).mapped('state'), ['outgoing'])
        # Without an address of its own the contact is mailed at its customer's, so both corrections count.
        self.correct(contact, None)
        self.assertEqual(self.sent(to_contact)['delivery']['to'], NEW_ADDRESS)
        self.correct(self.partner, ADDRESS)
        self.assertEqual(self.mails(to_contact).mapped('state'), ['cancel', 'cancel'])

    def test_a_write_that_changes_no_address_looks_for_no_document(self):
        with patch.object(type(self.partner), '_liwan_redirect_waiting_mail') as redirect:
            self.partner.phone = '+966500000000'
            self.partner.write({'name': 'Renamed', 'email': ADDRESS})
            for same in (ADDRESS.upper(), f' {ADDRESS} ', ADDRESS):
                self.partner.email = same
            redirect.assert_not_called()
            self.partner.email = NEW_ADDRESS
            redirect.assert_called_once()

    # --- the refusals ----------------------------------------------------------------------------------

    def test_a_document_that_is_not_a_posted_customer_one_is_refused_and_not_offered(self):
        cancelled = self.create_invoice()
        self.assertEqual(self.api('POST', f'{INVOICES}/{cancelled["id"]}/cancel', json={}).status_code, 200)
        for document, code in (
            (self.create_invoice(), 'not_posted'), (cancelled, 'not_posted'),
            (self.posted_invoice(self.bill_body()), 'not_customer_document'),
        ):
            with self.subTest(code=code, state=document['state']):
                self.assertIsNone(self.offer(document))
                self.assert_send_refused(document, 422, code)

    def test_a_missing_address_or_a_waiting_mail_blocks_the_action_with_the_code_of_the_route(self):
        invoice = self.posted_invoice()
        for address in (False, 'not an address'):
            self.partner.email = address
            self.assertEqual(self.offer(invoice), 'customer_email_missing')
            self.assert_send_refused(invoice, 422, 'customer_email_missing')
        self.partner.email = ADDRESS
        self.sent(invoice)
        self.assertEqual(self.offer(invoice), 'mail_waiting')
        for resend in (False, True):
            self.assert_send_refused(invoice, 422, 'mail_waiting', resend=resend)

    @mute_logger(MAIL_LOGGER)
    def test_mail_that_cannot_leave_now_is_refused_with_its_reason(self):
        invoice = self.posted_invoice()

        def paused(_service):
            message = 'paused'
            raise LiwanMailRefused(message, 'mail_paused')
        for sender, reason in ((lambda _service: None, 'no_sender'), (paused, 'mail_paused')):
            with self.subTest(reason=reason), patch.object(type(self.env['liwan.mail.send']), '_liwan_sender', sender):
                body = self.assert_send_refused(invoice, 422, 'mail_unavailable')
                self.assertEqual(body['details'], {'reason': reason})
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', return_value=False):
            body = self.assert_send_refused(invoice, 422, 'mail_unavailable')
            self.assertEqual(body['details'], {'reason': 'tenant_inactive'})

    @mute_logger(MAIL_LOGGER)
    def test_a_busy_document_is_a_409_and_a_document_that_does_not_render_a_503(self):
        invoice = self.posted_invoice()
        with patch.object(type(self.env['account.move']), 'try_lock_for_update', lambda moves, **_kwargs: moves.browse()):
            self.assert_send_refused(invoice, 409, 'conflict')
        self.render_error = UserError('Wkhtmltopdf failed (error code: 1)')
        self.assert_send_refused(invoice, 503, 'pdf_unavailable')
        self.render_error = None
        self.sent(invoice)

    # --- the file name ---------------------------------------------------------------------------------

    def test_the_download_has_the_file_name_of_the_mail(self):
        invoice = self.posted_invoice()
        self.sent(invoice)
        self.assertIn(self.mails(invoice).attachment_ids.name, self._disposition(invoice))

    def test_the_file_name_without_a_vat_number_is_readable_and_safe_in_the_header(self):
        invoice = self.posted_invoice()
        self.company.write({'liwan_vat_registered': False, 'vat': False})
        disposition = self._disposition(invoice)
        self.assertIn(invoice['name'].replace('/', '_'), disposition)
        self.assertNotIn('False', disposition)
        hostile = 'INV"; x=y\r\nSet-Cookie: a=b/1'
        with patch.object(type(self.env['account.move']), '_get_move_display_name', return_value=hostile):
            disposition = self._disposition(invoice)
        self.assertTrue(disposition.startswith("attachment; filename*=UTF-8''"), disposition)
        for unsafe in ('"', '/', '%22', '%2F', '%0D', '%0A'):
            self.assertNotIn(unsafe, disposition.partition("''")[2])

    def _disposition(self, invoice):
        result = self.api('GET', f'{INVOICES}/{invoice["id"]}/pdf')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertNotIn('Set-Cookie', result.headers)
        return result.headers['Content-Disposition']


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoiceSendRendered(LiwanFinanceWriteCase):

    def test_a_holder_without_payments_read_mails_the_real_document_with_no_elevated_right(self):
        self.env['ir.config_parameter'].set_param(SENDER_PARAM, 'no-reply@liwanos.example')
        self.partner.email = ADDRESS
        invoice = self.posted_invoice()
        self.assertEqual(self.api('POST', '/api/v1/finance/payments', json=self.pay_body([invoice])).status_code, 201)
        self.user_with('send_only', [*MANAGE, 'finance.invoices.post'])
        self.authenticate('send_only', PASSWORD)
        result = self.api('POST', f'{INVOICES}/{invoice["id"]}/send', json={})
        self.assertEqual(result.status_code, 200, result.text)
        mail = self.env['mail.mail'].search([('model', '=', 'account.move'), ('res_id', '=', invoice['id'])])
        # Under test the stock renderer returns the report HTML, which is what wkhtmltopdf would print.
        self.assertIn(invoice['name'], mail.attachment_ids.raw.decode())


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoiceSendZatca(InvoiceSendMixin, LiwanZatcaCase):

    def setUp(self):
        super().setUp()
        self.b2b_buyer.email = ADDRESS
        self.onboarded_journal()

    def test_a_document_zatca_has_not_accepted_waits_for_it(self):
        invoice = self.sale_invoice()
        self.assertEqual(self.offer(invoice), 'zatca_pending')
        self.assert_send_refused(invoice, 422, 'zatca_pending')
        self.assertEqual(self.submit(invoice).status_code, 200)
        self.assertEqual(self.offer(invoice), 'allowed')
        self.sent(invoice)
        self.assertEqual(len(self.mails(invoice)), 1)

    def test_a_document_of_another_zatca_environment_is_refused_and_not_offered(self):
        invoice = self.sale_invoice()
        self.assertEqual(self.submit(invoice).status_code, 200)
        self.force_api_mode('prod')
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.assertIsNone(self.offer(invoice))
        self.assert_send_refused(invoice, 422, 'zatca_test_document')
