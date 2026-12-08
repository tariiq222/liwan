# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .payroll_finance_settings import ACCOUNT_KEYS, account_field

# The payroll entries that book one person's pay. A payment entry names the run only, and stays as it is.
NAMED_ORIGINS = ('run', 'eos_provision')


class LiwanFinanceLinePayload(models.AbstractModel):
    """A payroll item reads to a caller without ``hr.payroll.read`` as its run and account role, never a person."""

    _inherit = 'liwan.finance.line.payload'

    @api.model
    def _liwan_line_scope(self):
        """The payroll entries and the capability that reads one person's amount."""
        return [('liwan_payroll_origin', 'in', NAMED_ORIGINS)], 'hr.payroll.read'

    @api.model
    def _liwan_line_labels(self, lines):
        labels = super()._liwan_line_labels(lines)
        roles = {}
        for line in self._liwan_line_hidden(lines):
            move = self._liwan_line_move(line)
            if move.company_id.id not in roles:
                settings = self.env['liwan.hr.payroll.finance.settings']._liwan_for_company(move.company_id)
                roles[move.company_id.id] = {
                    settings[account_field(key)]: key for key in ACCOUNT_KEYS if settings[account_field(key)]}
            role = roles[move.company_id.id].get(line.account_id)
            labels[line] = f'{move.ref or move.name} {role.replace("_", " ")}' if role else (move.ref or move.name)
        return labels
