# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every stored field that names an account either refuses the archive of the account or says here why it does not."""
from odoo.tests import TransactionCase, tagged

# Fields of modules that are not installed are left out of the comparison, so the list may name them.
EXEMPT = {
    ('account.analytic.line', 'general_account_id'): 'computed from the entry line the cost comes from',
    ('account.check.deposit', 'in_hand_check_account_id'): 'a document: computed from a payment method of its journal, which blocks itself',
    ('account.payment', 'destination_account_id'): 'a document: posting a draft on an archived account is refused',
    ('account.payment', 'outstanding_account_id'): 'a document: posting a draft on an archived account is refused',
    ('account.payment.withholding.line', 'account_id'): 'a line of a payment document: its default is the withholding base account of the company',
    ('account.tax.group', 'advance_tax_payment_account_id'): 'read only by the tax closing entry of Odoo Enterprise',
    ('account.tax.group', 'tax_payable_account_id'): 'read only by the tax closing entry of Odoo Enterprise',
    ('account.tax.group', 'tax_receivable_account_id'): 'read only by the tax closing entry of Odoo Enterprise',
    ('liwan.finance.fx.revaluation.line', 'account_id'): 'the record of a revaluation already made',
    ('mis.budget.by.account.item', 'account_id'): 'a budget figure: nothing posts from it',
    ('res.company', 'account_default_pos_receivable_account_id'): 'read only by the point of sale, which is not installed',
    ('res.company', 'account_production_wip_account_id'): 'read only by manufacturing, which is not installed',
    ('res.company', 'account_production_wip_overhead_account_id'): 'read only by manufacturing, which is not installed',
    ('res.company', 'price_difference_account_id'): 'nothing reads it: the product and its category hold the account',
}


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceAccountUses(TransactionCase):

    def test_every_stored_account_field_is_a_use_or_exempt(self):
        stored = {
            (name, field.name) for name in self.registry for field in self.env[name]._fields.values()
            if field.type == 'many2one' and field.comodel_name == 'account.account' and field.store
            and self.env[name]._auto and not (self.env[name]._abstract or self.env[name]._transient)
        }
        uses = {(use.model, name) for use in self.env['account.account']._liwan_account_uses() for name in use.fields}
        self.assertGreater(len(stored), len(EXEMPT))
        self.assertEqual(stored - uses - set(EXEMPT), set(), 'add the field to _liwan_account_uses or to EXEMPT with its reason')
        self.assertEqual(uses & set(EXEMPT), set())
