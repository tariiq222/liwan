# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from . import approval_control as control
from .account_payment_cheque import (
    BOUNCE_FIELDS,
    CHECK_METHOD,
    CHEQUE_BOUNCE,
    CHEQUE_PRINT,
    fence_cheque_settings,
    validate_check_number,
)
from .payment_intent import PAYMENT_FIELDS, REGISTER, WITHHOLDING_FIELDS
from .payment_transaction import gateway_ids
from .posting_gate import PostingRefused, is_period_locked
from .posting_source import source_kind
from .vendor_withholding import (
    REGISTERED,
    check_advance_payment,
    default_outstanding_account,
)
from odoo.addons.liwan_core.models.protected_write import marked

PAIR = 'paired_internal_transfer_payment_id'
PAIR_UPDATE = 'liwan.finance.transfer'
PROTECTED = {PAIR, 'payment_transaction_id', 'move_id', 'liwan_intent_ids'}
ENTRY_INPUTS = ('write_off_line_vals', 'force_balance', 'line_ids')


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    def _init_payments(self, to_process, edit_mode=False):
        """Only the CE calculator can supply ledger inputs for an immediate registration. The payments it creates are
        settlements of the selected bills, never advances (``vendor_withholding.advance_blocked``)."""
        with marked(self.env, {REGISTER: self.ids}):
            payments = super()._init_payments(to_process, edit_mode=edit_mode)
        self.env.cr.precommit.data.setdefault(REGISTERED, set()).update(payments.ids)
        return payments


