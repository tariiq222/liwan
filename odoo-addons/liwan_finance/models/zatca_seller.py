# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One seller identity on a Saudi sales document: the XML, the QR code and the print name the head office with the branch,
the same VAT number and the same commercial registration.

Stock names the company of the document alone, which for a branch is not the taxpayer registered with ZATCA. The stock
overrides below and when to remove them are entry 10 of ``docs/odoo-update-assessment.md``, section 9.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

from lxml import etree

from odoo import api, fields, models
from odoo.tools import float_round

from odoo.addons.liwan_finance.serializers.zatca import zatca_document

# Set around the stock code that writes the seller into a QR code: there ``res.company.display_name`` is the seller name.
SELLER_NAME_CONTEXT = 'liwan_zatca_seller_name'
# A QR code writes the length of a value in one byte.
MAX_QR_VALUE_BYTES = 255
# The free text of a certificate request, cut to the length stock accepts. The VAT numbers, the serial number, the invoice
# type and the certificate template are not here: a cut one would be wrong, so stock still refuses them.
CSR_TEXT_KEYS = ('org_unit_name', 'org_name', 'common_name', 'state_name', 'locality_name', 'location', 'industry')
MAX_CSR_VALUE_BYTES = 64
# Bound report precision by the native UBL unit-price precision (BR-KSA-EN16931-11).
PRINT_AMOUNT_MAX_DIGITS = 10
COMMERCIAL_REGISTRATION_SCHEME = 'CRN'
# What continues a word: the letters and digits, and the Arabic vowel marks, which a word class leaves out.
WORD_CHARACTER = r'[\w\u064b-\u0652\u0670]'


def cut_to_bytes(text, limit):
    """``text`` when its UTF-8 form fits in ``limit`` bytes, else its start, without a split character or a trailing space.

    An empty value, which stock gives for a missing address part, comes back as it is."""
    encoded = (text or '').encode()
    return text if len(encoded) <= limit else encoded[:limit].decode(errors='ignore').rstrip()


