# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One seller identity on a Saudi sales document: the XML, the QR code and the print name the head office with the branch,
the same VAT number and the same commercial registration.

Stock names the company of the document alone, which for a branch is not the taxpayer registered with ZATCA. The stock
overrides below and when to remove them are entry 10 of ``docs/odoo-update-assessment.md``, section 9.
"""
from odoo import api, fields, models

# Set around the stock code that writes the seller into a QR code: there ``res.company.display_name`` is the seller name.
SELLER_NAME_CONTEXT = 'liwan_zatca_seller_name'
# A QR code writes the length of a value in one byte.
MAX_QR_VALUE_BYTES = 255
# The free text of a certificate request, cut to the length stock accepts. The VAT numbers, the serial number, the invoice
# type and the certificate template are not here: a cut one would be wrong, so stock still refuses them.
CSR_TEXT_KEYS = ('org_unit_name', 'org_name', 'common_name', 'state_name', 'locality_name', 'location', 'industry')
MAX_CSR_VALUE_BYTES = 64
COMMERCIAL_REGISTRATION_SCHEME = 'CRN'


def cut_to_bytes(text, limit):
    """``text`` when its UTF-8 form fits in ``limit`` bytes, else its start, without a split character or a trailing space."""
    encoded = text.encode()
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
        """The seller a sales document of this company names: the head office, then the branch unless its name says both."""
        self.ensure_one()
        root_name = self.liwan_establishment_name
        name = self.name if root_name in self.name else f'{root_name} - {self.name}'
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

    def _compute_qr_code_str(self):
        super(AccountMove, self.with_context(**{SELLER_NAME_CONTEXT: True}))._compute_qr_code_str()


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
