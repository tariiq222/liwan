# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One seller on a Saudi sales document: its ZATCA XML, its QR code and its print name the same head office and branch, the
same VAT number and the same commercial registration, for the root company, a branch and a branch of a branch."""
import base64
import json
import os
from io import BytesIO
from unittest.mock import patch

from cryptography import x509
from cryptography.x509.oid import NameOID
from lxml import etree, html
from PIL import Image

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.service import common as service_common
from odoo.tests import new_test_user, tagged

from .test_invoice_print_amounts import assert_saudi_riyal_amount
from .write_common import INVOICES, PASSWORD, PAYMENTS
from .zatca_common import (
    BUYER_VAT,
    SELLER_VAT,
    FakeZatca,
    LiwanZatcaCase,
    unreachable,
)
from odoo.addons.l10n_sa_edi.models.account_edi_xml_ubl_21_zatca import (
    AccountEdiXmlUbl_21Zatca as StockXml,
)
from odoo.addons.l10n_sa_edi.models.account_move import AccountMove as StockMove
from odoo.addons.l10n_sa_edi.models.certificate import (
    MAX_ALLOWED_CSR_VALUE_LENGTH,
)
from odoo.addons.l10n_sa_edi.models.certificate import (
    CertificateCertificate as StockCertificate,
)
from odoo.addons.liwan_api.tests.common import FIXTURE_DIR_ENV
from odoo.addons.liwan_finance.models.zatca_seller import (
    MAX_CSR_VALUE_BYTES,
    MAX_QR_VALUE_BYTES,
    cut_to_bytes,
)

ROOT = 'Finance Company A'
BRANCH = 'Riyadh Branch'
NESTED = 'Olaya Office'
BRANCH_SELLER = f'{ROOT} - {BRANCH}'
SELLER_NAME_NODES = (
    'cac:PartyName/cbc:Name', 'cac:PartyTaxScheme/cbc:RegistrationName', 'cac:PartyLegalEntity/cbc:RegistrationName',
)
# Over the 64 bytes of a certificate value and under the 255 of a QR code value: an Arabic letter takes two.
LONG_ARABIC_NAME = 'شركة الأفق الأزرق للمقاولات العامة والتجارة والتشغيل والصيانة المحدودة'
REASON = 'BR-KSA-17-reason-1'
QR_PATH = '//*[local-name()="ID"][text()="QR"]/following-sibling::*/*'
SIMULATION_PATH = '/e-invoicing/simulation/'
SANDBOX_PATH = '/e-invoicing/developer-portal/'


def qr_tags(code):
    """The values of a ZATCA QR code, ``{tag: bytes}``."""
    raw, tags, position = base64.b64decode(code), {}, 0
    while position < len(raw):
        size = raw[position + 1]
        tags[raw[position]] = raw[position + 2:position + 2 + size]
        position += 2 + size
    return tags


class ComplianceGateway(FakeZatca):
    """The fake gateway that also keeps the certificate requests and the compliance files it receives, and answers the
    simulation like the sandbox."""

    def __init__(self):
        super().__init__()
        self.requests, self.compliance_files = [], []

    def __call__(self, method, url, data=None, **kwargs):
        return super().__call__(method, url.replace(SIMULATION_PATH, SANDBOX_PATH), data=data, **kwargs)

    def _ccsid(self, body):
        self.requests.append(x509.load_pem_x509_csr(base64.b64decode(json.loads(body)['csr'])))
        return super()._ccsid(body)

    def _compliance(self, body):
        self.compliance_files.append(etree.fromstring(base64.b64decode(json.loads(body)['invoice'])))
        return super()._compliance(body)


class ZatcaSellerCase(LiwanZatcaCase):
    """The root company with a branch and a branch of that branch, each with a finance manager who works there only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A branch user's view must never become a recorded contract fixture.
        cls.startClassPatcher(patch.dict(os.environ, {FIXTURE_DIR_ENV: ''}))
        cls.zatca_format = cls.env.ref('l10n_sa_edi.edi_sa_zatca')
        cls.branch = cls._branch(BRANCH, cls.company, '1010000001')
        cls.nested = cls._branch(NESTED, cls.branch, '1010000002')
        # Stock loads the chart of a branch from ``cr.precommit``, at the next flush.
        cls.env.cr.flush()
        cls.members = {company: cls._manager(company) for company in (cls.company, cls.branch, cls.nested)}

    @classmethod
    def _branch(cls, name, parent, registry):
        root = cls.company
        branch = cls.env['res.company'].create({
            'name': name, 'parent_id': parent.id, 'country_id': root.country_id.id, 'currency_id': root.currency_id.id,
        })
        branch.write({
            'company_registry': registry, 'street': 'Olaya Street', 'city': 'Riyadh', 'zip': '12211', 'state_id': root.state_id.id,
        })
        return branch

    @classmethod
    def _manager(cls, company):
        """A finance manager who is a member of ``company`` only."""
        user = new_test_user(
            cls.env, login=f'seller_manager_{company.id}', password=PASSWORD, name='Seller manager',
            groups='liwan_core.group_employee', company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        cls.env['liwan.access.assignment']._liwan_access_create({
            'user_id': user.id, 'role_id': cls.env.ref('liwan_finance.role_finance_manager').id, 'company_id': company.id,
        })
        return user

    def setUp(self):
        super().setUp()
        self.zatca = ComplianceGateway()

    def work_in(self, company):
        self.login_as(self.members[company].login)

    def member_env(self, company, lang='en_US'):
        return self.env(user=self.members[company], context={'allowed_company_ids': company.ids, 'lang': lang})

    def link(self, company):
        """Onboard the sales journal of ``company`` as its own manager."""
        journal = self._journal(company, 'sale')
        result = self.onboard(journal)
        self.assertEqual(result.status_code, 200, result.text)
        return journal

    def phase_one(self):
        """Take the ZATCA format off every sales journal: documents carry the QR code of phase 1 and are not sent."""
        journals = self.env['account.journal'].search([('company_id', 'in', (self.company | self.branch | self.nested).ids)])
        journals.edi_format_ids = [Command.unlink(self.zatca_format.id)]

    def invoice_and_note(self, partner):
        """A posted invoice of ``partner`` and the posted credit note of it, made through the API."""
        invoice = self.sale_invoice(partner)
        with self.zatca.patched():
            note = self.api('POST', f'{INVOICES}/{invoice["id"]}/credit-note', json={})
            self.assertEqual(note.status_code, 201, note.text)
            self.env['account.move'].browse(note.json()['id']).l10n_sa_reason = REASON
            return invoice, self.post_invoice(note.json()['id'])

    def move(self, document):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.env['account.move'].browse(document['id'])

    def sent_xml(self, move):
        """The XML ZATCA accepted for ``move``, as stored."""
        document = move.edi_document_ids
        self.assertEqual(document.state, 'sent', document.error)
        return etree.fromstring(document.attachment_id.raw)

    def generated_xml(self, move):
        return etree.fromstring(self.zatca_format._l10n_sa_generate_zatca_template(move))

    def party(self, xml, tag='AccountingSupplierParty'):
        """``(names, VAT numbers, {scheme: number})`` of one party of the document."""
        namespaces = self.env['account.edi.xml.ubl_21.zatca']._l10n_sa_get_namespaces()
        node = xml.xpath(f'//cac:{tag}/cac:Party', namespaces=namespaces)[0]
        names = [node.xpath(path, namespaces=namespaces)[0].text for path in SELLER_NAME_NODES]
        vat_numbers = {item.text for item in node.xpath('*/cbc:CompanyID', namespaces=namespaces)}
        identifiers = node.xpath('cac:PartyIdentification/cbc:ID', namespaces=namespaces)
        return names, vat_numbers, {item.get('schemeID'): item.text for item in identifiers}

    def printed_page(self, move, lang='en_US'):
        """The actual localized template rendered as its company's manager."""
        reports = self.member_env(move.company_id, lang)['ir.actions.report']
        content, _type = reports._render_qweb_pdf('account.account_invoices', move.ids)
        return html.fromstring(content)

    def letterhead(self, move, lang='en_US'):
        """The lines of the company block in the print of ``move``, rendered for the manager of its company, and the page text."""
        page = self.printed_page(move, lang)
        lines = page.xpath('//ul[@name="company_address_list"]/li')
        return [' '.join(line.text_content().split()) for line in lines], ' '.join(page.text_content().split())

    def seller_vat_label(self, move):
        label = move.company_id.country_id.vat_label
        if move.move_type == 'out_invoice' and not move.debit_origin_id:
            label = move.company_id.country_id.with_context(lang='ar_001').vat_label
            if label in ('VAT Number', 'Tax ID'):
                label = 'الرقم الضريبي'
                if move.partner_id.lang != 'ar_001' or move.company_id.l10n_gcc_dual_language_invoice:
                    label += f' / {move.company_id.country_id.with_context(lang="en_US").vat_label}'
        return label

    def assert_print(self, move, seller, registry):
        lines, text = self.letterhead(move)
        self.assertIn(move.name, text)
        self.assertEqual(lines[0], seller)
        self.assertEqual([line for line in lines if SELLER_VAT in line], [f'{self.seller_vat_label(move)}: {SELLER_VAT}'])
        self.assertTrue(lines[-1].endswith(f'Commercial Registration Number: {registry}'), lines[-1])
        self.assertEqual(lines[-1].count(registry), 1)
        # No other line presents another name: the names of the establishment appear only inside the seller name.
        rest = text.replace(seller, '')
        for name in (ROOT, BRANCH, NESTED):
            self.assertNotIn(name, rest)

    def assert_xml(self, xml, seller, registry):
        self.assertEqual(self.party(xml), ([seller] * 3, {SELLER_VAT}, {'CRN': registry}))

    def assert_qr(self, code, seller):
        tags = qr_tags(code)
        self.assertEqual((tags[1], tags[2]), (seller.encode(), SELLER_VAT.encode()))

    def assert_compliance_files(self, seller):
        """The six files of the last onboarding name ``seller``, and so do the QR codes of the simplified ones."""
        files, codes = self.zatca.compliance_files, []
        self.assertEqual(len(files), 6)
        for xml in files:
            names = self.party(xml)[0]
            self.assertEqual((names[0], names[2]), (seller, seller))
            if xml.xpath('//*[local-name()="InvoiceTypeCode"]')[0].get('name').startswith('02'):
                codes.append(xml.xpath(QR_PATH)[0].text)
        self.assertEqual(len(codes), 3)
        for code in codes:
            self.assert_qr(code, seller)
        files.clear()


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaSeller(ZatcaSellerCase):

    def test_saudi_invoice_design_keeps_both_types_and_the_native_language_modes(self):
        self.phase_one()
        self.env['res.lang']._activate_lang('ar_001')
        for partner, english, arabic in (
            (self.b2b_buyer, 'Tax Invoice', 'فاتورة ضريبية'),
            (self.b2c_buyer, 'Simplified Tax Invoice', 'فاتورة ضريبية مبسطة'),
        ):
            move = self.move(self.sale_invoice(partner))
            for language in ('en_US', 'ar_001'):
                partner.lang = language
                for bilingual in (False, True):
                    with self.subTest(partner=partner.name, language=language, bilingual=bilingual):
                        self.company.l10n_gcc_dual_language_invoice = bilingual
                        self.env.flush_all()
                        page = self.printed_page(move)
                        self.assertTrue(page.xpath("//div[contains(@class, 'liwan-sa-invoice')]"))
                        title = page.xpath("//div[@class='liwan-invoice-type']")[0]
                        self.assertEqual(' '.join(title.text_content().split()), arabic)
                        subtitles = page.xpath("//div[@class='liwan-invoice-subtitle']")
                        self.assertEqual(len(subtitles), int(language != 'ar_001' or bilingual))
                        if subtitles:
                            self.assertEqual(subtitles[0].text_content(), english)
                        self.assertEqual(page.xpath("//div[contains(@class, 'liwan-sa-invoice')]/@dir"), ['rtl'])
                        self.assertIn('تاريخ الإصدار', page.xpath("//strong[@class='liwan-information-label']")[0].text_content())
                        self.assertIn('وصف السلعة أو الخدمة', page.xpath("//span[@class='liwan-column-label']")[0].text_content())
                        self.assertEqual(page.xpath("//div[@class='liwan-invoice-reference']/@dir"), ['ltr'])
                        self.assertIn(move.name, page.xpath("//div[@class='liwan-invoice-reference']")[0].text_content())
                        qr = page.xpath("//div[@id='l10n_sa_qr_code']//img")
                        self.assertEqual(len(qr), 1)
                        self.assertTrue(qr[0].get('src').startswith('data:image/png;base64,'))

    def test_the_print_keeps_enough_vat_excluded_unit_precision_to_explain_the_subtotal(self):
        self.phase_one()
        tax = self.sale_vat.copy({'price_include_override': 'tax_included'})
        body = self.invoice_body(
            partner_id=self.b2c_buyer.id, invoice_date=self.today(),
            lines=[{'name': 'Small inclusive unit', 'quantity': 100, 'price_unit': 0.01, 'tax_ids': tax.ids}],
        )
        move = self.move(self.posted_invoice(body))
        page = self.printed_page(move)
        unit = page.xpath("//span[@class='liwan-unit-price-value']")[0].text_content().strip()
        self.assertNotEqual(unit, '0.01')
        self.assertAlmostEqual(round(float(unit) * 100, 2), move.amount_untaxed, places=2)
        assert_saudi_riyal_amount(self, page.xpath("//td[@name='td_price_unit']")[0])

    def test_riyal_symbol_precedes_all_sar_amounts_on_both_invoice_types(self):
        self.phase_one()
        self.env['res.lang']._activate_lang('ar_001')
        for partner in (self.b2b_buyer, self.b2c_buyer):
            with self.subTest(buyer=partner.company_type):
                document = self.posted_invoice(self.invoice_body(
                    partner_id=partner.id, invoice_date=self.today(),
                    lines=[{
                        'name': 'Currency presentation', 'quantity': 2, 'price_unit': 100, 'discount': 10,
                        'tax_ids': self.sale_vat.ids,
                    }],
                ))
                payment = self.api('POST', PAYMENTS, json=self.pay_body(
                    [document], amount=50, payment_date=self.today(),
                ))
                self.assertEqual(payment.status_code, 201, payment.text)
                move = self.move(document)
                self.assertGreater(move.amount_residual, 0)
                self.assertLess(move.amount_residual, move.amount_total)
                page = self.printed_page(move)
                for name in ('td_price_unit', 'td_discount', 'td_vat_amount', 'td_vat_excl', 'td_vat_incl'):
                    cells = page.xpath(f"//td[@name='{name}']")
                    self.assertEqual(len(cells), 1, name)
                    assert_saudi_riyal_amount(self, cells[0])
                totals = page.xpath("//div[@id='total']//td[last()][.//span[contains(@class, 'oe_currency_value')] or .//span[@data-currency='SAR']]")
                self.assertGreaterEqual(len(totals), 5)
                for cell in totals:
                    assert_saudi_riyal_amount(self, cell)
                paid = page.xpath("//tr[td/i[contains(@class, 'oe_payment_label')]]/td[last()]")
                self.assertEqual(len(paid), 1)
                assert_saudi_riyal_amount(self, paid[0])
                outstanding = paid[0].getparent().xpath("following-sibling::tr[1]/td[last()]")
                self.assertEqual(len(outstanding), 1)
                assert_saudi_riyal_amount(self, outstanding[0])

    def test_the_saudi_invoice_uses_an_uploaded_logo_without_the_default_placeholder(self):
        self.phase_one()
        move = self.move(self.sale_invoice(self.b2c_buyer))
        company = self.company.with_company(self.company)
        company._liwan_write_company_profile({'logo': company._get_logo()})
        self.assertTrue(self.company.uses_default_logo)
        self.assertFalse(self.printed_page(move).xpath("//img[contains(@class, 'o_company_logo_small')]"))
        image = BytesIO()
        Image.new('RGB', (80, 40), '#14102a').save(image, format='PNG')
        company._liwan_write_company_profile({'logo': base64.b64encode(image.getvalue())})
        self.assertFalse(self.company.uses_default_logo)
        self.assertEqual(len(self.printed_page(move).xpath("//img[contains(@class, 'o_company_logo_small')]")), 1)
        company._liwan_write_company_profile({'logo': False})
        self.assertFalse(self.printed_page(move).xpath("//img[contains(@class, 'o_company_logo_small')]"))

    def test_the_saudi_invoice_design_does_not_change_bills_credit_or_debit_notes(self):
        self.phase_one()
        invoice, credit = self.invoice_and_note(self.b2c_buyer)
        debit = self.api('POST', f'{INVOICES}/{invoice["id"]}/debit-note', json={'copy_lines': True})
        self.assertEqual(debit.status_code, 201, debit.text)
        bill = self.posted_invoice(self.bill_body())
        for document in (credit, debit.json(), bill):
            page = self.printed_page(self.move(document))
            self.assertFalse(page.xpath("//div[contains(@class, 'liwan-sa-invoice')]"))
            self.assertFalse(page.xpath("//div[@class='liwan-invoice-title']"))
            self.assertFalse(page.xpath("//span[@data-currency='SAR']|//img[contains(@class, 'liwan-riyal-symbol')]"))

    def sellers(self):
        """``(company, seller name, commercial registration)`` of the three levels."""
        return (
            (self.company, ROOT, '1010000000'),
            (self.branch, BRANCH_SELLER, '1010000001'),
            (self.nested, f'{ROOT} - {NESTED}', '1010000002'),
        )

    def test_documents_sent_to_zatca_name_one_seller_in_the_xml_the_qr_code_and_the_print(self):
        for company, seller, registry in self.sellers():
            self.work_in(company)
            self.link(company)
            for partner in (self.b2c_buyer, self.b2b_buyer):
                for document in self.invoice_and_note(partner):
                    with self.subTest(company=company.name, partner=partner.name, move_type=document['move_type']):
                        self.assertEqual(self.submit(document).json()['state'], 'accepted')
                        move = self.move(document)
                        self.assertEqual(move.company_id, company)
                        xml = self.sent_xml(move)
                        self.assert_xml(xml, seller, registry)
                        self.assert_print(move, seller, registry)
                        if partner == self.b2c_buyer:
                            embedded = xml.xpath(QR_PATH)[0].text
                            self.assertEqual(embedded, move.l10n_sa_qr_code_str)
                            self.assert_qr(embedded, seller)
                        else:
                            buyer = self.party(xml, 'AccountingCustomerParty')
                            self.assertEqual(buyer, ([partner.name] * 3, {BUYER_VAT}, {'CRN': '1010010000'}))

    def test_phase_one_documents_name_one_seller_in_the_qr_code_and_the_print(self):
        self.phase_one()
        for company, seller, registry in self.sellers():
            self.work_in(company)
            for partner in (self.b2c_buyer, self.b2b_buyer):
                for document in self.invoice_and_note(partner):
                    with self.subTest(company=company.name, partner=partner.name, move_type=document['move_type']):
                        move = self.move(document)
                        self.assertEqual((move.company_id, move.edi_document_ids.ids), (company, []))
                        self.assert_qr(move.l10n_sa_qr_code_str, seller)
                        self.assert_print(move, seller, registry)

    def test_a_member_of_the_branch_reads_the_name_of_the_root_without_reading_the_root(self):
        companies = self.member_env(self.nested)['res.company']
        for hidden in (self.company, self.branch):
            with self.assertRaises(AccessError):
                companies.browse(hidden.id).read(['name'])
        self.env.invalidate_all()
        self.assertEqual(companies.browse(self.nested.id)._liwan_seller_name(), f'{ROOT} - {NESTED}')

    def test_a_branch_is_named_alone_only_when_its_name_holds_the_name_of_the_root_in_whole_words(self):
        cases = (
            ('ACE', 'ACE Mall', True), ('ACE', 'Mall of ACE', True), ('ACE', 'Mall (ACE), Jeddah', True), ('ACE Co.', 'ACE Co. Jeddah', True),
            ('ACE', 'PLACE Mall', False), ('ACE', 'ACES', False), ('ACE', 'ACE2', False),
            ('نور', 'نور - جدة', True), ('نور', 'فرع نور، جدة', True),
            ('نور', 'فرع نورة', False), ('نور', 'فرع النور', False), ('نور', 'فرع نورَة', False),
        )
        for root, branch, alone in cases:
            with self.subTest(root=root, branch=branch):
                self.company.name, self.branch.name = root, branch
                self.assertEqual(self.branch._liwan_seller_name(), branch if alone else f'{root} - {branch}')
                self.assertEqual(self.company._liwan_seller_name(), root)

    def test_renaming_the_root_reaches_every_branch(self):
        archived = self._branch('Closed Branch', self.company, '1010000003')
        self.env.cr.flush()
        archived.active = False
        self.env.flush_all()
        self.env.invalidate_all()
        self.company.name = 'New Name'
        self.env.flush_all()
        self.env.invalidate_all()
        self.env.cr.execute('SELECT DISTINCT liwan_establishment_name FROM res_company WHERE id IN %s', [
            (self.company | self.branch | self.nested | archived)._ids])
        self.assertEqual(self.env.cr.fetchall(), [('New Name',)])
        self.assertFalse(archived.active)

    def test_only_the_seller_tag_of_the_qr_code_changes_and_the_company_keeps_its_name_elsewhere(self):
        self.phase_one()
        self.work_in(self.branch)
        first = self.move(self.sale_invoice(self.b2c_buyer))
        self._journal(self.branch, 'sale').edi_format_ids = [Command.link(self.zatca_format.id)]
        self.link(self.branch)
        # Signed and sent without an answer: the code of a phase 2 document that is still built from the present data.
        self.zatca.answers['invoices/reporting/single'] = unreachable
        document = self.sale_invoice(self.b2c_buyer)
        self.assertRefused(self.submit(document), 502, 'zatca_unavailable')
        for move, count in ((first, 5), (self.move(document), 9)):
            with self.subTest(tags=count):
                with patch.object(type(self.env['account.move']), '_compute_qr_code_str', StockMove._compute_qr_code_str):
                    self.env.invalidate_all()
                    stock = qr_tags(move.l10n_sa_qr_code_str)
                self.assertEqual((sorted(stock), stock[1]), (list(range(1, count + 1)), BRANCH.encode()))
                # The QR code first, on an empty cache, then the name; and the name first, then the QR code.
                self.env.invalidate_all()
                self.assertEqual(qr_tags(move.l10n_sa_qr_code_str), {**stock, 1: BRANCH_SELLER.encode()})
                self.assertEqual(self.env['res.company'].browse(self.branch.id).display_name, BRANCH)
                self.assertEqual(move.read(['company_id'])[0]['company_id'], (self.branch.id, BRANCH))
                self.env.invalidate_all()
                self.assertEqual(self.env['res.company'].browse(self.branch.id).display_name, BRANCH)
                self.assertEqual(qr_tags(move.l10n_sa_qr_code_str), {**stock, 1: BRANCH_SELLER.encode()})

    def accepted_then_renamed(self):
        """A simplified invoice of the root company that ZATCA accepted, and the QR code it was sent with; the company has
        another name since."""
        self.work_in(self.company)
        self.link(self.company)
        document = self.sale_invoice(self.b2c_buyer)
        self.assertEqual(self.submit(document).json()['state'], 'accepted')
        embedded = self.sent_xml(self.move(document)).xpath(QR_PATH)[0].text
        self.assert_qr(embedded, ROOT)
        self.company.name = 'New Name'
        return self.move(document), embedded

    def test_an_accepted_simplified_invoice_keeps_the_qr_code_it_was_sent_with(self):
        for mode in ('sandbox', 'preprod'):
            with self.subTest(mode=mode), self.env.cr.savepoint() as savepoint:
                self.force_api_mode(mode)
                move, embedded = self.accepted_then_renamed()
                self.assertEqual(move.l10n_sa_qr_code_str, embedded)
                self.assertEqual(self.sent_xml(move).xpath(QR_PATH)[0].text, embedded)
                # The letterhead of a reprint is the present one.
                self.assertEqual(self.letterhead(move)[0][0], 'New Name')
                savepoint.rollback()
            self.env.invalidate_all()

    def test_canary_stock_still_builds_the_qr_code_of_an_accepted_simplified_invoice_again(self):
        """Fails once stock reads it from the accepted XML: remove ``_liwan_accepted_qr_code`` and its use."""
        move, embedded = self.accepted_then_renamed()
        with patch.object(type(self.env['account.move']), '_compute_qr_code_str', StockMove._compute_qr_code_str):
            self.assertNotEqual(move.l10n_sa_qr_code_str, embedded)
        self.env.invalidate_all()

    def test_the_identifier_is_labelled_in_the_language_of_the_document(self):
        self.env['res.lang']._activate_lang('ar_001')
        labels = {'700': 'الرقم الموحد', 'CRN': 'السجل التجاري'}
        for value, label in labels.items():
            self.env['ir.model.fields.selection'].search([
                ('field_id.model', '=', 'res.partner'), ('field_id.name', '=', 'l10n_sa_edi_additional_identification_scheme'),
                ('value', '=', value),
            ]).with_context(lang='ar_001').name = label
        self.phase_one()
        invoice = self.move(self.sale_invoice(self.b2c_buyer))
        partner = self.company.partner_id
        partner.l10n_sa_edi_additional_identification_scheme = '700'
        for number, arabic, english in (
            ('7001234567', f"{labels['700']}: 7001234567", '700 Number: 7001234567'),
            (False, f"{labels['CRN']}: 1010000000", 'Commercial Registration Number: 1010000000'),
        ):
            partner.l10n_sa_edi_additional_identification_number = number
            for document_lang, caller_lang, printed in (('ar_001', 'en_US', arabic), ('en_US', 'ar_001', english)):
                with self.subTest(number=number, document=document_lang, caller=caller_lang):
                    self.b2c_buyer.lang = document_lang
                    self.env.flush_all()
                    line = self.letterhead(invoice, caller_lang)[0][-1]
                    self.assertTrue(line.endswith(printed), line)
                    self.assertEqual(line.count(number or '1010000000'), 1)

    def test_a_vendor_bill_and_its_refund_print_as_stock_prints_them(self):
        self.branch.partner_id.write({
            'l10n_sa_edi_additional_identification_scheme': '700', 'l10n_sa_edi_additional_identification_number': '7001234567',
        })
        self.work_in(self.branch)
        bill = self.posted_invoice(self.bill_body())
        refund = self.api('POST', f'{INVOICES}/{bill["id"]}/credit-note', json={})
        self.assertEqual(refund.status_code, 201, refund.text)
        moves = self.move(bill) | self.move(refund.json())
        self.assertEqual(moves.mapped('move_type'), ['in_invoice', 'in_refund'])
        printed = [self.letterhead(move) for move in moves]
        for name in ('report_invoice_document_zatca_seller', 'external_layout_standard_zatca_seller'):
            self.env.ref(f'liwan_finance.{name}').active = False
        self.assertEqual(printed, [self.letterhead(move) for move in moves])
        for lines, _text in printed:
            self.assertTrue(lines[0].startswith(BRANCH), lines)
            self.assertEqual(lines[-1], '700 Number: 7001234567')

    def test_a_joined_name_over_255_bytes_posts_and_the_surfaces_agree(self):
        self.company.name = 'ا' * 80
        self.branch.name = 'ب' * 60
        joined = f'{self.company.name} - {self.branch.name}'
        self.assertGreater(len(joined.encode()), MAX_QR_VALUE_BYTES)
        self.env.flush_all()
        self.work_in(self.branch)
        self.link(self.branch)
        document = self.sale_invoice(self.b2c_buyer)
        self.assertEqual(self.submit(document).json()['state'], 'accepted')
        move = self.move(document)
        seller = self.party(self.sent_xml(move))[0][0]
        self.assertTrue(joined.startswith(seller))
        # The limit falls inside a two-byte letter: 254 bytes hold whole letters only.
        self.assertIn(len(seller.encode()), (MAX_QR_VALUE_BYTES - 1, MAX_QR_VALUE_BYTES))
        self.assert_xml(self.sent_xml(move), seller, '1010000001')
        self.assert_qr(move.l10n_sa_qr_code_str, seller)
        self.assert_print(move, seller, '1010000001')

    def test_the_identifier_of_the_seller_is_the_one_filled_in_else_the_commercial_registration(self):
        self.phase_one()
        partner = self.company.partner_id
        invoice = self.move(self.sale_invoice(self.b2c_buyer))
        cases = (
            # scheme, number, company registry, in the XML, in the print
            ('OTH', False, '1010000000', {'CRN': '1010000000'}, 'Commercial Registration Number: 1010000000'),
            ('700', '7001234567', '1010000000', {'700': '7001234567'}, '700 Number: 7001234567'),
            ('TIN', False, '1010000000', {'CRN': '1010000000'}, 'Commercial Registration Number: 1010000000'),
            # Stock writes the number of a TIN from the VAT number, whatever was typed.
            ('TIN', '1234567890', '1010000000', {'TIN': SELLER_VAT[:10]}, f'Tax Identification Number: {SELLER_VAT[:10]}'),
            ('OTH', False, False, {}, None),
        )
        for scheme, number, registry, identifiers, printed in cases:
            with self.subTest(scheme=scheme, number=number, registry=registry):
                partner.write({
                    'l10n_sa_edi_additional_identification_scheme': scheme, 'l10n_sa_edi_additional_identification_number': number,
                })
                self.company.company_registry = registry
                self.env.flush_all()
                self.assertEqual(self.party(self.generated_xml(invoice))[2], identifiers)
                lines, _text = self.letterhead(invoice)
                self.assertTrue(lines[-1].endswith(printed or f'{self.seller_vat_label(invoice)}: {SELLER_VAT}'), lines[-1])

    def test_the_buyer_is_named_as_stock_names_it_also_when_it_is_a_company_of_the_database(self):
        builder = self.env['account.edi.xml.ubl_21.zatca']
        for partner in (self.b2b_buyer, self.other_company.partner_id, self.nested.partner_id):
            with self.subTest(partner=partner.name):
                vals = {'partner': partner, 'role': 'customer', 'company': self.branch}
                self.assertEqual(builder._get_party_node(vals), StockXml._get_party_node(builder, vals))

    def test_a_company_and_a_branch_with_a_long_name_link_their_journal(self):
        self.company.write({'name': LONG_ARABIC_NAME, 'city': 'م' * 40, 'street': 'ش' * 31 + ' ' + 'ش' * 20})
        self.branch.name = f'فرع {LONG_ARABIC_NAME}'
        self.env.flush_all()
        for company, unit, seller in (
            (self.company, SELLER_VAT[:10], LONG_ARABIC_NAME), (self.branch, self.branch.name, self.branch.name),
        ):
            with self.subTest(company=company.name):
                self.work_in(company)
                journal = self.link(company)
                request = self.zatca.requests[-1]
                subject = {attribute.oid: attribute.value for attribute in request.subject}
                full = {
                    NameOID.ORGANIZATION_NAME: LONG_ARABIC_NAME, NameOID.ORGANIZATIONAL_UNIT_NAME: unit,
                    NameOID.COMMON_NAME: f'{journal.code}-{journal.name}-{company.name}', NameOID.LOCALITY_NAME: company.city,
                }
                for oid, value in full.items():
                    self.assertEqual(subject[oid], cut_to_bytes(value, MAX_CSR_VALUE_BYTES))
                directory = request.extensions.get_extension_for_class(x509.SubjectAlternativeName).value[0].value
                for attribute in [*request.subject, *directory]:
                    # The library decoded the value as strict UTF-8: a split letter would have raised.
                    self.assertLessEqual(len(attribute.value.encode()), MAX_CSR_VALUE_BYTES)
                    self.assertEqual(attribute.value, attribute.value.strip())
                    self.assertNotIn('\ufffd', attribute.value)
                self.assertEqual(subject[x509.ObjectIdentifier('2.5.4.97')], SELLER_VAT)
                self.assert_compliance_files(seller)

    def test_the_files_checked_at_onboarding_name_the_seller(self):
        for company, seller, _registry in self.sellers():
            with self.subTest(company=company.name):
                self.work_in(company)
                self.link(company)
                self.assert_compliance_files(seller)

    def test_a_value_is_cut_between_letters_without_a_trailing_space(self):
        self.assertEqual(cut_to_bytes('abc ', 4), 'abc ')
        self.assertEqual(cut_to_bytes('abc def', 4), 'abc')
        self.assertEqual(cut_to_bytes('ابج', 5), 'اب')
        self.assertEqual(cut_to_bytes('a€b', 3), 'a')

    def test_a_missing_address_part_of_the_certificate_request_stays_as_stock_gives_it(self):
        self.company.write({'state_id': False, 'city': False, 'street': False})
        certificates = self.env['certificate.certificate']
        values, stock = (
            {key: source(certificates, self.sale_journal)[key]['value'] for key in ('state_name', 'locality_name', 'location')}
            for source in (type(certificates)._l10n_sa_get_csr_vals, StockCertificate._l10n_sa_get_csr_vals)
        )
        self.assertEqual(values, stock)
        self.assertFalse(any(values.values()))

    def test_a_number_of_the_certificate_request_is_never_cut(self):
        certificates = self.env['certificate.certificate']
        with patch.object(service_common, 'exp_version', return_value={'server_serie': '9' * 80}):
            values = certificates._l10n_sa_get_csr_vals(self.sale_journal)
            self.assertGreater(len(values['egs_serial']['value']), MAX_CSR_VALUE_BYTES)
            with self.assertRaisesRegex(UserError, 'Journal Serial Number'):
                certificates._l10n_sa_validate_csr_vals(self.sale_journal)

    def test_canary_stock_still_names_the_company_of_the_document_alone_in_the_xml(self):
        """Fails once stock names the head office with the branch, or prints the registration: remove ``_get_party_node``."""
        builder = self.env['account.edi.xml.ubl_21.zatca']
        partner = self.branch.partner_id
        node = StockXml._get_party_node(builder, {'partner': partner, 'role': 'supplier', 'company': self.branch})
        self.assertEqual(node['cac:PartyName']['cbc:Name']['_text'], partner.display_name)
        for tag in ('cac:PartyTaxScheme', 'cac:PartyLegalEntity'):
            self.assertEqual(node[tag]['cbc:RegistrationName']['_text'], BRANCH)
        self.assertNotIn('cac:PartyIdentification', node)

    def test_canary_stock_still_writes_the_display_name_of_the_company_in_the_first_qr_tag(self):
        """Fails once stock takes the seller name elsewhere: remove the context key, the compute and both calls that set it."""
        self.phase_one()
        self.work_in(self.branch)
        move = self.move(self.sale_invoice(self.b2c_buyer))
        with patch.object(type(self.env['account.move']), '_compute_qr_code_str', StockMove._compute_qr_code_str), \
                patch.object(type(self.env['res.company']), '_compute_display_name', self._marked_display_name):
            self.env.invalidate_all()
            self.assertEqual(qr_tags(move.l10n_sa_qr_code_str)[1], b'display name')
        self.env.invalidate_all()

    def test_canary_stock_still_writes_the_display_name_of_the_company_in_the_compliance_files(self):
        """Fails once stock names the seller there itself: remove ``_l10n_sa_prepare_compliance_xml``."""
        journal = self._journal(self.branch, 'sale')
        for raw in journal._l10n_sa_get_compliance_files().values():
            names = self.party(etree.fromstring(journal._l10n_sa_prepare_invoice_xml(raw)))[0]
            self.assertEqual((names[0], names[2]), (BRANCH, BRANCH))

    @staticmethod
    def _marked_display_name(companies):
        for company in companies:
            company.display_name = 'display name'

    def test_canary_stock_still_refuses_a_certificate_value_over_64_bytes(self):
        """Fails once stock shortens the values itself, or accepts longer ones: remove ``_l10n_sa_get_csr_vals``."""
        self.assertEqual(MAX_ALLOWED_CSR_VALUE_LENGTH, MAX_CSR_VALUE_BYTES)
        self.company.name = LONG_ARABIC_NAME
        certificates = self.env['certificate.certificate']
        with patch.object(type(certificates), '_l10n_sa_get_csr_vals', StockCertificate._l10n_sa_get_csr_vals), \
                self.assertRaisesRegex(UserError, 'shorter than 64 bytes'):
            certificates._l10n_sa_validate_csr_vals(self.sale_journal)
