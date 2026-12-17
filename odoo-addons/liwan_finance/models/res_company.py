# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

PRODUCTION_API_MODE = 'prod'
# The environments in the only order a company moves through them: sandbox, simulation, production.
ZATCA_MODE_LADDER = ('sandbox', 'preprod', PRODUCTION_API_MODE)
ZATCA_MODE_FIELD = 'l10n_sa_api_mode'
DEFAULT_API_MODE = ZATCA_MODE_LADDER[0]
ZATCA_MODE_CHANGE_CONTEXT = 'liwan_zatca_mode_change'
ZATCA_ENVIRONMENT_PERMISSION = 'finance.zatca.environment'
SAUDI_COUNTRY_CODE = 'SA'
GLOBAL_TAX_ROUNDING = 'round_globally'
# A branch shares the chart of accounts of its root and owns its journals: one of each of these kinds, like the root's first.
BRANCH_JOURNAL_TYPES = ('sale', 'purchase', 'general', 'bank', 'cash')
# Stock names the outstanding receipts and payments accounts of a chart by these xml ids, prefixed by the root company id.
OUTSTANDING_RECEIPTS = 'account_journal_payment_debit_account_id'
OUTSTANDING_PAYMENTS = 'account_journal_payment_credit_account_id'


class ResCompany(models.Model):
    _inherit = 'res.company'

    account_check_printing_layout = fields.Selection(
        selection_add=[('liwan_finance.action_report_cheque_voucher', 'LiwanOS Cheque Voucher')],
        ondelete={'liwan_finance.action_report_cheque_voucher': 'set default'},
    )

    liwan_descendant_company_count = fields.Integer(
        compute='_compute_liwan_descendant_company_count', store=True, recursive=True, copy=False,
    )

    @api.depends('all_child_ids', 'all_child_ids.liwan_descendant_company_count')
    def _compute_liwan_descendant_company_count(self):
        for company in self:
            children = company.all_child_ids
            company.liwan_descendant_company_count = len(children) + sum(children.mapped('liwan_descendant_company_count'))

    @api.model_create_multi
    def create(self, vals_list):
        # A value left out is filled from the context default (``default_l10n_sa_api_mode``), so that counts too.
        absent_mode = self.default_get([ZATCA_MODE_FIELD]).get(ZATCA_MODE_FIELD, DEFAULT_API_MODE)
        for vals in vals_list:
            if vals.get(ZATCA_MODE_FIELD, absent_mode) != DEFAULT_API_MODE and not self.env.context.get(ZATCA_MODE_CHANGE_CONTEXT):
                raise ValidationError(self.env._('Changing the ZATCA environment requires the dedicated ZATCA environment flow.'))
            if 'tax_calculation_rounding_method' in vals:
                continue
            country = self.env['res.country'].browse(
                vals.get('account_fiscal_country_id') or vals.get('country_id'),
            )
            if country.code == SAUDI_COUNTRY_CODE:
                vals['tax_calculation_rounding_method'] = GLOBAL_TAX_ROUNDING
        companies = super().create(vals_list)
        companies._liwan_provision_branch_journals()
        explicit_credit = {
            company.id
            for company, vals in zip(companies, vals_list)
            if 'account_use_credit_limit' in vals
        }
        # The record is a system-owned side effect of an authorized company create: the creator holds no finance ACL.
        self.env['liwan.finance.settings'].sudo()._liwan_provision(
            companies, copy_credit_limit=True, explicit_credit_company_ids=explicit_credit,
        )
        return companies

    def _liwan_provision_branch_journals(self):
        """Give each branch without journals its own, modelled on its root's, over the root's shared chart.

        Stock loads only the company record into a branch and leaves it to use its parent's journals, which the
        branch's own finance staff cannot read, so a branch-only user could not invoice or pay. The sale and purchase
        journals keep the root's default account; bank and cash journals get a liquidity account of their own, as
        stock makes for any new bank journal, and their payment method lines point at the root's outstanding accounts.
        The general journal also becomes the branch's exchange journal so stock chart loading does not link the parent's.
        """
        Journal = self.env['account.journal']
        for branch in self.filtered('parent_id'):
            root = branch.root_id
            if Journal.with_context(active_test=False).search_count([('company_id', '=', branch.id)], limit=1):
                continue
            receipts = self.env.ref(f'account.{root.id}_{OUTSTANDING_RECEIPTS}', raise_if_not_found=False)
            payments = self.env.ref(f'account.{root.id}_{OUTSTANDING_PAYMENTS}', raise_if_not_found=False)
            for journal_type in BRANCH_JOURNAL_TYPES:
                source = Journal.search([('company_id', '=', root.id), ('type', '=', journal_type)], order='sequence, id', limit=1)
                if not source:
                    continue
                values = {'name': source.name, 'code': source.code, 'type': journal_type, 'company_id': branch.id}
                if journal_type in ('sale', 'purchase'):
                    values['default_account_id'] = source.default_account_id.id
                journal = Journal.with_company(branch).create(values)
                if journal_type == 'general':
                    branch.currency_exchange_journal_id = journal
                for line in journal.inbound_payment_method_line_ids.filtered(lambda line: not line.payment_account_id and receipts):
                    line.payment_account_id = receipts
                for line in journal.outbound_payment_method_line_ids.filtered(lambda line: not line.payment_account_id and payments):
                    line.payment_account_id = payments

    @api.model
    def _liwan_company_profile_extensions(self):
        """The Saudi e-invoicing identity (stock ``l10n_sa_edi`` fields) joins the company profile."""
        return [
            *super()._liwan_company_profile_extensions(),
            {
                'name': 'l10n_sa_edi_building_number', 'section': 'address', 'kind': 'text',
                'label': self.env._('Building number'), 'inputmode': 'numeric',
            },
            {
                'name': 'l10n_sa_edi_plot_identification', 'section': 'address', 'kind': 'text',
                'label': self.env._('Additional number'), 'inputmode': 'numeric',
            },
            {
                'name': 'l10n_sa_edi_additional_identification_scheme', 'section': 'identity', 'kind': 'selection',
                'label': self.env._('Additional identifier type'),
            },
            {
                'name': 'l10n_sa_edi_additional_identification_number', 'section': 'identity', 'kind': 'text',
                'label': self.env._('Additional identifier number'),
            },
        ]

    @api.constrains('tax_calculation_rounding_method', 'account_fiscal_country_id', 'country_id')
    def _check_saudi_tax_calculation_rounding(self):
        """Saudi VAT is rounded per invoice, never per line."""
        for company in self:
            fiscal_country = company.account_fiscal_country_id or company.country_id
            if (
                fiscal_country.code == SAUDI_COUNTRY_CODE
                and company.tax_calculation_rounding_method != GLOBAL_TAX_ROUNDING
            ):
                raise ValidationError(self.env._(
                    'Saudi companies must calculate taxes globally at invoice level.',
                ))

    def write(self, vals):
        if ZATCA_MODE_FIELD not in vals:
            return super().write(vals)
        self.check_access('write')
        mode = vals[ZATCA_MODE_FIELD]
        changed = self.filtered(lambda company: company.l10n_sa_api_mode != mode)
        if changed and not self.env.context.get(ZATCA_MODE_CHANGE_CONTEXT):
            raise ValidationError(self.env._('Changing the ZATCA environment requires the dedicated ZATCA environment flow.'))
        if changed:
            changed._liwan_forbid_transition_from_production()
        unchanged = self - changed
        remaining = {key: value for key, value in vals.items() if key != ZATCA_MODE_FIELD}
        result = True
        if changed:
            result = super(ResCompany, changed).write(vals)
        # Stock resets journal certificates and the hash on any write of the mode field, identical included, so the
        # unchanged companies only receive the other fields.
        if unchanged and remaining:
            result = super(ResCompany, unchanged).write(remaining) and result
        return result

    def _liwan_forbid_transition_from_production(self):
        """Production is final: stock clears the CSID and hash on any change of the mode, so a production company never moves."""
        for company in self:
            if company._liwan_zatca_runtime_mode() == PRODUCTION_API_MODE:
                raise ValidationError(self.env._('The ZATCA production environment cannot be changed.'))

    def _liwan_try_lock_zatca(self):
        """One company-level fence for the native wizard, EDI callback and Liwan operations."""
        self.ensure_one()
        if not self.try_lock_for_update(allow_referencing=True):
            return False
        self.invalidate_recordset([ZATCA_MODE_FIELD])
        return True

    def _liwan_zatca_runtime_mode(self):
        self.ensure_one()
        return self.l10n_sa_api_mode
