# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanFinanceLinePayload(models.AbstractModel):
    """What a journal item another application books says to the caller reading it (extension point).

    Nothing by default: every line keeps its own name, partner and amount. A bridge addon whose application books
    the item declares it in ``_liwan_line_scope`` and overrides ``_liwan_line_labels`` through ``super()``, like
    ``liwan.hr.payroll.finance.link``: a labelled line is then read under that label, without a partner, and the
    lines of one accounting fact are summed into one, so the reader sees the account or cost-center total and never
    the item of one person. A report that sums in SQL asks ``_liwan_line_hidden_items`` for the items it hides.
    """

    _name = 'liwan.finance.line.payload'
    _description = 'LiwanOS finance line payload'

    @api.model
    def _liwan_line_scope(self):
        """``(domain, capability)`` of the entries this caller may read only as a total; ``None`` by default.

        The domain is written on ``account.move`` and names the entries the bridge application books; a caller
        without ``capability`` in the entry's company reads their items summed, without a partner.
        """

    @api.model
    def _liwan_line_move(self, line):
        """The entry ``line`` belongs to (an analytic line reaches it through its journal item)."""
        return line.move_line_id.move_id if line._name == 'account.analytic.line' else line.move_id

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
            cost_center = line.account_id.id if line._name == 'account.analytic.line' else tuple(
                sorted((line.analytic_distribution or {}).items()),
            )
            guards[line] = ((self._liwan_line_move(line).id, line.account_id.id, cost_center), labels[line])
        return guards

    @api.model
    def _liwan_hidden_moves(self, moves):
        """``moves`` minus the ones this caller may read item by item, its company's capability deciding."""
        scope = self._liwan_line_scope()
        if scope is None or not moves:
            return moves.browse()
        fragment, capability = scope
        access, readable, hidden = self.env['liwan.access.service'], {}, moves.browse()
        for move in moves.filtered_domain(fragment):
            if move.company_id.id not in readable:
                readable[move.company_id.id] = access._liwan_has_capability(self.env.user, capability, company=move.company_id)
            if not readable[move.company_id.id]:
                hidden |= move
        return hidden

    @api.model
    def _liwan_line_hidden(self, lines):
        """``lines`` minus the ones this caller may read item by item."""
        moves = self.env['account.move'].concat(*(self._liwan_line_move(line) for line in lines))
        hidden = self._liwan_hidden_moves(moves)
        return lines.filtered(lambda line: self._liwan_line_move(line) in hidden)

    @api.model
    def _liwan_line_hidden_items(self, domain):
        """The journal items of ``domain`` this caller may read only as a total, without reading them one by one."""
        scope = self._liwan_line_scope()
        hidden = self._liwan_hidden_moves(self.env['account.move'].search(scope[0])) if scope else self.env['account.move']
        if not hidden:
            return self.env['account.move.line']
        return self.env['account.move.line'].search(domain + [('move_id', 'in', hidden.ids)])
