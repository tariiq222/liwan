# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64

from odoo import fields, models
from odoo.tools.image import image_data_uri

from odoo.addons.liwan_finance.serializers.zatca import ZATCA_FORMAT_CODE


class AccountMove(models.Model):
    _inherit = 'account.move'

    # Set only by the fiscal year-end close (controllers/finance_closing.py); never editable through the API.
    # Consumers of P&L actuals (reports, budgets) leave the moves with this year set out.
    liwan_closing_year = fields.Integer(string='Year-end closing of fiscal year', readonly=True, copy=False, index=True)

    _closing_year_unique = models.UniqueIndex(
        '(company_id, liwan_closing_year) WHERE liwan_closing_year != 0',
        'A company has one year-end closing entry per fiscal year.',
    )

    def _liwan_detail_extras(self):
        """What an installed bridge adds to the wire shape of this document's record page, as ``{key: value}``."""
        self.ensure_one()
        return {}

    def _liwan_sends_zatca(self):
        """Whether its journal sends this document to ZATCA: the journal carries the format and the format covers it
        (``account.edi.format._liwan_zatca_covers``)."""
        self.ensure_one()
        return any(
            edi_format.code == ZATCA_FORMAT_CODE and edi_format._liwan_zatca_covers(self)
            for edi_format in self.journal_id.edi_format_ids
        )

    def _liwan_credited_invoice(self):
        """The customer invoice this credit note reverses; empty for any other document.

        Stock reverses a credit note into an invoice (``TYPE_REVERSE_MAP``, account/models/account_move.py:59): that
        one is a new invoice, not a credit note, and credits nothing.
        """
        self.ensure_one()
        origin = self.reversed_entry_id
        if self.move_type == 'out_refund' and origin.move_type == 'out_invoice':
            return origin
        return self.env['account.move']

    def _liwan_credited_taxes(self):
        """The taxes of the invoice this credit note reverses: what a line typed on this document may carry while its
        establishment is not registered for VAT."""
        return self._liwan_credited_invoice().invoice_line_ids.tax_ids

    def _post(self, soft=True):
        """Post, once no sales line of an establishment not registered for VAT carries a tax it does not keep.

        The constraint on ``account.move.line.tax_ids`` sees a write of the taxes only: a draft taxed while the
        establishment was registered would otherwise post with its VAT after it left the registration.
        """
        self.invoice_line_ids._liwan_require_kept_taxes()
        return super()._post(soft)

    def _liwan_zatca_qr_data_uri(self):
        """The ZATCA QR of a Saudi invoice as an inline PNG, so the PDF never fetches /report/barcode."""
        self.ensure_one()
        png = self.env['ir.actions.report'].barcode('QR', self.l10n_sa_qr_code_str, width=200, height=200)
        return image_data_uri(base64.b64encode(png))
