# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from odoo.addons.liwan_finance.models.posting_gate import PostingKind
from odoo.addons.liwan_finance.models.posting_source import SourceAdapter, source_kind

EXPENSES = ('hr.enabled', 'hr.expenses')
CUSTODY = ('hr.enabled', 'hr.custody')
ORIGIN_FIELD = 'liwan_expense_origin'
# (kind, policy, family, source relation, origin, permission, features): a claim books an entry and a payment, a custody
# its issue, a custody return the money coming back. Each payment kind has its own relation: one payment per source.
SOURCES = (
    ('expense_receipt', 'expense_entry', 'entries', 'liwan_expense_claim_id', 'receipt', 'hr.expenses.post', EXPENSES),
    ('expense_payment', 'expense_payment', 'payments', 'liwan_expense_claim_id', 'payment', 'hr.expenses.post', EXPENSES),
    ('custody_issue', 'expense_payment', 'payments', 'liwan_custody_id', 'custody_issue', 'hr.custody.manage', CUSTODY),
    ('custody_return', 'expense_payment', 'payments', 'liwan_custody_return_id', 'custody_return', 'hr.custody.manage', CUSTODY),
)


def source_link(comodel):
    return fields.Many2one(comodel, copy=False, index='btree_not_null', ondelete='restrict')


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    liwan_expense_claim_id = source_link('liwan.hr.expense.claim')
    liwan_custody_id = source_link('liwan.hr.custody')
    liwan_custody_return_id = source_link('liwan.hr.custody.return')
    liwan_source_digest = fields.Char(copy=False)
    _claim_unique = models.Constraint('UNIQUE(liwan_expense_claim_id)', 'Only one payment per expense claim.')
    _custody_unique = models.Constraint('UNIQUE(liwan_custody_id)', 'Only one issue payment per custody.')
    _return_unique = models.Constraint('UNIQUE(liwan_custody_return_id)', 'Only one payment per custody return.')


class AccountMove(models.Model):
    _inherit = 'account.move'

    liwan_expense_claim_id = source_link('liwan.hr.expense.claim')
    liwan_custody_id = source_link('liwan.hr.custody')
    liwan_custody_return_id = source_link('liwan.hr.custody.return')
    liwan_source_digest = fields.Char(copy=False)
    liwan_expense_origin = fields.Selection(
        [('receipt', 'Expense claim'), ('payment', 'Expense payment'), ('custody_issue', 'Custody issue'),
         ('custody_return', 'Custody return')],
        string='Expense origin', copy=False, readonly=True, index='btree_not_null',
    )
    _claim_unique = models.Constraint('UNIQUE(liwan_expense_claim_id, liwan_expense_origin)', 'Duplicate expense entry.')

    def _liwan_posting_kinds(self):
        kinds = super()._liwan_posting_kinds()
        for name, policy, family, relation, origin, permission, features in SOURCES:
            adapter = SourceAdapter(relation, ORIGIN_FIELD, origin, permission, features)
            kinds[name] = PostingKind(name, policy=policy, family=family, adapter=adapter)
        return kinds

    def _liwan_posting_kind(self):
        return source_kind(self) or super()._liwan_posting_kind()