class ResCompany(models.Model):
    _inherit = 'res.company'

    # The root's name on every company of the establishment, maintained like ``liwan_establishment_vat_registered``: a
    # branch answers from its own row, because a branch-only session cannot read the root.
    liwan_establishment_name = fields.Char(
        compute='_compute_liwan_establishment_name', store=True, recursive=True, copy=False,
    )

    @api.depends('parent_id.liwan_establishment_name', 'name')
    def _compute_liwan_establishment_name(self):
        for company in self:
            parent = company.parent_id
            company.liwan_establishment_name = parent.liwan_establishment_name if parent else company.name

    @api.depends('name', 'liwan_establishment_name')
    @api.depends_context(SELLER_NAME_CONTEXT)
    def _compute_display_name(self):
        super()._compute_display_name()
        if self.env.context.get(SELLER_NAME_CONTEXT):
            for company in self:
                company.display_name = company._liwan_seller_name()

    def _liwan_seller_name(self):
        """The seller a sales document of this company names: the head office, then the branch unless its name says both.

        The name of the root counts in whole words: a branch called PLACE does not name the root ACE."""
        self.ensure_one()
        root_name = self.liwan_establishment_name
        named = re.search(f'(?<!{WORD_CHARACTER}){re.escape(root_name)}(?!{WORD_CHARACTER})', self.name)
        name = self.name if named else f'{root_name} - {self.name}'
        return cut_to_bytes(name, MAX_QR_VALUE_BYTES)

    def _liwan_seller_identifier(self):
        """``(scheme, number)`` of the seller: the identifier the company filled in, else its commercial registration.

        Stock derives the number of the ``TIN`` scheme from the VAT number, typed or not; a company that typed none names
        its registration, which ZATCA accepts for a seller while it does not accept a ``TIN``.
        """
        self.ensure_one()
        partner = self.partner_id.commercial_partner_id
        if self.company_registry and not partner.l10n_sa_edi_additional_identification_number:
            return COMMERCIAL_REGISTRATION_SCHEME, self.company_registry
        return (
            partner.l10n_sa_edi_additional_identification_scheme,
            self.env['account.edi.xml.ubl_21.zatca']._get_partner_party_identification_number(partner),
        )


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _liwan_sa_invoice_print_values(self):
        """Read-only, report-local prices before VAT and configured zero-rate reasons.

        The native base-line engine also supplies UBL. Recompute undiscounted projections instead of dividing by the
        discount factor: an inclusive price still needs its VAT removed when the discount is 100%. A separate unit
        projection keeps the unit price meaningful on a zero-quantity line. None of these dictionaries updates the move.
        """
        self.ensure_one()
        account_tax = self.env['account.tax']
        currency = self.currency_id
        increment = Decimal(str(currency.rounding))
        minimum_digits = max(2, currency.decimal_places)
        # The posted tax journal lines own global rounding allocation, just as they do in Saudi UBL. GCC's stored
        # price_total - price_subtotal can differ by a cent. Project only ordinary VAT rows with one shared tax base;
        # retention and special/prepayment rows keep their stock presentation.
        rounded_base_lines, _tax_lines = self._get_rounded_base_and_tax_lines()
        rounded_line_totals = {}
        for base_line in rounded_base_lines:
            record = base_line['record']
            details = base_line['tax_details']
            taxes_data = details['taxes_data']
            if not record or record.display_type != 'product' or base_line.get('special_type'):
                continue
            if any(item['tax'].l10n_sa_is_retention or item['tax'].amount_type != 'percent' for item in taxes_data):
                continue
            categories = {(item['tax'].amount, item['tax'].l10n_sa_exemption_reason_code) for item in taxes_data}
            if len(categories) > 1 or any(
                currency.compare_amounts(item['base_amount_currency'], details['total_excluded_currency'])
                for item in taxes_data
            ):
                continue
            vat_amount = sum(item['tax_amount_currency'] for item in taxes_data)
            rounded_line_totals[record.id] = {
                'vat_amount': vat_amount,
                'amount_included': details['total_excluded_currency'] + vat_amount,
            }
        quantity_digits = self.env['decimal.precision'].precision_get('Product Unit')
        percentage_digits = self.env['decimal.precision'].precision_get('Discount')

        def printed_decimal(value, digits):
            # Match ir.qweb.field.float: float_round followed by fixed-decimal formatting.
            return Decimal(f'{float_round(value, precision_digits=digits):.{digits}f}')

        def money(value):
            return (value / increment).quantize(Decimal('1'), rounding=ROUND_HALF_UP) * increment

        reason_field = account_tax._fields['l10n_sa_exemption_reason_code']
        reasons_ar = dict(reason_field._description_selection(self.with_context(lang='ar_001').env))
        reasons_en = dict(reason_field._description_selection(self.with_context(lang='en_US').env))
        values = {}
        for line in self.invoice_line_ids.filtered(lambda item: item.display_type == 'product'):
            discounted = self._prepare_product_base_line_for_taxes_computation(line)
            gross = {**discounted, 'discount': 0.0}
            unit = {**gross, 'quantity': 1.0}
            # Report-local projections remain unrounded even when native company rounding is per-line.
            for projection in (discounted, gross, unit):
                account_tax._add_tax_details_in_base_line(projection, self.company_id, rounding_method='round_globally')
            price_unit = unit['tax_details']['raw_total_excluded_currency']
            gross_amount = gross['tax_details']['raw_total_excluded_currency']
            discount_amount = account_tax._get_discount_amount_without_tax(discounted, self.company_id, gross_amount)
            if not line.discount:
                discount_amount = 0.0
            quantity = printed_decimal(line.quantity, quantity_digits)
            factor = 1 - printed_decimal(line.discount, percentage_digits) / 100
            target_net = money(Decimal(str(line.price_subtotal)))
            target_gross = money(Decimal(str(gross_amount)))
            target_discount = money(Decimal(str(discount_amount)))
            units = {digits: printed_decimal(price_unit, digits) for digits in range(minimum_digits, PRINT_AMOUNT_MAX_DIGITS + 1)}
            discounts = {digits: printed_decimal(discount_amount, digits) for digits in units}
            unit_price_digits = discount_amount_digits = PRINT_AMOUNT_MAX_DIGITS
            # Minimize combined precision without inventing balancing amounts. Use the exact printed decimals so
            # half-cent boundaries, monetary subtraction and the percentage all describe the same native subtotal.
            for unit_digits, discount_digits in sorted(
                ((u, d) for u in units for d in discounts), key=lambda pair: (sum(pair), pair[0]),
            ):
                extension = units[unit_digits] * quantity
                shown_discount = discounts[discount_digits]
                if discount_amount > 0 and quantity > 0 and shown_discount == 0:
                    continue
                if (
                    money(extension) == target_gross
                    and money(shown_discount) == target_discount
                    and money(extension * factor) == target_net
                    and money(extension - shown_discount) == target_net
                ):
                    unit_price_digits, discount_amount_digits = unit_digits, discount_digits
                    break
            reasons = []
            for tax in line.tax_ids.flatten_taxes_hierarchy():
                code = tax.l10n_sa_exemption_reason_code
                if tax.amount == 0 and code and code not in {reason[0] for reason in reasons}:
                    reasons.append((code, reasons_ar[code], reasons_en[code]))
            values[line.id] = {
                'price_unit_excluded': price_unit,
                'unit_price_digits': unit_price_digits,
                'discount_amount_excluded': discount_amount,
                'discount_amount_digits': discount_amount_digits,
                'tax_reasons': reasons,
                **rounded_line_totals.get(line.id, {
                    'vat_amount': line.l10n_gcc_invoice_tax_amount, 'amount_included': line.price_total,
                }),
            }
        return values

    @api.depends('edi_document_ids.state', 'edi_document_ids.attachment_id')
    def _compute_qr_code_str(self):
        """A document ZATCA accepted keeps the QR code it was accepted with. Stock does so for a standard invoice only and
        builds the code of a simplified one again from the data of today."""
        others = self.browse()
        for move in self:
            if code := move._liwan_accepted_qr_code():
                move.l10n_sa_qr_code_str = code
            else:
                others |= move
        super(AccountMove, others.with_context(**{SELLER_NAME_CONTEXT: True}))._compute_qr_code_str()

    def _liwan_accepted_qr_code(self):
        """The QR code inside the stored XML that ZATCA accepted for this document, ``None`` for any other document."""
        self.ensure_one()
        document = zatca_document(self)
        accepted_xml = document.state == 'sent' and document.attachment_id.with_context(bin_size=False).raw
        if self.state == 'draft' or not accepted_xml:
            return None
        nodes = etree.fromstring(accepted_xml).xpath('//*[local-name()="ID"][text()="QR"]/following-sibling::*/*')
        return nodes[0].text if nodes else None


