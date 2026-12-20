# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, models
from odoo.exceptions import AccessError

from . import approval_control as control
from .account_move import CHEQUE_DEPOSIT
from .account_payment_cheque import (
    LIVE_PAYMENT_STATES,
    cheque_method,
    fence_cheque_settings,
    require_cheque_right,
    require_open_period,
    transit_account,
)
from .posting_gate import PostingRefused
from odoo.addons.liwan_core.models.protected_write import marked

DEPOSIT_EDIT = 'liwan.finance.cheque_deposit_edit'


class AccountCheckDeposit(models.Model):
    _inherit = 'account.check.deposit'

    @api.depends('journal_id.inbound_payment_method_line_ids.payment_account_id')
    def _compute_in_hand_check_account_id(self):
        # A draft follows the journal's live configuration. A posted batch reads
        # its counterpart from the booked move, not from the latest journal setup.
        super()._compute_in_hand_check_account_id()

    def _liwan_require_module(self):
        for company in self.company_id:
            self.env['liwan.finance.settings']._liwan_require_module('cheques', company)

    def _liwan_check_journals(self):
        for batch in self:
            source, bank = batch.journal_id, batch.bank_journal_id
            if (source.company_id != batch.company_id or bank.company_id != batch.company_id or source.type != 'bank'
                    or bank.type != 'bank' or source.bank_account_id or not bank.bank_account_id or not source.active or not bank.active):
                raise PostingRefused(self.env._('Choose a check journal and a deposit bank in the same company.'), 'invalid_deposit_accounts')
            if bank.currency_id and bank.currency_id != batch.currency_id:
                raise PostingRefused(self.env._('The bank journal uses a different currency.'), 'invalid_deposit_accounts', 'bank_journal_id')

    def _liwan_deposit_counterpart(self):
        self.ensure_one()
        # The original checks retain the actual booked account if the journal's configuration changes.
        return self.move_id.line_ids.filtered(lambda line: line.account_id not in self.check_payment_ids.account_id)

    def _liwan_cleared(self):
        self.ensure_one()
        counterpart = self._liwan_deposit_counterpart()
        return bool(self.state == 'done' and counterpart and all(counterpart.mapped('reconciled')))

    def _liwan_lock_batch(self, extra=None):
        self.ensure_one()
        control.lock_policies(self.company_id)
        payments = self.check_payment_ids.move_id.origin_payment_id
        locked_payments = payments | extra if extra is not None else payments
        control.lock(locked_payments)
        control.lock(self)
        # Re-read batch cheques after locking/invalidating self in case a concurrent edit changed membership.
        fresh_payments = self.check_payment_ids.move_id.origin_payment_id
        if extra_payments := fresh_payments - locked_payments:
            control.lock(extra_payments)
            locked_payments |= extra_payments
        moves = self.move_id | self.check_payment_ids.move_id | locked_payments.move_id
        control.lock(moves)
        control.lock(moves.line_ids)
        if locked_payments:
            locked_payments.invalidate_recordset()
        self.invalidate_recordset()

    @api.model_create_multi
    def create(self, vals_list):
        protected = {'state', 'move_id', 'check_payment_ids', 'line_ids', 'currency_id'}
        if any(protected.intersection(values) for values in vals_list) or any(self.env.context.get('default_' + field) for field in protected):
            raise AccessError(self.env._('Create the draft deposit before adding its cheques.'))
        for values in vals_list:
            company = self.env['res.company'].browse(values.get('company_id', self.env.context.get('default_company_id'))) or self.env.company
            control.lock_policies(company)
            self.env['liwan.finance.settings']._liwan_require_module('cheques', company)
        deposits = super().create(vals_list)
        for deposit in deposits:
            require_cheque_right(deposit, 'manage')
        deposits._liwan_check_journals()
        fence_cheque_settings(deposits.company_id)
        return deposits

    def write(self, vals):
        origins = self.env.cr.precommit.data
        if {'state', 'move_id'}.intersection(vals) and any(
            self.env.context.get('liwan_cheque_origin') != (CHEQUE_DEPOSIT, deposit.id) for deposit in self
        ):
            raise AccessError(self.env._('Change the deposit state through its own actions.'))
        if {'company_id', 'journal_id', 'currency_id', 'line_ids'}.intersection(vals):
            raise AccessError(self.env._('A deposit keeps its company, check journal and currency.'))
        if {'deposit_date', 'bank_journal_id', 'check_payment_ids'}.intersection(vals):
            if not set(self.ids) <= set(origins.get(DEPOSIT_EDIT, ())):
                raise AccessError(self.env._('Use the deposit editor to select its cheques.'))
            if any(deposit.state != 'draft' for deposit in self):
                raise PostingRefused(self.env._('Only a draft deposit can be edited.'), 'invalid_state')
        return super().write(vals)

    def unlink(self):
        for deposit in self:
            deposit._liwan_lock_batch()
            deposit._liwan_require_module()
            require_cheque_right(deposit, 'manage')
            if deposit.state != 'draft':
                raise PostingRefused(self.env._('Only a draft deposit can be deleted.'), 'invalid_state')
            with marked(self.env, {DEPOSIT_EDIT: deposit.ids}):
                deposit.check_payment_ids.write({'check_deposit_id': False})
        return super().unlink()

    @api.model
    def _liwan_eligible_cheque_domain(self, journal, day):
        return [
            ('company_id', '=', journal.company_id.id), ('journal_id', '=', journal.id), ('liwan_is_cheque', '=', True),
            ('payment_type', '=', 'inbound'), ('state', 'in', LIVE_PAYMENT_STATES), ('liwan_cheque_bounced_move_id', '=', False),
            '|', ('liwan_cheque_maturity_date', '=', False), ('liwan_cheque_maturity_date', '<=', day),
        ]

    @api.model
    def _liwan_eligible_cheques(self, journal, day, batch=None):
        return self.env['account.payment'].search(self._liwan_eligible_cheque_domain(journal, day)).filtered(
            lambda cheque: cheque._liwan_cheque_eligibility(journal, day, batch),
        )

    def get_all_checks(self):
        self.ensure_one()
        self._liwan_require_module()
        # OCA account_check_deposit.py:310-344 searches and writes in one operation.
        # Calling super first would attach non-cheques and immature cheques before validation.
        eligible = self._liwan_eligible_cheques(self.journal_id, self.deposit_date, self)
        self._liwan_edit_batch({}, eligible)

    def _liwan_check_candidate(self, payment):
        if payment.liwan_cheque_maturity_date and payment.liwan_cheque_maturity_date > self.deposit_date:
            raise PostingRefused(self.env._('This cheque has not matured on the deposit date.'), 'cheque_not_mature', 'cheque_ids')
        liquidity = payment._seek_for_lines()[0]
        if not payment._liwan_cheque_eligibility(self.journal_id, self.deposit_date, self):
            raise PostingRefused(self.env._('This cheque is not eligible for the selected deposit.'), 'invalid_state', 'cheque_ids')
        return liquidity

    def _liwan_edit_batch(self, values, payments=None):
        self.ensure_one()
        require_cheque_right(self, 'manage')
        self._liwan_lock_batch(payments)
        self._liwan_require_module()
        with marked(self.env, {DEPOSIT_EDIT: self.ids}):
            if self.state != 'draft':
                raise PostingRefused(self.env._('Only a draft deposit can be edited.'), 'invalid_state')
            if values:
                self.write(values)
            self._liwan_check_journals()
            selected = self.check_payment_ids.move_id.origin_payment_id if payments is None else payments
            lines = self.env['account.move.line']
            for payment in selected:
                lines |= self._liwan_check_candidate(payment)
            if payments is not None:
                self.write({'check_payment_ids': [Command.set(lines.ids)]})

    def _liwan_without_cheque(self, payment):
        self.ensure_one()
        control.lock(self)
        if self.state != 'draft':
            raise PostingRefused(self.env._('This cheque is in a validated deposit.'), 'cheque_in_deposit')
        with marked(self.env, {DEPOSIT_EDIT: self.ids}):
            payment._seek_for_lines()[0].write({'check_deposit_id': False})

    def _prepare_move_vals(self):
        self.ensure_one()
        if not self.check_payment_ids:
            raise PostingRefused(self.env._('Select at least one cheque.'), 'empty_deposit', 'cheque_ids')
        account = transit_account(cheque_method(self.journal_id, 'inbound'))
        bank_account = transit_account(cheque_method(self.bank_journal_id, 'inbound'))
        if not account or not bank_account or account != self.in_hand_check_account_id or account == bank_account:
            raise PostingRefused(self.env._('Configure separate reconcilable transit accounts for cheques and bank deposits.'), 'invalid_deposit_accounts')
        values = super()._prepare_move_vals()
        values['liwan_check_deposit_id'] = self.id
        return values

    def validate_deposit(self):
        for deposit in self:
            require_cheque_right(deposit, 'post')
            deposit._liwan_lock_batch()
            deposit._liwan_require_module()
            if deposit.state != 'draft':
                raise PostingRefused(self.env._('Only a draft deposit can be validated.'), 'invalid_state')
            deposit._liwan_check_journals()
            require_open_period(deposit, deposit.deposit_date, deposit.journal_id, 'deposit_date')
            for line in deposit.check_payment_ids:
                payment = line.move_id.origin_payment_id
                if not payment or deposit._liwan_check_candidate(payment) != line:
                    raise PostingRefused(self.env._('A deposit may contain only eligible cheques.'), 'invalid_state', 'cheque_ids')
            with self.env.cr.savepoint():
                # CE posts/reconciles inside savepoints that flush cursor precommit data.
                # A Python-only context token retains the checked origin through those steps.
                active = deposit.with_context(liwan_cheque_origin=(CHEQUE_DEPOSIT, deposit.id))
                super(AccountCheckDeposit, active).validate_deposit()
                self.env['liwan.finance.audit.event']._liwan_log('cheque_deposit_validated', deposit)

    def _liwan_reset_block(self):
        self.ensure_one()
        if self.check_payment_ids.move_id.origin_payment_id.liwan_cheque_bounced_move_id:
            return 'deposit_has_bounced_cheques'
        # A partially bank-matched deposit cannot be destroyed either.
        if any(line.matched_debit_ids or line.matched_credit_ids for line in self._liwan_deposit_counterpart()):
            return 'deposit_already_cleared'
        return None

    def backtodraft(self):
        for deposit in self:
            require_cheque_right(deposit, 'post')
            deposit._liwan_lock_batch()
            deposit._liwan_require_module()
            if deposit.state != 'done':
                raise PostingRefused(self.env._('Only a validated deposit can be reset.'), 'invalid_state')
            reason = deposit._liwan_reset_block()
            if reason == 'deposit_has_bounced_cheques':
                raise PostingRefused(self.env._('The deposit contains a returned cheque.'), reason)
            if reason:
                raise PostingRefused(self.env._('The deposit has already been matched at the bank.'), reason)
            require_open_period(deposit, deposit.move_id.date, deposit.move_id.journal_id, 'deposit_date')
            if deposit.in_hand_check_account_id != deposit.check_payment_ids.account_id:
                raise PostingRefused(self.env._('Restore the transit account used to book the deposit before resetting it.'), 'invalid_deposit_accounts')
            with self.env.cr.savepoint():
                active = deposit.with_context(liwan_cheque_origin=(CHEQUE_DEPOSIT, deposit.id))
                super(AccountCheckDeposit, active).backtodraft()
                self.env['liwan.finance.audit.event']._liwan_log('cheque_deposit_reset', deposit)


class AccountMoveLineChequeDeposit(models.Model):
    _inherit = 'account.move.line'

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('default_check_deposit_id') or any(vals.get('check_deposit_id') for vals in vals_list):
            raise AccessError(self.env._('Attach the booked cheque through its deposit.'))
        return super().create(vals_list)

    def write(self, vals):
        if 'check_deposit_id' in vals:
            deposits = set(self.check_deposit_id.ids)
            if vals['check_deposit_id']:
                deposits.add(vals['check_deposit_id'])
            if not deposits <= set(self.env.cr.precommit.data.get(DEPOSIT_EDIT, ())):
                raise AccessError(self.env._('Attach the booked cheque through its deposit.'))
        return super().write(vals)
