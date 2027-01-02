# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .res_company import ZATCA_ENVIRONMENT_PERMISSION
from odoo.addons.liwan_core.models.access_branch import BranchStrictCapabilities

FINANCE_PERMISSIONS = frozenset({
    'finance.currency.read', 'finance.currency.manage',
    'finance.invoices.read', 'finance.payments.read',
    'finance.accounts.read', 'finance.accounts.manage', 'finance.journals.read', 'finance.journals.manage',
    'finance.partners.read', 'finance.partners.manage',
    'finance.invoices.manage', 'finance.invoices.post', 'finance.payments.manage',
    'finance.payments.post', 'finance.approvals.review',
    'finance.setup.read', 'finance.setup.manage', 'finance.reports.read',
    'finance.entries.read', 'finance.entries.manage', 'finance.entries.post',
    'finance.statements.read', 'finance.zakat.read', 'finance.bank.read', 'finance.bank.manage',
    'finance.assets.read', 'finance.assets.manage',
    'finance.zatca.read', 'finance.zatca.manage', 'finance.zatca.submit',
    'finance.analytic.read', 'finance.analytic.manage',
    'finance.budgets.read', 'finance.budgets.manage',
    'finance.closing.read', 'finance.closing.manage',
    'finance.audit.read',
    'finance.zakat.review',
    'finance.zakat.manage',
    'finance.taxes.read', 'finance.taxes.manage',
    'finance.payment_terms.read', 'finance.payment_terms.manage',
})
FINANCE_PERMISSION_DEPENDENCIES = {
    'finance.currency.manage': {'finance.currency.read'},
    'finance.zakat.review': {'finance.zakat.read'},
    'finance.zakat.manage': {'finance.zakat.read'},
    'finance.accounts.manage': {'finance.accounts.read'},
    'finance.payment_terms.manage': {'finance.payment_terms.read'},
    'finance.taxes.manage': {'finance.taxes.read'},
    'finance.journals.manage': {'finance.journals.read'},
    'finance.partners.manage': {'finance.partners.read'},
    'finance.invoices.manage': {'finance.invoices.read'},
    'finance.invoices.post': {'finance.invoices.manage'},
    'finance.payments.manage': {'finance.payments.read', 'finance.invoices.read'},
    'finance.payments.post': {'finance.payments.manage'},
    'finance.setup.manage': {'finance.setup.read'},
    'finance.entries.manage': {'finance.entries.read'},
    'finance.entries.post': {'finance.entries.manage'},
    'finance.bank.manage': {'finance.bank.read'},
    'finance.assets.manage': {'finance.assets.read'},
    'finance.zatca.read': {'finance.invoices.read'},
    'finance.zatca.manage': {'finance.zatca.read'},
    ZATCA_ENVIRONMENT_PERMISSION: {'finance.zatca.read'},
    'finance.zatca.submit': {'finance.zatca.read'},
    'finance.analytic.manage': {'finance.analytic.read'},
    'finance.budgets.manage': {'finance.budgets.read'},
    'finance.closing.manage': {'finance.closing.read', 'finance.setup.manage'},
}

# The accountant registers and cancels payments (Odoo posts the payment move), enters bank statements and
# reconciles them (including write-offs); it never posts invoices or journal entries, closes years, changes
# setup or onboards ZATCA.
FINANCE_ACCOUNTANT_PERMISSIONS = frozenset({
    'finance.currency.read',
    'finance.invoices.read', 'finance.invoices.manage',
    'finance.payments.read', 'finance.payments.manage', 'finance.payments.post',
    'finance.partners.read', 'finance.partners.manage',
    'finance.entries.read', 'finance.entries.manage',
    'finance.bank.read', 'finance.bank.manage',
    'finance.accounts.read', 'finance.journals.read',
    'finance.reports.read', 'finance.statements.read',
    'finance.zatca.read', 'finance.zatca.submit',
    'finance.budgets.read', 'finance.assets.read', 'finance.analytic.read', 'finance.taxes.read', 'finance.payment_terms.read',
})
# Read-only by construction: a new read capability is added here by an explicit decision.
FINANCE_AUDITOR_PERMISSIONS = frozenset({
    'finance.currency.read',
    'finance.invoices.read', 'finance.payments.read', 'finance.partners.read',
    'finance.accounts.read', 'finance.journals.read', 'finance.entries.read',
    'finance.bank.read', 'finance.statements.read', 'finance.zakat.read',
    'finance.reports.read', 'finance.audit.read', 'finance.budgets.read',
    'finance.assets.read', 'finance.analytic.read', 'finance.closing.read',
    'finance.setup.read', 'finance.zatca.read', 'finance.taxes.read', 'finance.payment_terms.read',
})

