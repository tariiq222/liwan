# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError, LockError

from odoo.addons.liwan_api.controllers.common import ApiError

LINE = 'liwan.hr.expense.line'


class HrExpenseAttachment(models.Model):
    """Receipts: a file on an expense line is added, changed and removed by the claimant while the claim is a draft only."""

    _inherit = 'ir.attachment'

    @api.model
    def _liwan_expense_attachment_guard(self, model, res_id, public=False):
        if model != LINE or not res_id or self.env.is_superuser():
            return
        if public:
            raise AccessError(self.env._('Receipts cannot be public.'))
        line = self.env[LINE].browse(res_id).exists()
        if not line:
            raise AccessError(self.env._('The expense line does not exist.'))
        claim = line.claim_id
        try:
            claim.lock_for_update(allow_referencing=True)
        except LockError:
            raise ApiError(409, 'conflict', 'another change to this claim is in progress; try again') from None
        claim.invalidate_recordset()
        if claim.state != 'draft' or not claim._liwan_is_claimant():
            raise AccessError(self.env._('Receipts change only while the claim is the claimant\'s own draft.'))

    @api.model_create_multi
    def create(self, vals_list):
        defaults = self.default_get(['res_model', 'res_id', 'public'])
        prepared = [{**defaults, **vals} for vals in vals_list]
        for vals in prepared:
            self._liwan_expense_attachment_guard(vals.get('res_model'), vals.get('res_id'), vals.get('public', False))
        return super().create(prepared)

    def write(self, vals):
        for attachment in self:
            self._liwan_expense_attachment_guard(attachment.res_model, attachment.res_id, vals.get('public', attachment.public))
            self._liwan_expense_attachment_guard(
                vals.get('res_model', attachment.res_model), vals.get('res_id', attachment.res_id),
                vals.get('public', attachment.public),
            )
        return super().write(vals)

    def unlink(self):
        for attachment in self:
            self._liwan_expense_attachment_guard(attachment.res_model, attachment.res_id)
        return super().unlink()
