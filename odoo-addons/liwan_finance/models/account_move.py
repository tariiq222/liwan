# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64

from odoo import api, fields, models
from odoo.tools.image import image_data_uri

from odoo.addons.liwan_finance.models.posting_gate import (
    PostingKind,
    PostingRefused,
    accounting_date,
    is_period_locked,
)
from odoo.addons.liwan_finance.serializers.zatca import ZATCA_FORMAT_CODE

MOVE_TYPE_KINDS = {
    'out_invoice': 'customer_invoice', 'out_receipt': 'customer_invoice', 'out_refund': 'customer_credit_note',
    'in_invoice': 'vendor_bill', 'in_receipt': 'vendor_bill', 'in_refund': 'vendor_credit_note', 'entry': 'entry',
}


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

    @api.model
    def _liwan_posting_kinds(self):
        """The origins of a posted entry, ``{name: PostingKind}``; an addon with an origin of its own adds it through super.

        A user kind is refused in a locked period. A system kind is posted by Odoo for a user action and keeps Odoo's
        behaviour (the accounting date moves to the first open day).
        """
        kinds = [PostingKind(name) for name in (*MOVE_TYPE_KINDS.values(), 'payment', 'bank_statement_line', 'asset', 'closing')]
        kinds += [PostingKind(name, system=True) for name in ('exchange_difference', 'cash_basis', 'gateway_payment')]
        return {kind.name: kind for kind in kinds}

    def _liwan_as_posting_kind(self, name):
        """These moves, posted in the context of the registered kind ``name`` (an origin that leaves no stored trace
        before the post). The gate checks the kind against the registry, so a name sent from outside never counts."""
        return self.with_context(liwan_posting_kind=self._liwan_posting_kinds()[name])

    def _liwan_posting_kind(self):
        """The kind of this move: the one its caller marked, else what its stored facts say it is."""
        self.ensure_one()
        kinds = self._liwan_posting_kinds()
        marked = self.env.context.get('liwan_posting_kind')
        if marked is not None:
            if marked not in kinds.values():
                raise PostingRefused(self.env._('Unknown posting kind.'), 'invalid')
            return marked
        if self.tax_cash_basis_rec_id:
            return kinds['cash_basis']
        if self.reversed_entry_id and self.reversed_entry_id._liwan_posting_kind().system:
            return self.reversed_entry_id._liwan_posting_kind()  # the reversal of a rate difference or cash basis entry
        if self.origin_payment_id:
            return self.origin_payment_id._liwan_posting_kind()
        if self.statement_line_id:
            return kinds['bank_statement_line']
        if self.move_type == 'entry' and self.line_ids.asset_id:
            return kinds['asset']
        if self.liwan_closing_year:
            return kinds['closing']
        return kinds[MOVE_TYPE_KINDS[self.move_type]]

    def _liwan_require_postable(self, soft=False):
        """Refuse the posting of a move whose kind is not a system one when a lock date covers its accounting date.

        A soft post leaves a move dated after today to the cron that posts it on its date, as stock does, and the
        gate sees it again then.
        """
        today = fields.Date.context_today(self)
        for move in self:
            day = accounting_date(move)
            if move._liwan_posting_kind().system or (soft and day > today):
                continue
            if is_period_locked(day, move.journal_id, move._affect_tax_report(), company=move.company_id):
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=day), 'period_locked', 'date',
                )

    def _post(self, soft=True):
        """Post, once the gate lets every move through and no sales line of an establishment not registered for VAT
        carries a tax it does not keep.

        The constraint on ``account.move.line.tax_ids`` sees a write of the taxes only: a draft taxed while the
        establishment was registered would otherwise post with its VAT after it left the registration.
        """
        self._liwan_require_postable(soft)
        self.invoice_line_ids._liwan_require_kept_taxes()
        return super()._post(soft)

    def _liwan_is_asset_linked_entry(self):
        """True when this journal entry is a fixed-asset depreciation/disposal move or its reversal.

        Checks ``account.move.line.asset_id`` across the move and its reversal chain as well as live
        ``account.asset.line`` links so both sides of a reversed depreciation entry remain protected from manual
        entry reset-to-draft even after ``asset_line.move_id`` is cleared or the asset is reset to draft.
        """
        self.ensure_one()
        if self.move_type != 'entry':
            return False
        related = self | self.reversed_entry_id | self.reversal_move_ids
        if any(line.asset_id for line in related.line_ids):
            return True
        return bool(self.env['account.asset.line'].search(
            [('move_id', 'in', related.ids), ('type', 'in', ('depreciate', 'remove'))], limit=1,
        ))

    def _liwan_zatca_qr_data_uri(self):
        """The ZATCA QR of a Saudi invoice as an inline PNG, so the PDF never fetches /report/barcode."""
        self.ensure_one()
        png = self.env['ir.actions.report'].barcode('QR', self.l10n_sa_qr_code_str, width=200, height=200)
        return image_data_uri(base64.b64encode(png))