# The shared chart models a branch reads from its ancestors, besides ``account.account`` (which every user of the
# fence reads): stock opens them to every internal user, so the widening is limited to the holders below.
SHARED_SETUP_MODELS = frozenset({
    'account.fiscal.position', 'account.tax', 'account.tax.group', 'account.tax.repartition.line',
})
# The finance capabilities whose routes read those models: the tax and fiscal-position routes (``finance.taxes.*``;
# the partner serializer shows a partner's fiscal position only to its holders), the invoice routes, which resolve
# and serialize the taxes and the fiscal position of a document (``finance.invoices.*``; ``zatca``, payments and
# posting depend on them). The payment routes serialize the withholding taxes of a payment and offer the root's
# withholding taxes to branch payers (``finance.payments.*``), and the bank routes run the vendor withholding guard over
# the bills they settle and book the reconciliation rules of a statement line with their taxes mapped by the partner's
# fiscal position (``finance.bank.*``). The setup route counts the taxes a branch books with and names a missing 15% VAT
# as a blocker (``finance.setup.*``). A ``manage`` or ``post`` key implies its ``read`` key.
SHARED_SETUP_READERS = (
    'finance.taxes.read', 'finance.invoices.read', 'finance.payments.read', 'finance.bank.read', 'finance.setup.read',
)


class LiwanFinanceAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_branch_strict_definitions(self):
        return {**super()._liwan_branch_strict_definitions(), 'finance': ('finance.', ())}

    @api.model
    def _liwan_branch_strict_capabilities(self):
        # Finance setup is its own key pair: reading the switch never needs the right to change it.
        return {**super()._liwan_branch_strict_capabilities(),
                'finance': BranchStrictCapabilities('finance.setup.read', 'finance.setup.manage')}

    @api.model
    def _liwan_model_company_ids(self, model_name, operation):
        """A branch shares the chart, taxes and fiscal positions of its ancestors: reading them stays inside the fence.

        The core fence admits a record whose ``company_ids`` meets the companies the user holds a capability in, so
        the chart the branch shares (owned by its root company) was hidden from the branch's own finance staff, with
        native ``parent_of`` rules and domains all agreeing it should be visible. Only reading is widened. The
        accounts follow every user the core fence admits. Taxes, tax groups, repartition lines and fiscal positions are
        finance setup that stock opens to every internal user, so their ancestors are added only for the companies
        where the user holds a finance capability whose routes read them (``SHARED_SETUP_READERS``); any other branch
        user keeps the core fence and reads the root's taxes through an elevated read of the owning addon. A branch
        uses its parent's chart and localization setup and never changes them, while entries and journals stay per
        company.
        """
        companies = super()._liwan_model_company_ids(model_name, operation)
        if operation != 'read' or not companies:
            return companies
        if model_name == 'account.account':
            holders = companies
        elif model_name in SHARED_SETUP_MODELS:
            holders = self._liwan_shared_setup_reader_company_ids(companies)
        else:
            return companies
        ancestors = {int(part) for company in self.env['res.company'].browse(holders) for part in company.parent_path.split('/') if part}
        return sorted(ancestors | set(companies))

    @api.model
    def _liwan_shared_setup_reader_company_ids(self, companies):
        """The ``companies`` where the user holds a capability that reads the taxes and fiscal positions of the chart."""
        cache = self._liwan_branch_cache()
        cache_key = ('finance_shared_setup_readers', self.env.uid, self.env.su, self.env.company.id, tuple(companies))
        if cache_key not in cache:
            readers = set(self._liwan_capability_company_ids(SHARED_SETUP_READERS, match='any'))
            cache[cache_key] = tuple(company_id for company_id in companies if company_id in readers)
        return cache[cache_key]

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_finance'} for key in sorted(FINANCE_PERMISSIONS | {ZATCA_ENVIRONMENT_PERMISSION})
        )

    @api.model
    def _liwan_permission_dependencies(self):
        dependencies = super()._liwan_permission_dependencies()
        for key, required in FINANCE_PERMISSION_DEPENDENCIES.items():
            dependencies[key] = dependencies.get(key, set()) | required
        return dependencies

    @api.model
    def _liwan_builtin_role_grants(self):
        grants = super()._liwan_builtin_role_grants()
        for role_xmlid, keys in (
            ('liwan_finance.role_finance_manager', FINANCE_PERMISSIONS),
            ('liwan_finance.role_finance_accountant', FINANCE_ACCOUNTANT_PERMISSIONS),
            ('liwan_finance.role_finance_auditor', FINANCE_AUDITOR_PERMISSIONS),
        ):
            grants[role_xmlid] = grants.get(role_xmlid, set()) | keys
        return grants

    @api.model
    def _liwan_legacy_capability_keys(self, user):
        keys = super()._liwan_legacy_capability_keys(user)
        if user.has_group('liwan_finance.group_finance_manager'):
            keys |= FINANCE_PERMISSIONS
        return keys

    @api.model
    def _liwan_legacy_admin_roles(self):
        return [*super()._liwan_legacy_admin_roles(), 'finance_manager']
