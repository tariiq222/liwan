# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanFinanceLinePayload(models.AbstractModel):
    """What a journal item another application books says to the caller reading it (extension point).

    Nothing by default: every line keeps its own name, partner and amount. A bridge addon whose application books
    the item overrides ``_liwan_line_labels`` through ``super()``, like ``liwan.hr.payroll.finance.link``: a labelled
    line is then read under that label, without a partner, and the lines of one accounting fact are summed into one,
    so the reader sees the account or cost-center total and never the item of one person.
    """

    _name = 'liwan.finance.line.payload'
    _description = 'LiwanOS finance line payload'

    @api.model
    def _liwan_line_labels(self, lines):
        """``{line: label}`` of the lines this caller must not read item by item; empty by default."""
        return {}

    @api.model
    def _liwan_line_guards(self, lines):
        """``{line: (group, label)}``: the labelled lines and the accounting fact they are summed under.

        The group is the item's document, its account and its cost center, so the expense of one account booked to one
        cost center is one line whatever its detail; its sum is the total the caller may read.
        """
        labels = self._liwan_line_labels(lines)
        guards = {}
        for line in lines:
            if line not in labels:
                continue
            document = line.move_line_id.move_id if line._name == 'account.analytic.line' else line.move_id
            cost_center = line.account_id.id if line._name == 'account.analytic.line' else tuple(
                sorted((line.analytic_distribution or {}).items()),
            )
            guards[line] = ((document.id, line.account_id.id, cost_center), labels[line])
        return guards
