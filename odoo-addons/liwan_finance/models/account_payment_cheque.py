# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import formatLang

from . import approval_control as control
from .posting_gate import PostingRefused, is_period_locked

CHECK_METHOD = 'check_printing'
CHEQUE_NUMBER = re.compile(r'[0-9]{1,18}')
CHEQUE_STATES = ('draft', 'in_hand', 'deposited', 'issued', 'cleared', 'bounced', 'canceled')
UNSETTLED_CHEQUES = frozenset({'draft', 'in_hand', 'deposited', 'issued'})
# An incoming cheque that settled its invoices but is not in the bank yet: it stays in the customer's credit exposure.
OPEN_INCOMING_CHEQUES = frozenset({'in_hand', 'deposited'})
LIVE_PAYMENT_STATES = ('in_process', 'paid')
CHEQUE_BOUNCE = object()
CHEQUE_PRINT = object()
BOUNCE_FIELDS = frozenset({'liwan_cheque_bounced_move_id', 'liwan_cheque_bounce_date', 'liwan_cheque_bounce_reason'})
CHEQUE_FIELDS = frozenset({'liwan_cheque_number', 'liwan_cheque_bank_name', 'liwan_cheque_maturity_date', 'check_number'})


def require_cheque_right(record, operation):
    if not record.env['liwan.access.service']._liwan_has_capability(
        record.env.user, f'finance.payments.{operation}', company=record.company_id,
    ):
        raise AccessError(record.env._('You do not have permission to perform this cheque operation.'))


def require_open_period(record, day, journal, field):
    if is_period_locked(day, journal, company=record.company_id):
        raise PostingRefused(record.env._('The accounting period is locked for this date.'), 'period_locked', field)


def validate_check_number(env, value, field='cheque_number'):
    if not isinstance(value, str) or not CHEQUE_NUMBER.fullmatch(value):
        raise PostingRefused(env._('A cheque number must contain 1 to 18 ASCII digits.'), 'invalid', field)


def fence_cheque_settings(companies):
    """Publish a change that can open cheques to concurrent settings writers using the existing policy fence."""
    settings = companies.env['liwan.finance.settings']
    for company in companies.sorted('id'):
        settings._liwan_policy_chain(company)[0]._liwan_touch_approval_fence()


def transit_account(method):
    account = method.payment_account_id
    return account if account and account.reconcile and account.active and account != method.journal_id.default_account_id else method.env['account.account']


def cheque_method(journal, direction):
    methods = journal.inbound_payment_method_line_ids if direction == 'inbound' else journal.outbound_payment_method_line_ids
    code = 'manual' if direction == 'inbound' else CHECK_METHOD
    return methods.filtered(lambda line: line.code == code)[:1]