class AccountPaymentWithholdingLine(models.Model):
    """The stock payment withholding lines are evidence of a registration: created only by it, written only while the
    payment posts (stock numbers the line then), never removed but with their payment."""
    _inherit = 'account.payment.withholding.line'

    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.su or self.env.cr.precommit.data.get(REGISTER)):
            raise AccessError(self.env._('Withholding is derived from the bills by payment registration.'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and any(not control.is_posting(line.payment_id) for line in self):
            raise AccessError(self.env._('Withholding lines cannot be edited: cancel the payment and register it again.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise AccessError(self.env._('Withholding lines cannot be removed: cancel the payment instead.'))
        return super().unlink()


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    liwan_intent_ids = fields.One2many('liwan.finance.payment.intent', 'payment_id', copy=False, readonly=True)

    def _liwan_posting_kind(self):
        self.ensure_one()
        kinds = self.env['account.move']._liwan_posting_kinds()
        if self.payment_transaction_id and self.payment_transaction_id.id in gateway_ids(self.env):
            return kinds['gateway_payment']
        return source_kind(self) or kinds['payment']

    def _get_outstanding_account(self, payment_type):
        """Override reason: stock resolves the chart's outstanding account by switching ``allowed_company_ids`` to the
        root company, which raises AccessError for a branch user who is not a member of the root, although the account
        is one of the shared chart they read. A branch payment gets the same account by its reference; a root company
        keeps stock. Remove when ``test_stock_still_switches_to_the_root_company`` fails: stock no longer needs the
        root membership (docs/odoo-update-assessment.md, section 9)."""
        company = self.company_id
        if company == company.root_id:
            return super()._get_outstanding_account(payment_type)
        account = default_outstanding_account(company, payment_type)
        if not account:
            raise UserError(self.env._('No outstanding account could be found to make the payment'))
        return account

    def _liwan_pair(self, inbound):
        self.ensure_one()
        inbound.ensure_one()
        if ((self.payment_type, inbound.payment_type) != ('outbound', 'inbound') or self.company_id != inbound.company_id
                or any(p.state != 'draft' or p[PAIR] or p.liwan_approval_request_id or p.liwan_intent_ids or p.liwan_is_cheque for p in self | inbound)):
            raise AccessError(self.env._('The transfer legs are incompatible.'))
        super().write({PAIR: inbound.id})
        super(AccountPayment, inbound).write({PAIR: self.id})

    def _liwan_require_postable(self):
        for payment in self:
            kind = payment._liwan_posting_kind()
            gateway_refund = (kind.name == 'gateway_payment' and payment.payment_type == 'outbound'
                              and payment.payment_transaction_id.operation == 'refund')
            if kind.system and not gateway_refund:
                continue
            # A gateway refund respects fiscal and hard locks; a sales lock may leave only its credit note waiting.
            journal = None if gateway_refund else payment.journal_id
            if is_period_locked(payment.date, journal, company=payment.company_id):
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=payment.date), 'period_locked', 'date',
                )
            if kind.system:
                continue
            if payment.state != 'draft':
                raise PostingRefused(self.env._('Only draft payments can be posted.'), 'not_draft')
            if payment.liwan_is_cheque:
                payment._liwan_validate_cheque(require_current_account=True)
            # A draft made before enforce or before its party was flagged is checked again when it posts.
            check_advance_payment(payment)
            control.check_post(payment)

    @api.model_create_multi
    def create(self, vals_list):
        control.guard_create(self, vals_list)
        clean, extras = [], []
        for values in vals_list:
            values = dict(values)
            if BOUNCE_FIELDS.intersection(values) or any(self.env.context.get(f'default_{key}') for key in BOUNCE_FIELDS):
                raise AccessError(self.env._('Record a cheque return through its bounce action.'))
            method_id = values.get('payment_method_line_id', self.env.context.get('default_payment_method_line_id'))
            if self.env['account.payment.method.line'].browse(method_id).code == CHECK_METHOD:
                if 'liwan_is_cheque' in values and not values['liwan_is_cheque']:
                    raise PostingRefused(self.env._('The cheque payment method requires a cheque.'), 'invalid', 'payment_method_line_id')
                values['liwan_is_cheque'] = True
            if values.get('liwan_is_cheque', self.env.context.get('default_liwan_is_cheque')):
                journal = self.env['account.journal'].browse(values.get('journal_id', self.env.context.get('default_journal_id')))
                company = self.env['res.company'].browse(values.get('company_id', self.env.context.get('default_company_id')))
                control.lock_policies(company or journal.company_id or self.env.company)
                self.env['liwan.finance.settings']._liwan_require_module('cheques', company or journal.company_id or self.env.company)
            number = values.get('check_number', self.env.context.get('default_check_number'))
            if number:
                validate_check_number(self.env, number)
            transaction = values.get('payment_transaction_id') or self.env.context.get('default_payment_transaction_id')
            if ((transaction and transaction not in gateway_ids(self.env))
                    or any(values.get(key) or self.env.context.get('default_' + key) for key in PROTECTED - {'payment_transaction_id'})
                    or values.get('state', self.env.context.get('default_state', 'draft')) != 'draft'):
                raise AccessError(self.env._('Create payments as drafts without accounting links.'))
            # CE generates a move and sets in_process even for an empty write-off list. Defer
            # generation until after the policy checks; ordinary payments need no special input.
            special = {key: values.pop(key) for key in ENTRY_INPUTS if key in values}
            if any(special.values()) and not (transaction or self.env.cr.precommit.data.get(REGISTER)):
                raise AccessError(self.env._('Create payments as drafts without accounting links.'))
            # Withholding comes from the stock register preparer, derived from the bills; nobody types it.
            if ((values.get('withholding_line_ids') or values.get('should_withhold_tax'))
                    and not self.env.cr.precommit.data.get(REGISTER)):
                raise AccessError(self.env._('Withholding is derived from the bills by payment registration.'))
            extras.append(special)
            clean.append(values)
        payments = super().create(clean)
        inferred = payments.filtered(lambda payment: payment.payment_method_code == CHECK_METHOD and not payment.liwan_is_cheque)
        for payment in inferred:
            control.lock_policies(payment.company_id)
        if inferred:
            super(AccountPayment, inferred).write({'liwan_is_cheque': True})
        payments._liwan_validate_cheque(require_current_account=True)
        cheques = payments.filtered('liwan_is_cheque')
        for company in cheques.company_id.sorted('id'):
            control.lock_policies(company)
        fence_cheque_settings(cheques.company_id)
        for payment, special in zip(payments, extras):
            if any(special.values()):
                control.lock_documents(payment)
                payment._liwan_require_postable()
                with control.posting(payment):
                    payment._generate_journal_entry(**special)
                    # The register and gateway callers still run action_post, which owns the transition.
                    payment.state = 'draft'
        return payments

    def write(self, vals):
        if BOUNCE_FIELDS.intersection(vals) and any(self.env.context.get('liwan_cheque_origin') != (CHEQUE_BOUNCE, payment.id) for payment in self):
            raise AccessError(self.env._('Record a cheque return through its bounce action.'))
        if 'liwan_is_cheque' in vals and any(payment.liwan_is_cheque != vals['liwan_is_cheque'] for payment in self):
            raise PostingRefused(self.env._('The cheque flag cannot be changed.'), 'invalid', 'is_cheque')
        if vals.get('check_number'):
            validate_check_number(self.env, vals['check_number'])
        ordinary = self.filtered(lambda payment: not control.is_posting(payment))
        changed_cheques = ordinary.filtered('liwan_is_cheque')
        print_transition = changed_cheques.filtered(lambda payment: self.env.context.get('liwan_cheque_origin') == (CHEQUE_PRINT, payment.id))
        cheque_inputs = PAYMENT_FIELDS | {'outstanding_account_id'}
        if cheque_inputs.intersection(vals) or 'is_sent' in vals or vals.get('state') in ('draft', 'canceled', 'rejected'):
            for payment in changed_cheques:
                control.lock_policies(payment.company_id)
            control.lock(changed_cheques)
            changed_cheques._liwan_require_cheques()
        if cheque_inputs.intersection(vals) or 'is_sent' in vals:
            if any(payment.state != 'draft' for payment in changed_cheques - print_transition):
                raise PostingRefused(self.env._('Only a draft cheque can be edited.'), 'not_draft')
        if 'company_id' in vals and any(payment.company_id.id != vals['company_id'] for payment in changed_cheques):
            raise PostingRefused(self.env._('A cheque cannot change its company.'), 'invalid', 'company_id')
        if vals.get('state') in ('draft', 'canceled', 'rejected'):
            if changed_cheques.move_id:
                changed_cheques.move_id.invalidate_recordset()
                changed_cheques.move_id.line_ids.invalidate_recordset()
                deposits = changed_cheques.move_id.line_ids.check_deposit_id
                control.lock(deposits)
                moves = changed_cheques.move_id | deposits.move_id
                control.lock(moves)
                control.lock(moves.line_ids)
                changed_cheques.invalidate_recordset()
                if deposits:
                    deposits.invalidate_recordset()
            changed_cheques._liwan_guard_cheque_action('reset_to_draft' if vals['state'] == 'draft' else 'cancel')
            for payment in changed_cheques.filtered(lambda item: item.state in ('in_process', 'paid')):
                deposit = payment._liwan_cheque_deposit()
                if deposit.state == 'draft':
                    deposit._liwan_without_cheque(payment)
        if ordinary and (PROTECTED.intersection(vals) or vals.get('state') in ('in_process', 'paid')):
            raise AccessError(self.env._('Payment posting and links must use their own actions.'))
        if ordinary:
            if 'state' in vals:
                for payment in ordinary:
                    if payment.state in ('in_process', 'paid') or (payment.move_id and vals['state'] == 'draft'):
                        control.check_post_right(payment, 'payments')
                        if is_period_locked(payment.date, payment.journal_id, company=payment.company_id):
                            raise PostingRefused(self.env._('The accounting period is locked for %(date)s.', date=payment.date),
                                                 'period_locked', 'date')
            control.guard_edit(ordinary, vals)
            if (PAYMENT_FIELDS | WITHHOLDING_FIELDS).intersection(vals):
                if ordinary.paired_internal_transfer_payment_id:
                    raise PostingRefused(self.env._('A transfer leg cannot be edited: cancel the transfer and create it again.'), 'transfer_leg')
                if ordinary.liwan_intent_ids:
                    raise PostingRefused(self.env._('Cancel the draft and register the payment again.'), 'payment_intent_stale')
            if 'state' in vals and vals['state'] == 'draft' and ordinary.withholding_line_ids:
                # Its withholding was computed for the bills it settled; a revived payment would post it again
                # against nothing. A cancelled withholding payment stays final: register a new one.
                raise PostingRefused(self.env._('Cancel the draft and register the payment again.'), 'payment_intent_stale')
            if 'state' in vals and any(payment.id not in self.env.cr.precommit.data.get(PAIR_UPDATE, ())
                                       for payment in ordinary if payment.paired_internal_transfer_payment_id):
                raise PostingRefused(self.env._('Update both transfer legs together.'), 'transfer_leg')
        result = super().write(vals)
        if cheque_inputs.intersection(vals):
            (ordinary - print_transition)._liwan_validate_cheque(require_current_account=True)
        if 'liwan_cheque_maturity_date' in vals or vals.get('state') == 'draft':
            fence_cheque_settings(changed_cheques.company_id)
        if ordinary and {'partner_id', 'payment_type', 'partner_type', 'amount', 'currency_id'}.intersection(vals):
            check_advance_payment(ordinary.filtered(lambda payment: payment.state == 'draft'))
        return result

    def unlink(self):
        if any(payment.liwan_is_cheque and payment._liwan_cheque_status() != 'draft' for payment in self):
            raise AccessError(self.env._('A cheque with accounting history cannot be deleted.'))
        control.guard_edit(self)
        if self.paired_internal_transfer_payment_id or self.liwan_intent_ids:
            raise AccessError(self.env._('Cancel the payment instead.'))
        return super().unlink()

    def _liwan_records_money_of(self, transaction, customer):
        """Whether this is the recorded payment of all of ``transaction`` on the account of ``customer``, whoever the payer is
        now: a contact that paid and then left stays the payer, its payment stays with the former customer. A payment is booked
        on the company of a contact, so the two are compared by their commercial partner. No record proves nothing."""
        control.lock(self)
        return (
            self.payment_transaction_id == transaction and self.payment_type == 'inbound'
            and self.partner_id.commercial_partner_id == customer.commercial_partner_id
            and self.state in ('in_process', 'paid') and self.currency_id == transaction.currency_id
            and self.currency_id.compare_amounts(self.amount, transaction.amount) == 0
        )

    def _liwan_change_legs(self, method):
        control.lock_documents(self)
        self._liwan_check_pair()
        with self.env.cr.savepoint(), marked(self.env, {PAIR_UPDATE: self.ids}):
            for payment in self:
                getattr(payment, method)()

    def action_cancel(self):
        result = super().action_cancel()
        if self.liwan_intent_ids:
            self.liwan_intent_ids._liwan_release()
        return result

    def _liwan_check_pair(self):
        if not self.paired_internal_transfer_payment_id:
            return
        if (len(self) != 2 or len(self.company_id) != 1 or self[0][PAIR] != self[1] or self[1][PAIR] != self[0]
                or set(self.mapped('payment_type')) != {'inbound', 'outbound'} or len(self.currency_id) != 1
                or self[0].amount != self[1].amount or self[0].date != self[1].date or len(self.destination_account_id) != 1):
            raise PostingRefused(self.env._('Post both matching transfer legs together.'), 'transfer_leg')

    def _liwan_reconcile_transfer(self):
        # A reset keeps the booked account even if the company has changed its transfer account since.
        lines = self.move_id.line_ids.filtered(lambda line: line.account_id == self.destination_account_id)
        if len(lines) != 2 or not self.company_id.currency_id.is_zero(sum(lines.mapped('balance'))):
            raise PostingRefused(self.env._('The transfer items do not balance.'), 'invalid')
        lines.reconcile()
        if not all(lines.mapped('reconciled')):
            raise PostingRefused(self.env._('The transfer items could not be reconciled.'), 'invalid')

    def action_post(self):
        if not self:
            return super().action_post()
        control.lock_documents(self)
        self._liwan_check_pair()
        self._liwan_require_postable()
        settlements = [(payment, *payment.liwan_intent_ids._liwan_recalculate(payment))
                       for payment in self if payment.liwan_intent_ids]
        with self.env.cr.savepoint(), control.posting(self):
            for payment, _wizard, values in settlements:
                payment._generate_journal_entry(**{key: values[key] for key in ENTRY_INPUTS if key in values})
            result = super().action_post()
            # Pre-numbered drafts do not have a posted move when CE first checks uniqueness.
            self.filtered(lambda payment: payment.liwan_is_cheque and payment.check_number and not payment.check_manual_sequencing)._constrains_check_number_unique()
            for payment, wizard, _values in settlements:
                payment.liwan_intent_ids._liwan_settle(payment, wizard)
            if self.paired_internal_transfer_payment_id:
                self._liwan_reconcile_transfer()
            for payment in self:
                if payment == control.canonical(payment) and payment.liwan_approval_request_id and payment.state in ('in_process', 'paid'):
                    control.consume(payment)
        return result
