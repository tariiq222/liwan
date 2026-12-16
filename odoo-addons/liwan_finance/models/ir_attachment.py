# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Evidence travels with a draft. Protect both ends of a relink before changing the attachment."""
from odoo import api, models

from .approval_control import guard_edit


class FinanceAttachment(models.Model):
    _inherit = 'ir.attachment'

    def _liwan_guard_finance_evidence(self, model, target):
        if not target or model not in ('account.move', 'account.move.line', 'account.payment'):
            return
        documents = self.env[model].browse(target).exists()
        if model == 'account.move.line':
            documents = documents.move_id
        guard_edit(documents.filtered(lambda doc: doc.state == 'draft'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._liwan_guard_finance_evidence(vals.get('res_model', self.env.context.get('default_res_model')),
                                              vals.get('res_id', self.env.context.get('default_res_id')))
        return super().create(vals_list)

    def write(self, vals):
        for record in self:
            self._liwan_guard_finance_evidence(record.res_model, record.res_id)
            if 'res_model' in vals or 'res_id' in vals:
                self._liwan_guard_finance_evidence(vals.get('res_model', record.res_model), vals.get('res_id', record.res_id))
        return super().write(vals)

    def unlink(self):
        for record in self:
            self._liwan_guard_finance_evidence(record.res_model, record.res_id)
        return super().unlink()
