# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .expense_constants import EXPENSE_CAPABILITIES, KIND
from .expense_custody import OPEN_STATES
from odoo.addons.liwan_api.controllers.common import ApiError

CLAIM_APPROVALS = ('off', 'manager', 'process')
RECEIPT_POLICIES = ('off', 'above_amount', 'always')
CUSTODY_MODES = ('off', 'on')
DEFAULT_CLAIM_APPROVAL = 'manager'
DEFAULT_RECEIPT_REQUIRED = 'always'
DEFAULT_CUSTODY = 'off'
FINANCE_FEATURE = 'finance.enabled'
CUSTODY_FEATURE = 'hr.custody'
POLICY_FIELDS = (
    'claim_approval', 'claim_threshold', 'process_id', 'receipt_required', 'receipt_threshold', 'custody',
    'custody_limit_per_employee',
)
# An amount of 0 is "not set": a threshold or a limit is a positive amount or nothing.
AMOUNT_FIELDS = ('claim_threshold', 'receipt_threshold', 'custody_limit_per_employee')


class LiwanHrExpenseSettings(models.Model):
    """One company's expense policy: how claims are approved, when a receipt is required, whether custody is used."""

    _name = 'liwan.hr.expense.settings'
    _inherit = ['liwan.hr.expense.revisioned']
    _description = 'LiwanOS HR expense settings'
    _liwan_scope = 'company'
    # Every policy but whether the company uses custody at all, which is a switch of the application.
    _liwan_approval_fields = frozenset({
        'claim_approval', 'claim_threshold', 'process_id', 'receipt_required', 'receipt_threshold', 'custody_limit_per_employee',
    })

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    currency_id = fields.Many2one(related='company_id.currency_id')
    claim_approval = fields.Selection(
        [('off', 'No approval'), ('manager', 'Direct manager'), ('process', 'Approval process')],
        required=True, default=DEFAULT_CLAIM_APPROVAL,
    )
    # A claim whose total is under it skips approval.
    claim_threshold = fields.Monetary(currency_field='currency_id')
    process_id = fields.Many2one('liwan.operation.process', ondelete='restrict')
    receipt_required = fields.Selection(
        [('off', 'Never'), ('above_amount', 'Above an amount'), ('always', 'Always')],
        required=True, default=DEFAULT_RECEIPT_REQUIRED,
    )
    # The total above which a receipt is required under ``above_amount``.
    receipt_threshold = fields.Monetary(currency_field='currency_id')
    custody = fields.Selection([('off', 'Off'), ('on', 'On')], required=True, default=DEFAULT_CUSTODY)
    # The most an employee may hold in open custody.
    custody_limit_per_employee = fields.Monetary(currency_field='currency_id')

    _company_unique = models.Constraint('UNIQUE(company_id)', 'a company has one expense settings record')
    _amounts_valid = models.Constraint(
        'CHECK(claim_threshold >= 0 AND receipt_threshold >= 0 AND custody_limit_per_employee >= 0)',
        'a threshold or a limit cannot be negative',
    )
    _receipt_threshold_set = models.Constraint(
        "CHECK(receipt_required != 'above_amount' OR receipt_threshold > 0)",
        'a receipt policy above an amount needs the amount',
    )

    @api.constrains('process_id', 'company_id')
    def _check_process(self):
        for row in self.filtered('process_id'):
            process = row.process_id
            if process.company_id != row.company_id or process.execution_kind != KIND:
                raise ValidationError(self.env._('The approval process is not an expense claim process of this company.'))

    @api.model
    def _liwan_require_current_company(self, *capabilities):
        if not any(self._liwan_can(capability, self.env.company) for capability in capabilities):
            raise AccessError(self.env._('forbidden'))

    @api.model
    def _liwan_current(self):
        self._liwan_require_current_company(*EXPENSE_CAPABILITIES)
        return self.search([('company_id', '=', self.env.company.id)], limit=1)

    @api.model
    def _liwan_effective(self, company):
        """The company's policy as a dict (an unset amount is None), defaults when it has no row; read by the claim itself."""
        row = self.search([('company_id', '=', company.id)], limit=1) or self.new({'company_id': company.id})
        return {
            **{name: row[name] for name in ('claim_approval', 'receipt_required', 'custody')},
            **{name: row[name] or None for name in AMOUNT_FIELDS},
            'process_id': row.process_id.id or None,
        }

    def check_access(self, operation):
        # Odoo search checks this public hook before applying record rules.
        if operation == 'read' and not self.env.is_superuser():
            self._liwan_require_current_company(*EXPENSE_CAPABILITIES)
        return super().check_access(operation)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            self._liwan_require_current_company('hr.expenses.config')
            if any(vals.get('company_id') != self.env.company.id for vals in vals_list):
                raise AccessError(self.env._('expense settings belong to the current company'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser():
            self._liwan_require_current_company('hr.expenses.config')
            if any(row.company_id != self.env.company for row in self) or 'company_id' in vals:
                raise AccessError(self.env._('expense settings belong to the current company'))
        return super().write(vals)

    @api.model
    def _liwan_provision(self, companies):
        """Give each company without a row its settings, copied from the nearest ancestor that has one.

        A branch starts from its parent's policy, except an approval process (a process belongs to one company, so
        the branch falls back to the direct manager). Run as the installer; safe to repeat.
        """
        for company in companies.sorted('parent_path'):
            if self.search_count([('company_id', '=', company.id)]):
                continue
            source = self.browse()
            ancestor = company.parent_id
            while ancestor and not source:
                source = self.search([('company_id', '=', ancestor.id)], limit=1)
                ancestor = ancestor.parent_id
            vals = {name: source[name] for name in ('claim_approval', 'receipt_required', 'custody', *AMOUNT_FIELDS)} if source else {}
            if vals.get('claim_approval') == 'process':
                vals['claim_approval'] = DEFAULT_CLAIM_APPROVAL
            self.create({**vals, 'company_id': company.id})

    @api.model
    def _liwan_check_switch(self, vals, row):
        """The rules a policy change must pass; ``vals`` is the whole policy about to be saved."""
        company = self.env.company
        if vals['claim_approval'] == 'process' and not self._liwan_published_process(vals['process_id']):
            raise ApiError(422, 'process_required', 'choose a published expense claim approval process', field='process_id')
        if vals['receipt_required'] == 'above_amount' and not vals['receipt_threshold']:
            raise ApiError(422, 'invalid', 'a receipt policy above an amount needs the amount', field='receipt_threshold')
        was_on = bool(row) and row.custody == 'on'
        if vals['custody'] == 'on' and not was_on:
            service = self.env['liwan.entitlement.service']
            service.require(CUSTODY_FEATURE)
            if not service._liwan_feature_write(FINANCE_FEATURE):
                raise ApiError(422, 'finance_required', 'custody needs the finance application', field='custody')
        if vals['custody'] == 'off' and was_on and self.env['liwan.hr.custody']._liwan_exists_in(company, OPEN_STATES):
            raise ApiError(409, 'custody_open', 'close or cancel the open custody before turning custody off')

    @api.model
    def _liwan_published_process(self, process_id):
        return bool(process_id) and bool(self.env['liwan.operation.process'].search_count([
            ('id', '=', process_id), ('company_id', '=', self.env.company.id),
            ('execution_kind', '=', KIND), ('state', '=', 'published'),
        ]))

    @api.model
    def action_save(self, vals, revision):
        """Create or update the current company's row at ``revision`` (0 = never saved); a stale one is a 409."""
        self._liwan_require_current_company('hr.expenses.config')
        row = self._liwan_current()
        if revision != (row.revision if row else 0):
            raise ApiError(409, 'conflict', 'expense settings changed; reload before saving')
        self._liwan_check_switch(vals, row)
        try:
            with self.env.cr.savepoint():
                if row:
                    row.write({**vals, 'revision': revision + 1})
                else:
                    row = self.create({**vals, 'company_id': self.env.company.id})
        except UniqueViolation as error:
            raise ApiError(409, 'conflict', 'expense settings changed; reload before saving') from error
        return row