class AccountJournal(models.Model):
    _inherit = 'account.journal'

    def _l10n_sa_prepare_compliance_xml(self, xml_name, xml_raw, certificate, signature):
        """The files ZATCA checks at onboarding: both the XML and the QR code built from it name the seller."""
        journal = self.with_context(**{SELLER_NAME_CONTEXT: True})
        return super(AccountJournal, journal)._l10n_sa_prepare_compliance_xml(xml_name, xml_raw, certificate, signature)


class AccountEdiXmlUbl21Zatca(models.AbstractModel):
    _inherit = 'account.edi.xml.ubl_21.zatca'

    def _get_party_node(self, vals):
        node = super()._get_party_node(vals)
        if vals['role'] != 'supplier':
            return node
        company = vals['company']
        name = {'_text': company._liwan_seller_name()}
        node['cac:PartyName']['cbc:Name'] = name
        node['cac:PartyLegalEntity']['cbc:RegistrationName'] = name
        if node['cac:PartyTaxScheme']:
            node['cac:PartyTaxScheme']['cbc:RegistrationName'] = name
        scheme, number = company._liwan_seller_identifier()
        if number:
            node['cac:PartyIdentification'] = {'cbc:ID': {'_text': number, 'schemeID': scheme}}
        return node


class CertificateCertificate(models.Model):
    _inherit = 'certificate.certificate'

    @api.model
    def _l10n_sa_get_csr_vals(self, journal):
        values = super()._l10n_sa_get_csr_vals(journal)
        for key in CSR_TEXT_KEYS:
            values[key]['value'] = cut_to_bytes(values[key]['value'], MAX_CSR_VALUE_BYTES)
        return values
