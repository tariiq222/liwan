# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class AccountJournal(models.Model):
    _inherit = 'account.journal'

    @api.depends('company_id.liwan_establishment_vat_registered')
    def _compute_compatible_edi_ids(self):
        super()._compute_compatible_edi_ids()

    @api.depends('company_id.liwan_establishment_vat_registered')
    def _compute_edi_format_ids(self):
        """The ZATCA format follows the establishment's VAT registration (``account.edi.format._is_compatible_with_journal``).

        Stock recomputes the link from the journal's type and company only; with this dependency, registering for VAT
        attaches the format to the sale journals of the root and its branches and leaving the registration removes it,
        except from a journal that issued ZATCA documents.
        """
        super()._compute_edi_format_ids()