class AccountPaymentCheque(models.Model):
    _inherit = 'account.payment'

    liwan_is_cheque = fields.Boolean(default=False, index=True, copy=False)
    liwan_cheque_number = fields.Char(copy=False, tracking=True, index='btree_not_null')
    liwan_cheque_bank_name = fields.Char(copy=False, tracking=True)
    liwan_cheque_maturity_date = fields.Date(copy=False, tracking=True, index='btree_not_null')
    liwan_cheque_bounced_move_id = fields.Many2one('account.move', readonly=True, copy=False, check_company=True,
                                                ondelete='restrict', index='btree_not_null')
    liwan_cheque_bounce_date = fields.Date(readonly=True, copy=False)
    liwan_cheque_bounce_reason = fields.Char(readonly=True, copy=False)

    def _liwan_require_cheques(self):
        for company in self.company_id:
            self.env['liwan.finance.settings']._liwan_require_module('cheques', company)

    def _liwan_validate_cheque(self, *, require_current_account=False):
        settings = self.env['liwan.finance.settings']
        for payment in self:
            if not payment.liwan_is_cheque:
                if payment.payment_method_code == CHECK_METHOD:
                    payment._liwan_require_cheques()
                    raise PostingRefused(self.env._('Create a cheque to use this payment method.'), 'invalid', 'payment_method_line_id')
                if any(payment[field] for field in CHEQUE_FIELDS):
                    raise PostingRefused(self.env._('Only cheques can carry cheque details.'), 'invalid', 'cheque_number')
                continue
            payment._liwan_require_cheques()
            journal = payment.journal_id
            if (payment.paired_internal_transfer_payment_id or journal.type != 'bank' or journal.company_id != payment.company_id
                    or not journal.active or payment.payment_method_line_id != cheque_method(journal, payment.payment_type)
                    or not payment.payment_method_line_id or (payment.payment_type == 'inbound' and journal.bank_account_id)):
                raise PostingRefused(self.env._('Choose a bank journal configured for this cheque direction.'), 'invalid', 'journal_id')
            if payment.payment_type == 'inbound' and payment.currency_id != (journal.currency_id or payment.company_id.currency_id):
                # A deposit takes cheques in its bank journal's currency only (account_check_deposit._check_deposit).
                raise PostingRefused(self.env._('An incoming cheque must be in the currency of its journal.'), 'journal_currency_mismatch', 'journal_id')
            account = transit_account(payment.payment_method_line_id)
            if require_current_account and (not account or payment.outstanding_account_id != account
                                            or (payment.payment_type == 'inbound' and account.account_type != 'asset_current')):
                raise PostingRefused(self.env._('Configure a reconcilable cheque transit account.'), 'cheque_account_not_reconcilable', 'journal_id')
            if payment.payment_type == 'inbound':
                if payment.check_number or not 1 <= len((payment.liwan_cheque_number or '').strip()) <= 32:
                    raise PostingRefused(self.env._('Enter the incoming cheque number.'), 'invalid', 'cheque_number')
                if not (payment.liwan_cheque_bank_name or '').strip():
                    raise PostingRefused(self.env._('Enter the issuing bank.'), 'invalid', 'cheque_bank_name')
            elif payment.liwan_cheque_number:
                raise PostingRefused(self.env._('Use the outgoing cheque number.'), 'invalid', 'cheque_number')
            elif payment.check_number:
                validate_check_number(self.env, payment.check_number)
            if len(payment.liwan_cheque_bank_name or '') > 120:
                raise PostingRefused(self.env._('The issuing bank name is too long.'), 'invalid', 'cheque_bank_name')
            if payment.liwan_cheque_maturity_date:
                if payment.liwan_cheque_maturity_date <= payment.date:
                    raise PostingRefused(self.env._('Maturity must be after the payment date.'), 'invalid', 'maturity_date')
                if settings._liwan_choice('cheques_postdated', payment.company_id) != 'on':
                    raise PostingRefused(self.env._('Postdated cheques are disabled.'), 'postdated_cheques_disabled', 'maturity_date')

    def _liwan_cheque_number(self):
        self.ensure_one()
        return self.check_number if self.payment_type == 'outbound' else self.liwan_cheque_number

    def _liwan_cheque_bank(self):
        self.ensure_one()
        return self.liwan_cheque_bank_name or (self.journal_id.bank_id.name or self.journal_id.name if self.payment_type == 'outbound' else False)

    def _liwan_net_amount(self):
        """What the bank pays out: the gross ``amount`` less the withholding deducted from it (stock
        ``l10n_account_withholding_tax`` books only this net on the liquidity line). A cheque is written for it."""
        self.ensure_one()
        if not self.should_withhold_tax:
            return self.amount
        return self.currency_id.round(self.amount - sum(self.withholding_line_ids.mapped('amount')))

    @api.depends('should_withhold_tax', 'withholding_line_ids.amount')
    def _compute_check_amount_in_words(self):
        super()._compute_check_amount_in_words()
        for payment in self.filtered(lambda item: item.currency_id and item.should_withhold_tax):
            payment.check_amount_in_words = payment.currency_id.amount_to_text(payment._liwan_net_amount())

    def _check_build_page_info(self, i, p):
        info = super()._check_build_page_info(i, p)
        if i == 0:
            net = self._liwan_net_amount()
            info['amount'] = formatLang(self.env, net, currency_obj=self.currency_id)
            # The stub lists the bills at gross: it also names the tax withheld, so the net matches the cheque.
            withheld = self.currency_id.round(self.amount - net)
            info['withheld'] = False if self.currency_id.is_zero(withheld) else formatLang(self.env, -withheld, currency_obj=self.currency_id)
        return info

    def _liwan_cheque_deposit(self):
        self.ensure_one()
        return self._seek_for_lines()[0].check_deposit_id

    def _liwan_cheque_status(self):
        self.ensure_one()
        if self.liwan_cheque_bounced_move_id:
            return 'bounced'
        if self.state == 'draft':
            return 'draft'
        if self.state in ('canceled', 'rejected'):
            return 'canceled'
        if self.payment_type == 'inbound':
            deposit = self._liwan_cheque_deposit()
            if deposit.state == 'done':
                return 'cleared' if deposit._liwan_cleared() else 'deposited'
            return 'cleared' if self.is_matched else 'in_hand'
        return 'cleared' if self.is_matched else 'issued'

    @api.model
    def _liwan_open_cheque_domain(self, partner, company):
        """Posted incoming cheques of ``partner`` in the root company and its branches that the bank may not hold yet.

        The search is narrowed to cheques whose transit line is still open (not matched) or whose deposit still has an
        open reconcilable line, so cleared history is never loaded; ``_liwan_cheque_status`` decides the rest.
        """
        open_deposit = [('check_deposit_id.move_id.line_ids', 'any', [('reconciled', '=', False), ('account_id.reconcile', '=', True)])]
        return [
            ('company_id', 'child_of', company.root_id.id), ('liwan_is_cheque', '=', True), ('payment_type', '=', 'inbound'),
            ('partner_type', '=', 'customer'), ('partner_id.commercial_partner_id', '=', partner.id),
            ('destination_account_id.account_type', '=', 'asset_receivable'),
            ('state', 'in', LIVE_PAYMENT_STATES), ('liwan_cheque_bounced_move_id', '=', False),
            '|', ('is_matched', '=', False), ('move_id.line_ids', 'any', open_deposit),
        ]

    @api.model
    def _liwan_open_cheque_amount(self, partner, company):
        """Company-currency amount that ``partner``'s uncollected incoming cheques took out of its receivable (``credit``).

        A posted cheque is in hand, or in a deposit that is not matched at the bank, until it clears. Stock
        ``res.partner.credit`` sums the open residual of the receivable lines whose partner is the customer itself, so
        a cheque lowered it by exactly two things, and that amount is added back so exposure is what it was before:

        * what it reconciled against the customer's own lines, as the partial reconciliations' company amounts. A line
          of another partner (a contact's invoice) and an exchange-difference entry never lowered it and are skipped.
          When a lower cheque rate makes stock put the difference entry on the invoice side, that entry closed a
          further part of the invoice, so its partials with the invoice lines are added; a higher rate puts it on the
          cheque line, which is the part skipped above. Discounts and write-offs count as the invoices were closed by them;
        * its own open residual (an unallocated credit), only when its line belongs to the customer and not to a contact.

        The sum is what a bounce reopens. The scope is that of ``credit``: the commercial party's receivable across the
        root company and its branches, at the booked company amounts. A draft cheque settles nothing; a cleared one is
        collected; a bounced or cancelled one reopened its invoices already. A cheque counts only while the cheques
        section of its own company is on.
        """
        partner.ensure_one()
        settings = self.env['liwan.finance.settings']
        cheques = self.with_context(active_test=False).search(self._liwan_open_cheque_domain(partner, company))
        sections = {company.id: settings._liwan_module_enabled('cheques', company) for company in cheques.company_id}
        counted = cheques.filtered(
            lambda row: sections[row.company_id.id] and row._liwan_cheque_status() in OPEN_INCOMING_CHEQUES,
        )
        # One read of the cheques' receivable lines and their partials: the number of queries does not grow with the cheques.
        lines = self.env['account.move.line'].search([
            ('payment_id', 'in', counted.ids), ('account_id.account_type', '=', 'asset_receivable'),
        ])
        partials = lines.matched_debit_ids | lines.matched_credit_ids
        exchange_moves = partials.exchange_move_id
        # A cheque line is a credit: the other end of each of its partials is the line it settled.
        settled = {partial: partial.debit_move_id for partial in partials if partial.credit_move_id in lines}
        own = {
            partial: line for partial, line in settled.items()
            if line.partner_id == partner and line.move_id not in exchange_moves
        }
        reconciled = sum(partial.amount for partial in own)
        own_lines = self.env['account.move.line'].union(*own.values())
        exchange_lines = exchange_moves.line_ids
        exchange_partials = (own_lines.matched_debit_ids | own_lines.matched_credit_ids).filtered(
            lambda partial: partial.credit_move_id in exchange_lines and partial.debit_move_id in own_lines,
        )
        reconciled += sum(partial.amount for partial in exchange_partials)
        open_residual = sum(line.amount_residual for line in lines if line.partner_id == partner)
        return company.currency_id.round(reconciled - open_residual) + 0.0

    def _liwan_has_open_cheques(self, company, *, postdated=False, journals=None, direction=None):
        domain = [('company_id', '=', company.id), ('liwan_is_cheque', '=', True), ('state', 'not in', ('canceled', 'rejected')),
                  ('liwan_cheque_bounced_move_id', '=', False)]
        if journals is not None:
            domain.append(('journal_id', 'in', journals.ids))
        if direction:
            domain.append(('payment_type', '=', direction))
        if postdated:
            domain.append(('liwan_cheque_maturity_date', '!=', False))
        return any(cheque._liwan_cheque_status() in UNSETTLED_CHEQUES for cheque in self.search(domain))

    def _liwan_cheque_action_block(self, action):
        self.ensure_one()
        if not self.liwan_is_cheque:
            return None
        status = self._liwan_cheque_status()
        if status == 'bounced' and action in ('cancel', 'reset_to_draft', 'allocate', 'unallocate', 'bounce', 'mark_printed', 'pdf'):
            return 'cheque_bounced'
        if status == 'deposited' and action in ('cancel', 'reset_to_draft'):
            return 'cheque_in_deposit'
        if status == 'cleared' and action in ('cancel', 'reset_to_draft', 'bounce'):
            return 'cheque_already_cleared'
        return None

    def _liwan_guard_cheque_action(self, action):
        for payment in self.filtered('liwan_is_cheque'):
            payment._liwan_require_cheques()
            reason = payment._liwan_cheque_action_block(action)
            if reason == 'cheque_bounced':
                raise PostingRefused(self.env._('This cheque has already bounced.'), reason)
            if reason == 'cheque_in_deposit':
                raise PostingRefused(self.env._('This cheque is in a validated deposit.'), reason)
            if reason == 'cheque_already_cleared':
                raise PostingRefused(self.env._('This cheque has already cleared.'), reason)

    def _liwan_check_printable(self, action):
        self.ensure_one()
        self._liwan_guard_cheque_action(action)
        if not self.liwan_is_cheque or self.payment_type != 'outbound' or self.state not in LIVE_PAYMENT_STATES:
            raise PostingRefused(self.env._('Only a posted outgoing cheque can be printed.'), 'invalid_state')

    def _liwan_mark_cheque_printed(self, number=None):
        self.ensure_one()
        require_cheque_right(self, 'manage')
        control.lock_policies(self.company_id)
        control.lock(self)
        # Serialize a journal's pre-numbered cheques as well as repeat calls on the same payment.
        control.lock(self.journal_id)
        self._liwan_check_printable('mark_printed')
        if number is not None:
            validate_check_number(self.env, number, 'check_number')
            if self.check_number and number != self.check_number:
                raise PostingRefused(self.env._('A cheque number cannot be changed once issued.'), 'invalid', 'check_number')
        if not self.check_number and not number:
            raise PostingRefused(self.env._('Enter the pre-printed cheque number.'), 'cheque_number_missing', 'check_number')
        if not self.is_sent or not self.check_number:
            values = {'is_sent': True}
            if not self.check_number:
                values['check_number'] = number
            self.with_context(liwan_cheque_origin=(CHEQUE_PRINT, self.id)).write(values)
            self.env['liwan.finance.audit.event']._liwan_log('cheque_printed', self, fields_written=values)

    def _liwan_bounce_cheque(self, bounce_date, reason):
        self.ensure_one()
        control.check_post_right(self, 'payments')
        control.lock_policies(self.company_id)
        control.lock(self)
        if self.move_id:
            self.move_id.invalidate_recordset()
            self.move_id.line_ids.invalidate_recordset()
        deposit = self._liwan_cheque_deposit()
        control.lock(deposit)
        liquidity, partner, _writeoffs = self._seek_for_lines()
        partials = partner.matched_debit_ids | partner.matched_credit_ids
        moves = self.move_id | deposit.move_id | (partials.debit_move_id | partials.credit_move_id).move_id
        control.lock(moves)
        control.lock(moves.line_ids)
        # Re-read partials and status after locking moves/lines in case bank or invoice reconciliation committed first.
        new_partials = partner.matched_debit_ids | partner.matched_credit_ids
        extra_moves = (new_partials.debit_move_id | new_partials.credit_move_id).move_id - moves
        if extra_moves:
            control.lock(extra_moves)
            control.lock(extra_moves.line_ids)
        self.invalidate_recordset()
        if deposit:
            deposit.invalidate_recordset()
        self._liwan_guard_cheque_action('bounce')
        status = self._liwan_cheque_status()
        if not self.liwan_is_cheque or self.liwan_cheque_bounced_move_id or status not in ('in_hand', 'deposited', 'issued'):
            raise PostingRefused(self.env._('Only an unsettled posted cheque can bounce.'), 'invalid_state')
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 255:
            raise PostingRefused(self.env._('Enter a reason for the return.'), 'invalid', 'reason')
        liquidity, partner, _writeoffs = self._seek_for_lines()
        if len(liquidity) != 1 or len(partner) != 1:
            raise PostingRefused(self.env._('The cheque journal entry has unexpected accounts.'), 'invalid_state')
        journal = deposit.bank_journal_id if status == 'deposited' else self.journal_id
        earliest = max(self.date, deposit.deposit_date) if status == 'deposited' else self.date
        if not bounce_date or bounce_date < earliest:
            raise PostingRefused(self.env._('The return date cannot precede the cheque or deposit date.'), 'invalid', 'bounce_date')
        require_open_period(self, bounce_date, journal, 'bounce_date')
        with self.env.cr.savepoint():
            if deposit.state == 'draft':
                deposit._liwan_without_cheque(self)
            partner.remove_move_reconcile()
            # Reverse booked amounts, currencies and any real payment discount/write-off instead of using today's rate.
            # Like a stock cancelling reversal, the copy is not re-synchronised: the tax sync would recompute a deducted
            # withholding tax line from its base (stock leaves it out of tax totals) and strip its tax and tags, so the
            # withholding would stay in the Withholding Return.
            move = self.move_id.with_context(liwan_cheque_origin=(CHEQUE_BOUNCE, self.id))
            with move._disable_recursion({'records': move}, 'skip_invoice_sync'):
                reverse = move._reverse_moves([{
                    'date': bounce_date, 'journal_id': journal.id, 'liwan_bounced_payment_id': self.id,
                    'ref': self.env._('Bounced cheque %(number)s: %(reason)s', number=self._liwan_cheque_number() or self.name, reason=reason.strip()),
                }])
            if status == 'deposited':
                deposit_account = deposit._liwan_deposit_counterpart().account_id
                if len(deposit_account) != 1:
                    raise PostingRefused(self.env._('The deposit has no unique bank transit account.'), 'invalid_deposit_accounts')
                reverse.line_ids.filtered(lambda line: line.account_id == liquidity.account_id).account_id = deposit_account
            reverse.action_post()
            # CE posting reconciles a reversal with its original open lines by account/currency.
            # The deposited liquidity sits on a different account, so it never touches the original batch match.
            if not partner.reconciled or (status != 'deposited' and not liquidity.reconciled):
                raise PostingRefused(self.env._('The cheque reversal did not close its original journal items.'), 'invalid_state')
            values = {'liwan_cheque_bounced_move_id': reverse.id, 'liwan_cheque_bounce_date': bounce_date,
                      'liwan_cheque_bounce_reason': reason.strip()}
            self.with_context(liwan_cheque_origin=(CHEQUE_BOUNCE, self.id)).write(values)
            self.env['liwan.finance.audit.event']._liwan_log('cheque_bounced', self, fields_written=values)

    def _liwan_cheque_eligibility(self, journal, deposit_date, batch=None):
        self.ensure_one()
        liquidity = self._seek_for_lines()[0]
        return (self.liwan_is_cheque and self.payment_type == 'inbound' and self.company_id == journal.company_id
                and self.journal_id == journal and self._liwan_cheque_status() == 'in_hand' and self.date <= deposit_date
                and (not self.liwan_cheque_maturity_date or self.liwan_cheque_maturity_date <= deposit_date) and len(liquidity) == 1
                and liquidity.account_id == transit_account(cheque_method(journal, 'inbound')) and not liquidity.reconciled
                and liquidity.currency_id == (journal.currency_id or journal.company_id.currency_id)
                and (not liquidity.check_deposit_id or liquidity.check_deposit_id == batch))
