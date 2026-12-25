# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from . import approval_control as control
from .account_payment_cheque import cheque_method, transit_account
from .posting_gate import PostingRefused
from .res_company import OUTSTANDING_PAYMENTS, OUTSTANDING_RECEIPTS


class AccountJournal(models.Model):
    _inherit = 'account.journal'

    @api.model_create_multi
    def create(self, vals_list):
        journals = super().create(vals_list)
        journals.filtered(lambda journal: journal.type == 'bank')._liwan_fill_check_accounts()
        return journals

    @api.model
    def _liwan_own_journal(self, company, journal_type, currency=None):
        """The first active journal of ``journal_type`` that ``company`` itself owns, or empty; one kept in ``currency`` comes
        first when that is not the company's. A branch also matches its parent's journals in stock, which it cannot read, so
        they never stand in for its own."""
        journals = self.with_context(active_test=True)
        domain = [('company_id', '=', company.id), ('type', '=', journal_type)]
        in_currency = journals
        if currency and currency != company.currency_id:
            in_currency = journals.search([*domain, ('currency_id', '=', currency.id)], limit=1)
        return in_currency or journals.search(domain, limit=1)

    @api.model
    def _liwan_is_own(self, company, journal_id):
        """Whether ``company`` itself owns the journal, asked without reading a journal the caller cannot read."""
        return bool(self.search_count([('id', '=', journal_id), ('company_id', '=', company.id)]))

    def _liwan_readable(self):
        """Those of these journals the caller can read.

        The access check loads every journal into the cache as the superuser, and a cached value is served without a check:
        the closed ones leave the cache again, so a later read of their name is still refused.
        """
        readable = self._filtered_access('read')
        (self - readable).invalidate_recordset()
        return readable

    def _liwan_fill_check_accounts(self):
        for journal in self:
            method = cheque_method(journal, 'outbound')
            if not method or method.payment_account_id:
                continue
            account = self.env.ref(f'account.{journal.company_id.root_id.id}_{OUTSTANDING_PAYMENTS}', raise_if_not_found=False)
            if account:
                method.payment_account_id = account

    def _liwan_has_cheque_dependents(self, direction=None):
        """True when an unsettled cheque or a draft deposit of one of these journals relies on what is about to change.

        ``direction`` narrows it to what an incoming (cheques and draft deposits) or an outgoing (cheques) configuration
        serves; without it, anything the journal's cheques depend on counts.
        """
        for company, journals in self.grouped('company_id').items():
            if self.env['account.payment']._liwan_has_open_cheques(company, journals=journals, direction=direction):
                return True
            if direction != 'outbound' and self.env['account.check.deposit'].search_count(
                    [('journal_id', 'in', journals.ids), ('state', '=', 'draft')], limit=1):
                return True
        return False

    @api.model
    def _liwan_setup_cheque_journal(self):
        company = self.env.company
        control.lock_policies(company)
        self.env['liwan.finance.settings']._liwan_require_module('cheques', company)
        journals = self.search([('type', '=', 'bank'), ('company_id', '=', company.id), ('bank_account_id', '=', False)])
        outstanding = self.env.ref(f'account.{company.root_id.id}_{OUTSTANDING_RECEIPTS}', raise_if_not_found=False)
        for journal in journals:
            account = transit_account(cheque_method(journal, 'inbound'))
            if account and account.account_type == 'asset_current' and account != outstanding:
                return journal
        if not company.root_id.chart_template:
            raise PostingRefused(self.env._('Install the company chart of accounts first.'), 'invalid_deposit_accounts')
        accounts = self.env['account.account'].with_company(company)
        code = accounts._search_new_account_code('102013')
        account = accounts.create({'name': self.env._('Checks in Hand'), 'code': code, 'account_type': 'asset_current', 'reconcile': True})
        journal = self.create({'name': self.env._('Checks Received'), 'type': 'bank', 'company_id': company.id})
        cheque_method(journal, 'inbound').payment_account_id = account
        audit = self.env['liwan.finance.audit.event']
        audit._liwan_log('account_created', account, company=company)
        audit._liwan_log('journal_created', journal)
        return journal

    @api.depends('company_id.liwan_establishment_vat_registered')
    def _compute_compatible_edi_ids(self):
        super()._compute_compatible_edi_ids()

    @api.depends('company_id.liwan_establishment_vat_registered')
    def _compute_edi_format_ids(self):
        """The ZATCA format follows the establishment's VAT registration (``account.edi.format._is_compatible_with_journal``).

        Stock recomputes the link from the journal's type and company only; with this dependency, registering for VAT
        attaches the format to the sale journals of the root and its branches and leaving the registration removes it,
        except from a journal that issued ZATCA documents.
        """
        super()._compute_edi_format_ids()


class AccountChartTemplate(models.AbstractModel):
    _inherit = 'account.chart.template'

    def _setup_utility_bank_accounts(self, template_code, company, template_data):
        result = super()._setup_utility_bank_accounts(template_code, company, template_data)
        # A newly loaded chart creates the outstanding accounts after it creates its first bank journal.
        self.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', company.id)])._liwan_fill_check_accounts()
        return result
