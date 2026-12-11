# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from odoo.addons.liwan_finance.serializers.zatca import ZATCA_FORMAT_CODE


class AccountEdiDocument(models.Model):
    _inherit = 'account.edi.document'

    # Written only by the manual ZATCA send (models/zatca_service.py), which spaces and counts the retries.
    liwan_zatca_retry_count = fields.Integer(string='Manual ZATCA retries', default=0, readonly=True, copy=False)
    liwan_zatca_last_attempt_at = fields.Datetime(string='Last manual ZATCA send', readonly=True, copy=False)
    # The ZATCA environment the document was created in, stamped once by ``create`` (the selection mirrors the company's
    # ``l10n_sa_api_mode``). A document is only ever sent to that environment: the stamp is what keeps a sandbox or
    # simulation document, accepted there, from ever reaching a later environment.
    liwan_zatca_environment = fields.Selection(
        [('sandbox', 'Sandbox'), ('preprod', 'Simulation'), ('prod', 'Production')],
        string='ZATCA environment', readonly=True, copy=False,
    )

    @api.model_create_multi
    def create(self, vals_list):
        """Stamp each ZATCA document with the environment its company is in when stock creates it (``account.move._post``).

        Stock creates the document at posting and unlinks a waiting one when the invoice returns to draft, so the stamp
        lives exactly as long as the submission it belongs to.
        """
        for vals in vals_list:
            if self.env['account.edi.format'].browse(vals.get('edi_format_id')).code == ZATCA_FORMAT_CODE:
                move = self.env['account.move'].browse(vals['move_id'])
                vals['liwan_zatca_environment'] = move.company_id._liwan_zatca_runtime_mode()
        return super().create(vals_list)
