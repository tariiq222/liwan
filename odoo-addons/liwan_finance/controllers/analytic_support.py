# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The analytic accounts a request may use and the distribution checks the document write routes share.

An absent ``analytic_distribution`` key leaves the line to Odoo (its distribution models may apply); an empty
object is an explicit "none" and is stored as such.
"""
from odoo.http import request
from odoo.tools.float_utils import float_compare

from .common import require_finance_module
from .write_support import company_records
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.serializers.analytic import has_combined_keys


def company_analytic_domain(company=None):
    """Company-owned accounts, scoped to ``company`` when supplied, otherwise to the request's companies."""
    return [('company_id', '=', company.id)] if company is not None else [('company_id', 'in', request.env.companies.ids)]


def optional_analytic_account(account_id, field, company):
    """The analytic account ``account_id`` names in the document's company (none for ``None``), else 422 ``invalid`` on
    ``field``; 403 ``module_disabled`` while the analytic section of Finance is switched off, even for ``None``."""
    require_finance_module('analytic', company)
    if account_id is None:
        return request.env['account.analytic.account']
    return company_records('account.analytic.account', [account_id], field, company_analytic_domain(company))


def _is_stored(distribution, stored):
    """Whether ``distribution`` is exactly one of the ``stored`` distributions of the document's existing lines."""
    wanted = {str(account_id): float(percent) for account_id, percent in distribution.items()}
    return any(
        wanted == {key: float(percent) for key, percent in (line_distribution or {}).items()}
        for line_distribution in stored
    )


def distribution_values(distribution, field, company=None, stored=()):
    """ORM ``analytic_distribution`` for ``{account id: percent}``, else 422 ``invalid`` on ``field``.

    A non-empty distribution needs the analytic section of Finance (403 ``module_disabled`` while it is off), unless it
    repeats one the document's existing lines already hold (``stored``), so a draft saved before the section was switched
    off can still be saved; an empty one is an explicit "none" and always passes.

    Every account must be active, company-owned and natively compatible with
    the document company when supplied; otherwise the existing pinned-company lookup applies. Odoo's own rule applies: the
    percentages of one root plan add up to at most 100 (a part left out is unallocated); a plan its
    applicability marks mandatory must reach exactly 100, which Odoo checks when the document is posted.
    """
    if not distribution:
        return False
    if not _is_stored(distribution, stored):
        require_finance_module('analytic', company)
    domain = (request.env['account.analytic.account']._check_company_domain(company)
              if company is not None else company_analytic_domain())
    if company is not None:
        # Native compatibility includes shared accounts; the explicit-write API
        # has always required company-owned accounts, including for ancestors.
        domain.append(('company_id', '!=', False))
    accounts = company_records('account.analytic.account', list(distribution), field, domain)
    precision = request.env['decimal.precision'].precision_get('Percentage Analytic')
    per_plan = {}
    for account in accounts:
        per_plan[account.root_plan_id] = per_plan.get(account.root_plan_id, 0) + distribution[account.id]
    for plan, total in per_plan.items():
        if float_compare(total, 100, precision_digits=precision) > 0:
            raise ApiError(
                422, 'invalid', f'{field} adds up to more than 100 percent in the plan {plan.id}', field=field,
            )
    return {str(account_id): percent for account_id, percent in distribution.items()}


def require_plain_distributions(lines):
    """Refuse to replace lines whose stored distribution has a key naming several accounts (``"1,2"``).

    The API shows such a key as one entry per account and cannot send it back, so rewriting the line would
    silently change its analytic items. Odoo creates these keys (distribution models, the Odoo screens).
    """
    if any(has_combined_keys(line) for line in lines):
        raise ApiError(
            422, 'invalid', 'a line has an analytic distribution over several plans at once that the API cannot rewrite',
            field='lines',
        )
