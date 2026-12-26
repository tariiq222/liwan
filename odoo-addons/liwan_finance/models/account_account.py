# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Which company may book to an account, and what still books to it and so refuses its archive.

Stock Odoo archives any account; an entry on an archived one is then refused at posting time.
"""
import json
from typing import NamedTuple

from odoo import models
from odoo.fields import Domain

from .res_company import OUTSTANDING_PAYMENTS, OUTSTANDING_RECEIPTS

# Earlier documents still post through an archived record of these models, so the archived ones count too.
WITH_ARCHIVED = (('active', 'in', (True, False)),)
ASSET_ACCOUNTS = (
    'account_asset_id', 'account_depreciation_id', 'account_expense_depreciation_id',
    'account_plus_value_id', 'account_min_value_id', 'account_residual_value_id',
)


class AccountUse(NamedTuple):
    """A place that names the account of future postings: ``fields`` of the records of ``model`` in ``domain``.

    ``reason`` is the ``details.reason`` of the refusal, which the web words; ``message`` is its English text. Both name
    the kind of place only, never a record: the caller may not be allowed to read it. The fields of one use are either
    all company-dependent or none, and may be paths through a record that is not.
    """

    model: str
    fields: tuple
    domain: tuple
    reason: str
    message: str


ACCOUNT_USES = (
    AccountUse('account.journal', ('default_account_id',), (), 'account_journal', 'the account is the default account of a journal'),
    AccountUse(
        'account.journal', ('suspense_account_id', 'profit_account_id', 'loss_account_id', 'non_deductible_account_id'), (),
        'account_journal', 'the account is the suspense, profit, loss or non-deductible account of a journal',
    ),
    AccountUse(
        'account.payment.method.line', ('payment_account_id',), (('journal_id.active', '=', True),),
        'account_journal', 'the account is the outstanding account of a payment method of a journal',
    ),
    AccountUse('account.tax.repartition.line', ('account_id',), (), 'account_tax', 'the account is used by a tax'),
    AccountUse('account.tax', ('cash_basis_transition_account_id',), WITH_ARCHIVED, 'account_tax', 'the account is used by a tax'),
    AccountUse(
        'account.fiscal.position.account', ('account_src_id', 'account_dest_id'), (('position_id.active', '=', True),),
        'account_tax', 'the account is used by a fiscal position',
    ),
    AccountUse(
        'account.reconcile.model.line', ('account_id',), (('model_id.active', '=', True),),
        'account_bank_rule', 'the account is used by a bank reconciliation rule',
    ),
    AccountUse('account.asset.profile', ASSET_ACCOUNTS, (), 'account_asset_profile', 'the account is used by an asset profile'),
    # An asset posts through its profile, archived or not, until its disposal: a fully depreciated one is still disposed of.
    AccountUse(
        'account.asset', tuple(f'profile_id.{name}' for name in ASSET_ACCOUNTS), (*WITH_ARCHIVED, ('state', '!=', 'removed')),
        'account_asset_profile', 'the account is used by the profile of an asset',
    ),
    AccountUse(
        'account.move.template.line', ('account_id', 'opt_account_id'), (('template_id.active', '=', True),),
        'account_recurring', 'the account is used by an entry template',
    ),
    AccountUse(
        'account.move.line', ('account_id',), (('parent_state', '=', 'draft'), ('move_id.auto_post', '!=', 'no')),
        'account_recurring', 'the account is used by a scheduled entry',
    ),
    AccountUse(
        'res.company',
        (
            'transfer_account_id', 'account_journal_suspense_account_id',
            'default_cash_difference_income_account_id', 'default_cash_difference_expense_account_id',
            'account_journal_early_pay_discount_gain_account_id', 'account_journal_early_pay_discount_loss_account_id',
            'income_currency_exchange_account_id', 'expense_currency_exchange_account_id',
            'account_cash_basis_base_account_id', 'expense_accrual_account_id', 'revenue_accrual_account_id',
            'account_discount_income_allocation_id', 'account_discount_expense_allocation_id',
            'withholding_tax_base_account_id', 'income_account_id', 'expense_account_id', 'downpayment_account_id',
        ),
        (), 'account_company', 'the account is a default account of the company or of one of its branches',
    ),
    AccountUse(
        'account.cash.rounding', ('profit_account_id', 'loss_account_id'), (),
        'account_company', 'the account is used by a cash rounding method',
    ),
    AccountUse(
        'res.partner', ('property_account_payable_id', 'property_account_receivable_id'), (),
        'account_partner', 'the account is the payable or receivable account of a customer or a vendor, or their default',
    ),
    AccountUse(
        'product.template', ('property_account_income_id', 'property_account_expense_id'), (),
        'account_product', 'the account is the income or expense account of a product, or their default',
    ),
    AccountUse(
        'product.category', ('property_account_income_categ_id', 'property_account_expense_categ_id'), (),
        'account_product', 'the account is the income or expense account of a product category, or their default',
    ),
)

ONLY_RETAINED_EARNINGS = ('account_company', 'the account is the only retained earnings account of a company')


class AccountAccount(models.Model):
    _inherit = 'account.account'

    def _liwan_usable_by(self, company):
        """Whether ``company`` may book to every account of ``self``: its own accounts and those of the chart it shares with
        its ancestors. Decided by a search, because a branch user reads no ancestor in ``company_ids``."""
        usable = self.with_context(active_test=False).search_count([('id', 'in', self.ids), *self._check_company_domain(company)])
        return usable == len(self)

    def _liwan_retained_earnings(self, company):
        """The accounts that can take the result of the earlier years of ``company``: found by type, no setting names one."""
        return self.search([('company_ids', 'parent_of', company.id), ('account_type', '=', 'equity_unaffected')])

    def _liwan_archived_in(self, records):
        """The archived accounts that ``records``, of a model of ``_liwan_account_uses``, would post to."""
        names = {name for use in self._liwan_account_uses() if use.model == records._name for name in use.fields}
        return self.union(*(records.mapped(name) for name in names)).filtered(lambda account: not account.active)

    def _liwan_account_uses(self):
        """The ``AccountUse`` rows that refuse the archive of an account. A bridge adds those of its own models."""
        return ACCOUNT_USES

    def _liwan_elevated(self):
        """The documented elevated read (R7) of the checks that keep an account in place: the use may sit in a branch or in
        an application the caller cannot read, and only its kind leaves."""
        self.ensure_one()
        return self.sudo().with_context(active_test=True)

    def _liwan_has_items(self):
        """Whether any company booked to this account."""
        account = self._liwan_elevated()
        return bool(account.env['account.move.line'].search_count([('account_id', '=', account.id)], limit=1))

    def _liwan_retained_earnings_blocker(self):
        """``ONLY_RETAINED_EARNINGS`` when a company would be left without this account, else ``None``."""
        account = self._liwan_elevated()
        # A branch finds what its parent finds, so the companies of the account answer for their branches.
        if any(account == account._liwan_retained_earnings(company) for company in account.company_ids):
            return ONLY_RETAINED_EARNINGS
        return None

    def _liwan_archive_blocker(self):
        """``(reason, message)`` of the first thing that still needs this account, or ``None``."""
        account = self._liwan_elevated()
        if account._liwan_has_balance():
            return 'account_balance', 'the account has a balance'
        # The chart's own account of a payment whose method names none.
        if any(
            account == account.env.ref(f'account.{root.id}_{name}', raise_if_not_found=False)
            for root in account.company_ids.root_id for name in (OUTSTANDING_RECEIPTS, OUTSTANDING_PAYMENTS)
        ):
            return 'account_company', 'the account is the default outstanding account of payments'
        if blocker := account._liwan_retained_earnings_blocker():
            return blocker
        companies = account.env['res.company'].search([('id', 'child_of', account.company_ids.ids)])
        return next(((use.reason, use.message) for use in account._liwan_account_uses() if account._liwan_is_used(use, companies)), None)

    def _liwan_has_balance(self):
        """Whether the posted items leave a balance in any company: a branch's does not offset its parent's."""
        balances = self.env['account.move.line']._read_group(
            [('account_id', '=', self.id), ('parent_state', '=', 'posted')], ['company_id'], ['balance:sum'],
        )
        return any(not company.currency_id.is_zero(balance) for company, balance in balances)

    def _liwan_is_used(self, use, companies):
        """Whether a record of ``use`` names this account; a company-dependent field is read in each of ``companies``, after
        its company-wide default (``ir.default``), which holds even while no record exists."""
        records = self.env[use.model]
        domain = Domain.OR([(name, '=', self.id)] for name in use.fields) & Domain(use.domain)
        if not records._fields[use.fields[0].partition('.')[0]].company_dependent:
            return bool(records.search_count(domain, limit=1))
        return bool(self.env['ir.default'].search_count([
            ('field_id.model', '=', use.model), ('field_id.name', 'in', use.fields),
            ('user_id', '=', False), ('json_value', '=', json.dumps(self.id)),
        ], limit=1)) or any(records.with_company(company).search_count(domain, limit=1) for company in companies)
