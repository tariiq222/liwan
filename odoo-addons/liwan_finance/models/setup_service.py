# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import api, models
from odoo.exceptions import AccessError, RedirectWarning, UserError

from .finance_settings import SETUP_MANAGE
from .res_company import GLOBAL_TAX_ROUNDING, SAUDI_COUNTRY_CODE

_logger = logging.getLogger(__name__)

# The hard lock date is irreversible in stock Odoo, which refuses to lower or remove it; only the confirmed
# ``/setup/fiscal/lock`` route passes it here.
EXCHANGE_FIELDS = ('currency_exchange_journal_id', 'income_currency_exchange_account_id', 'expense_currency_exchange_account_id')


def exchange_record(company, field):
    """Resolve one exchange-config relation in ``company`` without reading foreign records across record rules."""
    model = 'account.journal' if field == 'currency_exchange_journal_id' else 'account.account'
    record_id = company[field].id
    if not record_id:
        return company.env[model]
    Model = company.env[model].with_company(company)
    scope = [('company_id', '=', company.id)] if model == 'account.journal' else Model._check_company_domain(company)
    return Model.search([*scope, ('id', '=', record_id), ('active', '=', True)], limit=1)


COMPANY_FISCAL_FIELDS = frozenset({
    *EXCHANGE_FIELDS,
    'fiscalyear_last_day', 'fiscalyear_last_month',
    'fiscalyear_lock_date', 'tax_lock_date', 'sale_lock_date', 'purchase_lock_date', 'hard_lock_date',
    'tax_calculation_rounding_method', 'transfer_account_id',
})

SOFT_LOCK_FIELDS = ('fiscalyear_lock_date', 'tax_lock_date', 'sale_lock_date', 'purchase_lock_date')


class LiwanFinanceSetup(models.AbstractModel):
    """The guided-setup action: the company's fiscal settings.

    The chart of accounts is not a setup step: provisioning makes the root company Saudi before ``account``
    installs, so stock loads the ``sa`` chart, and stock loads the root's chart into every new branch.

    Stock refuses a ``res.company`` write to a caller who is not an administrator, so the write below is the
    elevated place in this file: the documented R7 case "finance setup (company fiscal settings)". It checks
    ``finance.setup.manage`` itself before it elevates and acts on the current company only. Each success
    leaves a log record and an audit event (``liwan.finance.audit.event``) created in the caller's
    environment (no elevation). The generic ``company_written`` event names the fields only; each lock date
    that really changed also gets its own event with the old and new day (``lock_date_changed`` or
    ``hard_lock_set``).
    """
    _name = 'liwan.finance.setup'
    _description = 'LiwanOS finance guided setup'

    @api.model
    def _liwan_check_current_company(self, company):
        if len(company) != 1 or company != self.env.company:
            raise AccessError(self.env._('Finance setup only acts on the current company.'))

    @api.model
    def _liwan_write_company(self, company, vals):
        """Write whitelisted fiscal fields of the current company (sudo: R7 case "finance setup")."""
        self.env['liwan.access.service']._liwan_require_capability(SETUP_MANAGE)
        self._liwan_check_current_company(company)
        vals = dict(vals)
        audit_vals = dict(vals)
        if company.account_fiscal_country_id.code == SAUDI_COUNTRY_CODE:
            vals['tax_calculation_rounding_method'] = GLOBAL_TAX_ROUNDING
        forbidden = sorted(set(vals) - COMPANY_FISCAL_FIELDS)
        if forbidden:
            raise AccessError(self.env._('Finance setup cannot write the field %s.', forbidden[0]))
        lock_fields = [field for field in (*SOFT_LOCK_FIELDS, 'hard_lock_date') if field in vals]
        before = {field: company[field] for field in lock_fields}
        try:
            company.sudo().write(vals)
        except RedirectWarning as warning:
            # Stock offers an action link; the API only reports the reason.
            raise UserError(warning.args[0]) from None
        _logger.info('finance.setup.company_written company=%s user=%s fields=%s', company.id, self.env.uid, ', '.join(sorted(vals)))
        self.env['liwan.finance.audit.event']._liwan_log('company_written', company, fields_written=audit_vals)
        for field in lock_fields:
            if before[field] != company[field]:
                action = 'hard_lock_set' if field == 'hard_lock_date' else 'lock_date_changed'
                outcome = f'{before[field] or ""}>{company[field] or ""}'
                self.env['liwan.finance.audit.event']._liwan_log(action, company, fields_written=(field,), outcome=outcome)
