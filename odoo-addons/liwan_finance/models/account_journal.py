# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from . import approval_control as control
from .account_payment_cheque import cheque_method, transit_account
from .posting_gate import PostingRefused
from .res_company import (
    OUTSTANDING_PAYMENTS,
    OUTSTANDING_RECEIPTS,
    PRODUCTION_API_MODE,
)
from .sale_codes import CODE_SIZE, clashes, issued_code, next_free_code, repeats
from .zatca_runtime import test_documents_allowed


class AccountJournal(models.Model):
    _inherit = 'account.journal'

    # The root company of the journal's company: the taxpayer whose sales documents never share a number.
    liwan_establishment_id = fields.Many2one('res.company', compute='_compute_liwan_establishment_id', store=True, precompute=True)

    _liwan_sale_code_uniq = models.UniqueIndex(
        "(liwan_establishment_id, code) WHERE type = 'sale'",
        'The code of a sales journal must be unique in the company and all its branches.',
    )

    @api.depends('company_id')
    def _compute_liwan_establishment_id(self):
        for journal in self:
            journal.liwan_establishment_id = journal.company_id.root_id

    @api.constrains('code', 'type', 'company_id')
    def _check_liwan_sale_code(self):
        for journal in self.filtered(lambda journal: journal.type == 'sale'):
            journal._liwan_require_free_sale_code(journal.company_id, journal.code)

    @api.constrains('active')
    def _check_liwan_active_sale_codes(self):
        """Refuse to restore a sales journal that would give a number another one has given or may give. No free code is offered: a
        new code would not change the numbers it goes on with."""
        for journal in self.filtered(lambda journal: journal.type == 'sale' and journal.active):
            if journal._liwan_would_repeat_numbers():
                raise PostingRefused(
                    self.env._(
                        'This journal cannot be restored: its documents would take the numbers of another sales journal of this '
                        'company or of another branch. Create another sales journal instead.',
                    ),
                    'journal_code_taken',
                )

    @api.model_create_multi
    def create(self, vals_list):
        sales = [vals for vals in vals_list if vals.get('type') == 'sale' and vals.get('code')]
        if sales:
            # Before the insert, where the index would refuse a code of the establishment with no free one to offer.
            self.check_access('create')
            for vals in sales:
                company = self.env['res.company'].browse(vals.get('company_id')) or self.env.company
                self.browse()._liwan_require_free_sale_code(company, vals['code'])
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

    def write(self, vals):
        if vals.get('code'):
            self.check_access('write')
            code = vals['code'][:CODE_SIZE]
            changed = self.filtered(lambda journal: journal.code != code)
            for journal in changed.filtered(lambda journal: journal.type == 'sale'):
                if journal._liwan_has_numbered_documents():
                    raise PostingRefused(
                        self.env._('The code of this journal cannot change: its documents already carry numbers made from it.'),
                        'journal_code_in_use', 'code',
                    )
                journal._liwan_require_free_sale_code(journal.company_id, code)
            if not changed:
                # The code it has is no change, even when an archived journal has issued numbers under it: spare it the constraint.
                vals = {field: value for field, value in vals.items() if field != 'code'}
        return super().write(vals)

    def copy_data(self, default=None):
        """Stock looks for a free code in the company of the copy only."""
        self.browse().check_access('create')
        vals_list = super().copy_data(default)
        taken = []
        for vals in vals_list:
            if vals['type'] == 'sale':
                company = self.env['res.company'].browse(vals['company_id'])
                vals['code'] = self.browse()._liwan_free_sale_code(company, vals['code'], taken)
                taken.append(vals['code'])
        return vals_list

    @api.model
    def _get_next_journal_default_code(self, journal_type, company, cache=None, protected_codes=False):
        """Stock looks for a free code among the journals the user reads in the company and its parents."""
        code = super()._get_next_journal_default_code(journal_type, company, cache, protected_codes)
        if journal_type != 'sale' or not code:
            return code
        return self.browse()._liwan_free_sale_code(company, code, [*(cache or []), *(protected_codes or [])])

    def _liwan_elevated(self):
        """The one elevated entry of this model, archived journals included. A session on a branch reads neither the journals of
        its sister branches nor, with the journals capability alone, any document, so only codes and booleans may leave the callers."""
        return self.sudo().with_context(active_test=False)

    def _liwan_numbered_documents_domain(self):
        return [('journal_id', 'in', self.ids), ('name', 'not in', (False, '', '/'))]

    def _liwan_has_numbered_documents(self):
        """Whether one of these journals has given a document its number, whatever the state of that document is now."""
        return bool(self._liwan_elevated().env['account.move'].search_count(self._liwan_numbered_documents_domain(), limit=1))

    def _liwan_sale_codes(self):
        """The codes these sales journals are known by: their own and that of each series they have issued (``sale_codes``)."""
        journals = self._liwan_elevated()
        codes = set(journals.mapped('code'))
        for is_debit_note in (False, True):
            series = journals.env['account.move']._read_group(
                [*self._liwan_numbered_documents_domain(), ('debit_origin_id', '!=' if is_debit_note else '=', False)],
                ['sequence_prefix', 'move_type'],
            )
            codes.update(issued_code(prefix, move_type, is_debit_note) for prefix, move_type in series)
        return codes

    def _liwan_last_numbers(self):
        """The last number these sales journals have given in each series, by its ``sequence_prefix``."""
        return {
            prefix or '': last_number for prefix, last_number in self._liwan_elevated().env['account.move']._read_group(
                self._liwan_numbered_documents_domain(), ['sequence_prefix'], ['sequence_number:max'],
            )
        }

    def _liwan_would_repeat_numbers(self):
        """Whether this sales journal, if active, could give a number that an active one of the establishment may give, or that any
        other one, archived or not, has given."""
        self.ensure_one()
        others = self._liwan_elevated().search([
            ('id', '!=', self.id), ('type', '=', 'sale'), ('liwan_establishment_id', '=', self.company_id.root_id.id),
        ])
        codes, active_codes = self._liwan_sale_codes(), others.filtered('active')._liwan_sale_codes()
        return (
            any(clashes(code, active_codes) for code in codes)
            or repeats(codes, self._liwan_last_numbers(), others._liwan_last_numbers())
        )

    def _liwan_free_sale_code(self, company, code, taken=()):
        """``code`` when a sales journal of ``company`` may carry it (``sale_codes``), else the next free one. ``self`` is the
        journal that takes the code, empty for a new one; ``taken`` are codes about to be used."""
        others = self._liwan_elevated().search([
            ('id', 'not in', self.ids),
            '|', ('company_id', '=', company.id),
            '&', ('type', '=', 'sale'), ('liwan_establishment_id', '=', company.root_id.id),
        ])
        sale_codes = {*others.filtered(lambda journal: journal.type == 'sale')._liwan_sale_codes(), *taken}
        company_codes = set(others.filtered(lambda journal: journal.company_id == company).mapped('code'))
        code = code[:CODE_SIZE]
        if code in company_codes or clashes(code, sale_codes):
            return next_free_code(code, sale_codes, company_codes)
        return code

    def _liwan_require_free_sale_code(self, company, code, taken=()):
        """Refuse a sales code that is not free, offering one that is. Who uses it is not said: the user may not read that branch."""
        free_code = self._liwan_free_sale_code(company, code, taken)
        if free_code != code[:CODE_SIZE]:
            raise PostingRefused(
                self.env._(
                    'The code %(code)s is used in this company or in another branch, or its documents could take the numbers of '
                    'a journal there. %(free_code)s is free.', code=code, free_code=free_code,
                ),
                'journal_code_taken', 'code', {'free_code': free_code},
            )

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

    def _liwan_zatca_linked(self):
        """Whether the journal is linked to ZATCA, so that its documents are real ones: it has a certificate, and of the
        production environment. A certificate of a test environment counts only where the operator allows test documents
        (``test_documents_allowed``). An expired certificate is still a link.

        A real boolean: the stock helper answers with the certificate secret itself.
        """
        self.ensure_one()
        return bool(self._l10n_sa_ready_to_submit_einvoices()) and (
            self.company_id._liwan_zatca_runtime_mode() == PRODUCTION_API_MODE or test_documents_allowed()
        )

    def _liwan_zatca_test_link(self):
        """Whether the journal has a certificate, but one of a test environment that does not count here."""
        return bool(self._l10n_sa_ready_to_submit_einvoices()) and not self._liwan_zatca_linked()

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
