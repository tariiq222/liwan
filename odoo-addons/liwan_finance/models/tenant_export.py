# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Finance datasets of the tenant export: chart of accounts, journals, taxes, entries, payments, partners and Zakat.

Every dataset uses an explicit column allowlist so ZATCA CSID payloads, signing certificates, private keys, EDI secrets
and portal access tokens are never exported.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    BATCH_ROWS,
    REASON_CREDENTIALS,
    REASON_LOG,
    REASON_RUNTIME,
    model_dataset,
)
from odoo.addons.liwan_finance.models.credit_limit import CREDIT_LIMIT_KEYS
from odoo.addons.liwan_finance.models.finance_settings import CHOICE_KEYS, MODULE_KEYS

APP = 'finance'
PARTNER_SCOPE = 'Only accounting partners (customers and vendors with a non-zero customer or supplier rank).'
MOVE_LINE_SCOPE = (
    'Excludes journal items of entries governed by dedicated payroll or compensation capabilities.'
)

JOURNAL_FIELDS = (
    'id',
    'name',
    'code',
    'type',
    'active',
    'company_id',
    'currency_id',
    'default_account_id',
    'suspense_account_id',
    'profit_account_id',
    'loss_account_id',
    'bank_account_id',
    'check_manual_sequencing',
    'bank_statements_source',
    'sequence',
    'refund_sequence',
    'payment_sequence',
    'invoice_reference_type',
    'invoice_reference_model',
    'create_date',
    'write_date',
)
ACCOUNT_FIELDS = (
    'id',
    'code',
    'name',
    'account_type',
    'reconcile',
    'active',
    'currency_id',
    'company_ids',
    'tax_ids',
    'tag_ids',
    'non_trade',
    'note',
    'create_date',
    'write_date',
)
TAX_FIELDS = (
    'id',
    'name',
    'type_tax_use',
    'tax_scope',
    'amount_type',
    'amount',
    'active',
    'company_id',
    'country_id',
    'tax_group_id',
    'sequence',
    'invoice_label',
    'price_include_override',
    'include_base_amount',
    'is_base_affected',
    'tax_exigibility',
    'l10n_sa_is_retention',
    'l10n_sa_exemption_reason_code',
    'fiscal_position_ids',
    'original_tax_ids',
    'description',
    'create_date',
    'write_date',
)
FISCAL_POSITION_FIELDS = (
    'id',
    'name',
    'active',
    'company_id',
    'auto_apply',
    'sequence',
    'country_id',
    'country_group_id',
    'tax_ids',
    'create_date',
    'write_date',
)
MOVE_FIELDS = (
    'id',
    'auto_post', 'auto_post_until', 'auto_post_origin_id',
    'liwan_recurring_author_id', 'liwan_recurring_anchor_date', 'liwan_hold_reason',
    'name',
    'ref',
    'date',
    'state',
    'move_type',
    'journal_id',
    'company_id',
    'partner_id',
    'commercial_partner_id',
    'currency_id',
    'invoice_date',
    'invoice_date_due',
    'delivery_date',
    'taxable_supply_date',
    'invoice_payment_term_id',
    'fiscal_position_id',
    'payment_reference',
    'invoice_origin',
    'invoice_user_id',
    'amount_untaxed',
    'amount_tax',
    'amount_total',
    'amount_residual',
    'amount_untaxed_signed',
    'amount_tax_signed',
    'amount_total_signed',
    'amount_residual_signed',
    'payment_state',
    'reversed_entry_id',
    'origin_payment_id',
    'posted_before',
    'liwan_closing_year',
    'l10n_sa_uuid',
    'l10n_sa_chain_index',
    'narration',
    'create_date',
    'write_date',
)
MOVE_LINE_FIELDS = (
    'id',
    'move_id',
    'move_name',
    'journal_id',
    'company_id',
    'date',
    'parent_state',
    'sequence',
    'display_type',
    'account_id',
    'partner_id',
    'name',
    'product_id',
    'product_uom_id',
    'quantity',
    'price_unit',
    'discount',
    'price_subtotal',
    'price_total',
    'debit',
    'credit',
    'balance',
    'amount_currency',
    'currency_id',
    'company_currency_id',
    'tax_ids',
    'tax_line_id',
    'tax_base_amount',
    'liwan_purchase_nature',
    'analytic_distribution',
    'date_maturity',
    'reconciled',
    'matching_number',
    'amount_residual',
    'amount_residual_currency',
    'payment_id',
    'check_deposit_id',
    'create_date',
    'write_date',
)
PAYMENT_FIELDS = (
    'id',
    'name',
    'date',
    'state',
    'payment_type',
    'partner_type',
    'partner_id',
    'journal_id',
    'company_id',
    'currency_id',
    'amount',
    'amount_company_currency_signed',
    'memo',
    'payment_reference',
    'move_id',
    'partner_bank_id',
    'payment_method_id',
    'is_reconciled',
    'is_matched',
    'is_sent',
    'liwan_is_cheque',
    'check_number',
    'liwan_cheque_number',
    'liwan_cheque_bank_name',
    'liwan_cheque_maturity_date',
    'liwan_cheque_bounced_move_id',
    'liwan_cheque_bounce_date',
    'liwan_cheque_bounce_reason',
    'should_withhold_tax',
    'create_date',
    'write_date',
)
# The stock payment withholding lines (l10n_account_withholding_tax): the deducted withholding a payment carried.
PAYMENT_WITHHOLDING_FIELDS = (
    'id',
    'payment_id',
    'company_id',
    'tax_id',
    'name',
    'base_amount',
    'amount',
    'account_id',
    'analytic_distribution',
    'create_date',
    'write_date',
)
PARTNER_FIELDS = (
    'id',
    'name',
    'vat',
    'company_registry',
    'is_company',
    'customer_rank',
    'supplier_rank',
    'street',
    'city',
    'state_id',
    'country_id',
    'property_account_position_id',
    'liwan_non_resident',
    'email',
    'phone',
    'active',
    'company_id',
    'create_date',
    'write_date',
)
SETTINGS_FIELDS = (
    'id',
    'company_id',
    'revision',
    *(f'module_{key}' for key in MODULE_KEYS),
    *CHOICE_KEYS,
    *CREDIT_LIMIT_KEYS,
    'payment_reminders_enabled',
    'approved_invoice_max_age_days',
    'create_date',
    'write_date',
)
RECONCILE_MODEL_FIELDS = (
    'id',
    'company_id',
    'name',
    'active',
    'sequence',
    'trigger',
    'match_journal_ids',
    'match_partner_ids',
    'match_amount',
    'match_amount_min',
    'match_amount_max',
    'match_label',
    'match_label_param',
    'create_date',
    'write_date',
)
RECONCILE_MODEL_LINE_FIELDS = (
    'id',
    'model_id',
    'company_id',
    'sequence',
    'account_id',
    'partner_id',
    'label',
    'amount_type',
    'amount_string',
    'tax_ids',
    'analytic_distribution',
)
BANK_PROPOSAL_FIELDS = (
    'id',
    'company_id',
    'statement_line_id',
    'reconcile_model_id',
    'state',
    'decided_by_id',
    'decided_at',
    'rejection_reason',
    'create_date',
    'write_date',
)
PAID_ANNOUNCEMENT_FIELDS = (
    'id',
    'company_id',
    'move_id',
    'announced_at',
    'commercial_partner_id',
    'customer_external_ref',
    'create_date',
)
PAID_ANNOUNCEMENT_LINE_FIELDS = (
    'id',
    'company_id',
    'announcement_id',
    'position',
    'product_code',
    'quantity',
)
ZAKAT_ADJUSTMENT_FIELDS = (
    'id',
    'company_id',
    'date_to',
    'kind',
    'label',
    'amount',
    'note',
    'create_date',
    'write_date',
)
ZAKAT_REVIEW_FIELDS = (
    'id',
    'company_id',
    'date_to',
    'note',
    'base',
    'zakat_due',
    'fingerprint',
    'create_date',
    'write_date',
)


class LiwanFinanceTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        line_scope = self.env['liwan.finance.line.payload']._liwan_line_scope()
        line_domain = [('move_id', 'not any', line_scope[0])] if line_scope else ()
        line_filter_scope = MOVE_LINE_SCOPE if line_scope else None
        return [
            *super()._liwan_export_datasets(),
            model_dataset(self.env, APP, 'finance_journals', 'Journals', 'account.journal', fields=JOURNAL_FIELDS),
            model_dataset(self.env, APP, 'finance_accounts', 'Chart of accounts', 'account.account', fields=ACCOUNT_FIELDS),
            model_dataset(self.env, APP, 'finance_taxes', 'Taxes', 'account.tax', fields=TAX_FIELDS),
            model_dataset(
                self.env, APP, 'finance_fiscal_positions', 'Fiscal positions', 'account.fiscal.position',
                fields=FISCAL_POSITION_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_moves', 'Journal entries & invoices', 'account.move',
                fields=MOVE_FIELDS, attachments=True,
            ),
            model_dataset(
                self.env, APP, 'finance_move_lines', 'Journal items', 'account.move.line',
                fields=MOVE_LINE_FIELDS, domain=line_domain, scope=line_filter_scope,
            ),
            model_dataset(self.env, APP, 'finance_payments', 'Payments', 'account.payment', fields=PAYMENT_FIELDS),
            model_dataset(self.env, APP, 'finance_check_deposits', 'Cheque deposits', 'account.check.deposit',
                          fields=('id', 'company_id', 'name', 'state', 'deposit_date', 'journal_id', 'bank_journal_id',
                                  'currency_id', 'move_id', 'check_payment_ids', 'total_amount', 'check_count')),
            model_dataset(
                self.env, APP, 'finance_entry_templates', 'Entry templates', 'account.move.template',
                fields=('id', 'name', 'company_id', 'journal_id', 'ref', 'active', 'create_date', 'write_date'),
            ),
            model_dataset(
                self.env, APP, 'finance_entry_template_lines', 'Entry template lines', 'account.move.template.line',
                fields=('id', 'template_id', 'sequence', 'name', 'account_id', 'partner_id', 'analytic_distribution',
                        'type', 'python_code', 'move_line_type', 'company_id'),
            ),
            model_dataset(
                self.env, APP, 'finance_payment_withholding', 'Payment withholding', 'account.payment.withholding.line',
                fields=PAYMENT_WITHHOLDING_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_partners', 'Finance partners', 'res.partner',
                fields=PARTNER_FIELDS,
                domain=['|', ('supplier_rank', '>', 0), ('customer_rank', '>', 0)],
                scope=PARTNER_SCOPE,
            ),
            self._liwan_export_partner_credit_limits(),
            model_dataset(
                self.env, APP, 'finance_settings', 'Settings', 'liwan.finance.settings', fields=SETTINGS_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_currency_rates', 'Currency rates', 'res.currency.rate',
                fields=('id', 'company_id', 'currency_id', 'name', 'rate'),
            ),
            model_dataset(
                self.env, APP, 'finance_fx_revaluations', 'Currency revaluations', 'liwan.finance.fx.revaluation',
                fields=('id', 'company_id', 'date', 'state', 'method', 'reversal', 'move_id', 'reversal_move_id',
                        'basis_digest', 'rate_digest', 'cancel_reason', 'cancelled_by_id', 'revision'),
            ),
            model_dataset(
                self.env, APP, 'finance_fx_revaluation_lines', 'Currency revaluation bases', 'liwan.finance.fx.revaluation.line',
                fields=('id', 'company_id', 'run_id', 'account_id', 'partner_id', 'item_id', 'currency_id', 'date_maturity',
                        'residual_currency', 'residual_company', 'rate', 'target', 'previous', 'adjustment'),
                domain=[('item_id.move_id', 'not any', line_scope[0])] if line_scope else (), scope=line_filter_scope,
            ),
            model_dataset(
                self.env, APP, 'finance_posting_policies', 'Posting policies', 'liwan.finance.posting.policy',
                fields=('id', 'company_id', 'settings_id', 'kind', 'approval', 'threshold', 'currency_id',
                        'process_id', 'segregation', 'invoice_date_on_post', 'write_date'),
            ),
            model_dataset(
                self.env, APP, 'finance_payment_reminder_steps', 'Payment reminder days',
                'liwan.finance.payment.reminder.step', fields=('id', 'company_id', 'settings_id', 'offset_days'),
            ),
            model_dataset(
                self.env, APP, 'finance_payment_reminders', 'Payment reminders sent', 'liwan.finance.payment.reminder',
                fields=('id', 'company_id', 'move_id', 'offset_days', 'due_date', 'mail_id', 'create_date'),
            ),
            model_dataset(
                self.env, APP, 'finance_paid_announcements', 'Paid invoice announcements', 'liwan.finance.paid.announcement',
                fields=PAID_ANNOUNCEMENT_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_paid_announcement_lines', 'Paid invoice announcement lines',
                'liwan.finance.paid.announcement.line', fields=PAID_ANNOUNCEMENT_LINE_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_payment_intents', 'Payment allocations', 'liwan.finance.payment.intent',
                fields=('id', 'company_id', 'payment_id', 'move_line_id', 'amount', 'currency_id', 'residual', 'residual_currency'),
            ),
            model_dataset(
                self.env, APP, 'finance_reconcile_models', 'Bank reconciliation rules', 'account.reconcile.model',
                fields=RECONCILE_MODEL_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_reconcile_model_lines', 'Bank reconciliation rule lines', 'account.reconcile.model.line',
                fields=RECONCILE_MODEL_LINE_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_bank_proposals', 'Bank reconciliation proposals', 'liwan.finance.bank.proposal',
                fields=BANK_PROPOSAL_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_zakat_adjustments', 'Zakat adjustments', 'liwan.finance.zakat.adjustment',
                fields=ZAKAT_ADJUSTMENT_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'finance_zakat_reviews', 'Zakat reviews', 'liwan.finance.zakat.review',
                fields=ZAKAT_REVIEW_FIELDS,
            ),
        ]

    @api.model
    def _liwan_export_partner_credit_limits(self):
        """Per-company commercial party credit-limit overrides (configured limits only, never balances)."""
        env = self.env
        domain = ['|', ('liwan_party', '=', True), '|', ('supplier_rank', '>', 0), ('customer_rank', '>', 0)]

        def rows(after, limit):
            companies = env['res.company'].with_context(active_test=False).search([], order='id')
            company_count = max(1, len(companies))
            partner_limit = max(1, min(BATCH_ROWS, limit // company_count))
            out, last, done = [], after, False
            while (not out or len(out) + company_count <= limit) and not done:
                partners = env['res.partner'].with_context(active_test=False).search(
                    [*domain, ('id', '>', last)], order='id', limit=partner_limit,
                )
                if not partners:
                    done = True
                    break
                last = partners[-1].id
                done = len(partners) < partner_limit
                commercial = partners.filtered(lambda partner: partner.commercial_partner_id == partner)
                if commercial:
                    for company in companies:
                        scoped_partners = commercial.filtered(
                            lambda partner, cid=company.id: not partner.company_id or partner.company_id.id == cid,
                        ).with_company(company).with_context(allowed_company_ids=[company.id], active_test=False)
                        currency = company.currency_id
                        for partner in scoped_partners:
                            if partner.use_partner_credit_limit:
                                out.append([company.id, partner.id, currency.name, currency.round(partner.credit_limit) + 0.0])
                env.invalidate_all()
            return out, last, done

        return {
            'app': APP,
            'key': 'finance_partner_credit_limits',
            'title': 'Partner credit limits',
            'models': ('res.partner',),
            'header': ['company_id', 'partner_id', 'currency', 'credit_limit'],
            'rows': rows,
            'files': None,
            'filter': {
                'model': 'res.partner',
                'domain': domain,
                'scope': 'Only per-company credit-limit overrides of commercial parties (active and archived).',
            },
        }

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            'certificate.certificate': REASON_CREDENTIALS,
            'certificate.key': REASON_CREDENTIALS,
            'liwan.finance.audit.event': REASON_LOG,
            'liwan.finance.idempotency': REASON_RUNTIME,
        }
