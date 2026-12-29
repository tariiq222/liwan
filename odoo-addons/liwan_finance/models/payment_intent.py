# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A deferred register operation: the selected open items, never an accounting match."""
import hashlib
import json

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .posting_gate import PostingRefused
from .vendor_withholding import check_register
from odoo.addons.liwan_core.models.protected_write import marked

PAYMENT_FIELDS = frozenset({
    'date', 'amount', 'payment_type', 'partner_type', 'memo', 'journal_id', 'company_id',
    'currency_id', 'partner_id', 'partner_bank_id', 'payment_method_line_id', 'destination_account_id',
    'payment_token_id',
    'liwan_is_cheque', 'check_number', 'liwan_cheque_number', 'liwan_cheque_bank_name', 'liwan_cheque_maturity_date',
})
# What the stock withholding preparer adds to a registration (l10n_account_withholding_tax): only a registration carries it.
WITHHOLDING_FIELDS = frozenset({'should_withhold_tax', 'withholding_line_ids', 'outstanding_account_id'})
REGISTER = 'liwan.finance.payment_register'


def _stale(env):
    return PostingRefused(env._('The settlement details changed. Cancel the draft and register the payment again.'),
                          'payment_intent_stale', 'invoice_ids')


def pin_withholding_outstanding(wizard):
    """Stock proposes the withholding outstanding account of the latest payment of the same method, so a draft's own
    payment would change its recomputation. Keep the payment's ordinary outstanding account instead, the same at
    registration, preparation and posting."""
    if wizard.withholding_outstanding_account_id:
        wizard.withholding_outstanding_account_id = False


def _calculation(wizard):
    """Single grouped batch, using the same CE preparer for both preparation and execution."""
    wizard.ensure_one()
    pin_withholding_outstanding(wizard)
    if len(wizard.batches) != 1 or not wizard.group_payment or not wizard.can_edit_wizard:
        raise PostingRefused(wizard.env._('Select invoices payable in a single batch.'), 'invalid', 'invoice_ids')
    batch = wizard.batches[0]
    lines = batch['lines']
    bank = wizard._get_batch_account(batch)
    if wizard.require_partner_bank_account and (not bank or not bank.allow_out_payment):
        raise PostingRefused(wizard.env._('Validate the recipient bank account before paying.'), 'invalid', 'invoice_ids')
    if (not wizard.payment_method_line_id or wizard.payment_method_line_id not in wizard.available_payment_method_line_ids
            or wizard.journal_id not in wizard.available_journal_ids
            or lines.currency_id != wizard.currency_id or lines.company_id != wizard.company_id
            or len(lines.account_id) != 1 or not lines.account_id.reconcile):
        raise PostingRefused(wizard.env._('Check the payment method, account and currency.'), 'invalid', 'payment_method_line_id')
    values = wizard._create_payment_vals_from_wizard(batch)
    # CE can choose an early discount and generate write-offs. Bind that exact choice, including
    # the conversion rate, without persisting a second set of ledger lines or any wizard record.
    rate = wizard.currency_id._get_conversion_rate(wizard.currency_id, wizard.company_currency_id,
                                                   wizard.company_id, wizard.payment_date)
    return lines, values, rate


def _withholding_facts(withholding_lines):
    """The semantic withholding of a payment or register wizard, without transient ids, sorted."""
    return sorted(
        (line.tax_id.id, line.account_id.id, line.comodel_currency_id.id, line.base_amount, line.amount,
         json.dumps(line.analytic_distribution or {}, sort_keys=True))
        for line in withholding_lines
    )


def _fingerprint_values(values):
    """The language-independent accounting facts of ``values`` for the intent fingerprint.

    Stock ``account.move._get_invoice_counterpart_amls_for_early_payment_discount`` writes translated display labels
    (``Early Payment Discount``, ``Early Payment Discount (%s)`` with ``tax.name``, ``Early Payment Discount (Exchange
    Difference)``) into ``write_off_line_vals[*]['name']``. Stripping ``name`` keeps every accounting fact bound across
    session languages while leaving ``values`` untouched for journal entry generation.
    """
    if not values.get('write_off_line_vals'):
        return values
    return {
        **values,
        'write_off_line_vals': [
            {key: value for key, value in line.items() if key != 'name'}
            for line in values['write_off_line_vals']
        ],
    }


def _intent_values(payment, lines, values, rate):
    bound = _fingerprint_values(values)
    remaining = payment.amount
    rows = []
    # Match CE's maturity ordering, including its tie breakers, when an amount is only partial.
    for line in lines.sorted(lambda item: (item.date_maturity or item.date, item.amount_currency, item.balance)):
        amount = min(remaining, abs(line.amount_residual_currency))
        remaining = payment.currency_id.round(remaining - amount)
        facts = (bound, rate, line.move_id.id, line.move_id.move_type, line.move_id.invoice_payment_term_id.id, line.date_maturity,
                 line.account_id.id, line.partner_id.id, line.discount_date, line.discount_amount_currency)
        rows.append({
            'payment_id': payment.id, 'move_line_id': line.id, 'currency_id': line.currency_id.id,
            'amount': amount, 'residual': line.amount_residual, 'residual_currency': line.amount_residual_currency,
            'fingerprint': hashlib.sha256(json.dumps(facts, default=str, sort_keys=True).encode()).hexdigest(),
        })
    if remaining or not rows:
        raise _stale(payment.env)
    return rows


