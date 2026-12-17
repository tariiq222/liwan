# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LiwanFinanceBankProposal(models.Model):
    """A reconciliation rule proposed for a bank statement line, waiting for a person to confirm or reject it.

    One fact only: which rule suits which line and what became of the proposal. The accounting lines the rule would book
    are computed from the rule and the line when they are shown or booked (``bank_rule_engine``), never stored, so a
    changed rule never leaves a stale preview behind. A line has at most one pending proposal; a rejection is kept so the
    same rule is not proposed for that line again. Only the matching of a statement (``auto-reconcile``), the confirm and
    reject routes and the switch of ``auto_match_scope`` write rows.
    """
    _name = 'liwan.finance.bank.proposal'
    _description = 'LiwanOS bank reconciliation proposal'
    _liwan_scope = 'company'
    _order = 'id desc'

    company_id = fields.Many2one('res.company', related='statement_line_id.company_id', store=True, index=True)
    statement_line_id = fields.Many2one('account.bank.statement.line', required=True, index=True, ondelete='cascade')
    reconcile_model_id = fields.Many2one('account.reconcile.model', required=True, index=True, ondelete='cascade')
    state = fields.Selection(
        [('pending', 'Pending'), ('confirmed', 'Confirmed'), ('rejected', 'Rejected')], required=True, default='pending', index=True,
    )
    decided_by_id = fields.Many2one('res.users', readonly=True)
    decided_at = fields.Datetime(readonly=True)
    rejection_reason = fields.Char()

    _one_pending_per_line = models.UniqueIndex(
        '(statement_line_id) WHERE state = \'pending\'', 'a bank line has one pending proposal',
    )
    _one_rejection_per_line_rule = models.UniqueIndex(
        '(statement_line_id, reconcile_model_id) WHERE state = \'rejected\'', 'a rule is rejected once for a bank line',
    )

    def _liwan_decide(self, state, reason=False):
        """Close the proposal as ``confirmed`` or ``rejected`` by the caller, now."""
        self.write({
            'state': state, 'decided_by_id': self.env.uid, 'decided_at': fields.Datetime.now(), 'rejection_reason': reason,
        })
