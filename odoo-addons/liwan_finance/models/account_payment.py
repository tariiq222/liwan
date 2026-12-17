# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError

from . import approval_control as control
from .payment_intent import PAYMENT_FIELDS, REGISTER, WITHHOLDING_FIELDS
from .payment_transaction import gateway_ids
from .posting_gate import PostingRefused, is_period_locked
from .posting_source import source_kind
from .vendor_withholding import REGISTERED, check_advance_payment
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

    def _liwan_pair(self, inbound):
        self.ensure_one()
        inbound.ensure_one()
        if ((self.payment_type, inbound.payment_type) != ('outbound', 'inbound') or self.company_id != inbound.company_id
                or any(p.state != 'draft' or p[PAIR] or p.liwan_approval_request_id or p.liwan_intent_ids for p in self | inbound)):
            raise AccessError(self.env._('The transfer legs are incompatible.'))
        super().write({PAIR: inbound.id})
        super(AccountPayment, inbound).write({PAIR: self.id})

    def _liwan_require_postable(self):
        for payment in self:
            if payment._liwan_posting_kind().system:
                continue
            if is_period_locked(payment.date, payment.journal_id, company=payment.company_id):
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=payment.date), 'period_locked', 'date',
                )
            if payment.state != 'draft':
                raise PostingRefused(self.env._('Only draft payments can be posted.'), 'not_draft')
            # A draft made before enforce or before its party was flagged is checked again when it posts.
            check_advance_payment(payment)
            control.check_post(payment)

    @api.model_create_multi
    def create(self, vals_list):
        control.guard_create(self, vals_list)
        clean, extras = [], []
        for values in vals_list:
            values = dict(values)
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
        ordinary = self.filtered(lambda payment: not control.is_posting(payment))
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
        if ordinary and {'partner_id', 'payment_type', 'partner_type', 'amount', 'currency_id'}.intersection(vals):
            check_advance_payment(ordinary.filtered(lambda payment: payment.state == 'draft'))
        return result

    def unlink(self):
        control.guard_edit(self)
        if self.paired_internal_transfer_payment_id or self.liwan_intent_ids:
            raise AccessError(self.env._('Cancel the payment instead.'))
        return super().unlink()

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
            for payment, wizard, _values in settlements:
                payment.liwan_intent_ids._liwan_settle(payment, wizard)
            if self.paired_internal_transfer_payment_id:
                self._liwan_reconcile_transfer()
            for payment in self:
                if payment == control.canonical(payment) and payment.liwan_approval_request_id and payment.state in ('in_process', 'paid'):
                    control.consume(payment)
        return result