class LiwanFinancePaymentIntent(models.Model):
    _name = 'liwan.finance.payment.intent'
    _description = 'LiwanOS draft payment allocation'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'id'

    payment_id = fields.Many2one('account.payment', required=True, ondelete='cascade', index=True, check_company=True)
    company_id = fields.Many2one(related='payment_id.company_id', store=True, index=True)
    move_line_id = fields.Many2one('account.move.line', required=True, ondelete='restrict', index=True, check_company=True)
    currency_id = fields.Many2one('res.currency', required=True)
    company_currency_id = fields.Many2one(related='company_id.currency_id')
    amount = fields.Monetary(required=True)
    residual = fields.Monetary(required=True, currency_field='company_currency_id')
    residual_currency = fields.Monetary(required=True)
    fingerprint = fields.Char(required=True)

    _line_unique = models.Constraint('UNIQUE(payment_id, move_line_id)', 'A payment can target an item only once.')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('Payment allocations are set by payment registration.'))

    def write(self, vals):
        raise AccessError(self.env._('Payment allocations cannot be edited.'))

    def unlink(self):
        raise AccessError(self.env._('Payment allocations are released by posting or cancelling the payment.'))

    @api.model
    def _liwan_prepare(self, wizard, invoices, cheque_values=None):
        lines, values, rate = _calculation(wizard)
        if set(lines.move_id.ids) != set(invoices.ids):
            raise _stale(self.env)
        keys = PAYMENT_FIELDS | WITHHOLDING_FIELDS
        with marked(self.env, {REGISTER: wizard.ids}):
            payment = self.env['account.payment'].create({
                **{key: values[key] for key in keys if key in values}, **(cheque_values or {}),
            })
        if not payment.outstanding_account_id:
            raise PostingRefused(self.env._('Set an outstanding account before paying invoices.'), 'invalid', 'journal_id')
        super().create(_intent_values(payment, lines, values, rate))
        return payment

    def _liwan_release(self):
        return super().unlink()

    def _liwan_recalculate(self, payment):
        """Called with the original payment, source moves, items and allocations locked."""
        invoices = self.move_line_id.move_id
        invoices.check_access('read')
        self.move_line_id.check_access('read')
        if (not payment.outstanding_account_id or not payment.journal_id.active or payment.move_id
                or payment.company_id != invoices.company_id or payment.currency_id != invoices.currency_id
                or payment.partner_id.commercial_partner_id != invoices.commercial_partner_id
                or any(invoice.state != 'posted' for invoice in invoices)
                or any(row.move_line_id.reconciled or row.residual != row.move_line_id.amount_residual
                       or row.residual_currency != row.move_line_id.amount_residual_currency for row in self)):
            raise _stale(self.env)
        wizard = self.env['account.payment.register'].with_context(active_model='account.move', active_ids=invoices.ids).create({
            'journal_id': payment.journal_id.id, 'payment_date': payment.date, 'amount': payment.amount,
            'payment_method_line_id': payment.payment_method_line_id.id, 'communication': payment.memo, 'group_payment': True,
        })
        check_register(wizard, invoices)
        lines, values, rate = _calculation(wizard)
        rows = _intent_values(payment, lines, values, rate)
        if _withholding_facts(payment.withholding_line_ids) != _withholding_facts(wizard.withholding_line_ids) or len(rows) != len(self) or any(
            row.move_line_id.id != data['move_line_id'] or row.amount != data['amount']
            or row.currency_id.id != data['currency_id'] or row.fingerprint != data['fingerprint']
            for row, data in zip(self, rows)
        ):
            raise _stale(self.env)
        return wizard, values

    def _liwan_settle(self, payment, wizard):
        lines = self.move_line_id
        if not payment.move_id or payment.move_id.state != 'posted':
            raise _stale(self.env)
        batch = {'payment': payment, 'to_reconcile': lines, 'batch': wizard.batches[0]}
        if wizard.writeoff_is_exchange_account and wizard.currency_id == wizard.company_currency_id:
            batch['rate'] = abs(sum(lines.mapped('amount_residual_currency')) / payment.amount)
        wizard._reconcile_payments([batch], edit_mode=True)
        counterpart = payment.move_id.line_ids.filtered(lambda line: line.account_id == lines.account_id)
        if not counterpart or not all(counterpart.mapped('reconciled')):
            raise _stale(self.env)
        self._liwan_release()
