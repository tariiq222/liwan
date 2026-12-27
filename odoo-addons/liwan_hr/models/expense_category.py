# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError

# The categories every company starts with, in the tenant's default language like the seeded warning types:
# (code, name). The tenant renames, adds and archives; a code marks a seeded row so a re-run never duplicates one.
SEEDED_CATEGORIES = (
    ('travel', 'سفر'),
    ('accommodation', 'إقامة'),
    ('meals', 'وجبات'),
    ('transport', 'مواصلات'),
    ('fuel', 'وقود'),
    ('supplies', 'مستلزمات مكتبية'),
    ('communications', 'اتصالات'),
    ('other', 'مصروفات أخرى'),
)


class LiwanHrExpenseCategory(models.Model):
    """One kind of expense of a company (travel, meals, ...); a claim line names one."""

    _name = 'liwan.hr.expense.category'
    _inherit = ['liwan.hr.expense.revisioned']
    _description = 'LiwanOS HR expense category'
    _liwan_scope = 'company'
    _order = 'sequence, id'
    # It overrides the receipt policy, which is an approval setting itself (``liwan.hr.expense.settings``), for the
    # expenses its name covers while it is active.
    _liwan_approval_fields = frozenset({'name', 'requires_receipt'})

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='cascade', default=lambda self: self.env.company,
    )
    name = fields.Char(required=True)
    # Set on the seeded categories only, so a re-run of the seed never duplicates one a tenant renamed.
    code = fields.Char(readonly=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    # Overrides the company receipt policy for this category; empty follows the policy.
    requires_receipt = fields.Selection([('required', 'Required'), ('not_required', 'Not required')])

    _code_unique = models.Constraint('UNIQUE(company_id, code)', 'a company has one expense category per seeded code')
    _name_unique = models.Constraint('UNIQUE(company_id, name)', 'a company has one expense category per name')

    def _liwan_approval_matters(self, changes):
        """While a category of the company, or of the one it moves to, carries a receipt rule, archived or not, another category
        or name is a way round it."""
        companies = self.company_id | changes.get('company_id', (None, self.company_id))[1]
        return 'requires_receipt' in changes or bool(self.with_context(active_test=False).search_count([
            ('company_id', 'in', companies.ids), ('requires_receipt', '!=', False),
        ], limit=1))

    def _liwan_finance_view(self):
        """The accounting block of the answer: none without the finance bridge, which overrides it."""
        return

    @api.model
    def _liwan_require_config(self, company):
        if not self._liwan_can('hr.expenses.config', company):
            raise AccessError(self.env._('forbidden'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            self._liwan_require_config(self.env.company)
            if any(vals.get('company_id', self.env.company.id) != self.env.company.id or 'code' in vals
                   for vals in vals_list):
                raise AccessError(self.env._('expense categories belong to the current company'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser():
            self._liwan_require_config(self.env.company)
            if any(row.company_id != self.env.company for row in self) or {'company_id', 'code'} & set(vals):
                raise AccessError(self.env._('expense categories belong to the current company'))
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser():
            raise AccessError(self.env._('expense categories are archived, never deleted'))
        return super().unlink()

    @api.model
    def _liwan_seed(self, company):
        """Give ``company`` the seeded categories it does not have yet, matched by code; safe to repeat."""
        have = set(self.with_context(active_test=False).search([('company_id', '=', company.id)]).mapped('code'))
        self.create([
            {'company_id': company.id, 'code': code, 'name': name, 'sequence': (index + 1) * 10}
            for index, (code, name) in enumerate(SEEDED_CATEGORIES) if code not in have
        ])
