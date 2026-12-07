# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .payroll_finance_settings import ACCOUNT_KEYS, account_field

# The payroll entries that book one person's pay. A payment entry names the run only, and stays as it is.
NAMED_ORIGINS = ('run', 'eos_provision')


class LiwanFinanceLinePayload(models.AbstractModel):
    """A payroll item reads to a caller without ``hr.payroll.read`` as its run and account role, never a person."""

    _inherit = 'liwan.finance.line.payload'

    @api.model
    def _liwan_line_labels(self, lines):
        labels = super()._liwan_line_labels(lines)
        access, roles = self.env['liwan.access.service'], {}
        for line in lines:
            move = line.move_line_id.move_id if line._name == 'account.analytic.line' else line.move_id
            if move.liwan_payroll_origin not in NAMED_ORIGINS or access._liwan_has_capability(
                self.env.user, 'hr.payroll.read', company=move.company_id,
            ):
                continue
            if move.company_id.id not in roles:
                settings = self.env['liwan.hr.payroll.finance.settings']._liwan_for_company(move.company_id)
                roles[move.company_id.id] = {
                    settings[account_field(key)]: key for key in ACCOUNT_KEYS if settings[account_field(key)]
                }
            role = roles[move.company_id.id].get(line.account_id)
            labels[line] = f'{move.ref or move.name} {role.replace("_", " ")}' if role else (move.ref or move.name)
        return labels
