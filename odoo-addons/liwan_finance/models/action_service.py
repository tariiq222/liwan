# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The actions a finance record offers the caller right now: the one place that decides it.

The record page asks nothing else. An action is **allowed** when the record's state offers it, the caller holds its
capability and nothing refuses it now; it is **blocked** (offered, with the reason a button explains) when the state
and capability offer it but a fact refuses it: the tenant cannot write, the document lies in a closed period, it has
payments or reconciliations, or the ZATCA setup is incomplete. A reason is the code of the 422 or 403 the matching
route answers, so the page's explanation and the route's refusal never disagree. An action neither state nor
capability offers is in neither list.
"""
from odoo import api, models

from .approval_control import canonical, post_block
from .posting_source import source_managed
from .purchase_tax import invoice_tax_post_block
from .vendor_withholding import (
    BILL_FIRST,
    REALLOCATION,
    REQUIRED,
    advance_blocked,
    missing_coverage,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.posting_gate import (
    PARENT_JOURNAL,
    accounting_date,
    is_period_locked,
    zatca_blocks_posting,
)
from odoo.addons.liwan_finance.serializers.common import UNSET
from odoo.addons.liwan_finance.serializers.invoice import WRITABLE_MOVE_TYPES
from odoo.addons.liwan_finance.serializers.zatca import (
    dump_zatca_submission,
    is_other_environment_invoice,
    waits_in_test_environment,
    zatca_content_final,
    zatca_document,
)
from odoo.addons.liwan_notify.models.mail_send import document_mail_address

DEBITABLE_MOVE_TYPES = ('out_invoice', 'in_invoice')
CREDITABLE_MOVE_TYPES = ('out_invoice', 'in_invoice')
# The documents mailed to their customer; a debit note is an ``out_invoice``.
CUSTOMER_MOVE_TYPES = ('out_invoice', 'out_refund')
LIVE_PAYMENT_EXCLUDED = ('canceled', 'rejected')
FIRST_SEND_STATES = ('pending',)
RESEND_STATES = ('retry', 'rejected', 'blocked', 'unauthorized')


class LiwanFinanceActions(models.AbstractModel):
    _name = 'liwan.finance.actions'
    _description = 'LiwanOS finance record actions'

    @api.model
    def _liwan_write_block(self):
        """The code every write route refuses with while the tenant cannot write finance data, else ``None``."""
        try:
            self.env['liwan.entitlement.service'].require('finance.enabled')
        except LiwanAccessRule as error:
            return error.code
        return None

    @api.model
    def _liwan_resolve(self, company, offers, write_block):
        """Splits ``offers`` ``(action, capability, reason)`` into the allowed and the blocked actions.

        A write is blocked by the tenant first, then by its own ``reason``; a read (``*.read``) only by its own.
        """
        access = self.env['liwan.access.service']
        allowed, blocked = [], []
        for action, capability, reason in offers:
            if not access._liwan_has_capability(self.env.user, capability, company=company):
                continue
            reason = reason if capability.endswith('.read') else (write_block or reason)
            if reason:
                blocked.append({'action': action, 'reason': reason})
            else:
                allowed.append(action)
        return {'allowed_actions': allowed, 'blocked_actions': blocked}

    @api.model
    def _liwan_schedule_offers(self, move, family, frozen):
        offers = []
        if move.auto_post != 'no':
            offers.append(('unschedule', f'finance.{family}.manage', None))
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, f'finance.{family}.post', company=move.company_id):
            return offers
        if move._liwan_schedulable():
            enabled = self.env['liwan.finance.settings']._liwan_module_enabled('recurring', move.company_id)
            offers.append(('schedule', f'finance.{family}.post', frozen if enabled else 'module_disabled'))
        return offers

    @api.model
    def _liwan_invoice_actions(self, invoice, write_block=UNSET):
        write_block = self._liwan_write_block() if write_block is UNSET else write_block
        if invoice.move_type not in WRITABLE_MOVE_TYPES:  # a receipt: it can be printed, nothing else
            receipt = [('pdf', 'finance.invoices.read', None)] if invoice.state == 'posted' else []
            return self._liwan_resolve(invoice.company_id, receipt, write_block)
        draft, posted = invoice.state == 'draft', invoice.state == 'posted'
        closed = bool(invoice._liwan_closed_documents())  # nothing below may read the journal then
        locked = 'period_locked' if not closed and is_period_locked(
            accounting_date(invoice), invoice.journal_id, bool(invoice.invoice_line_ids.tax_ids), company=invoice.company_id,
        ) else None
        payments = posted and bool(invoice.reconciled_payment_ids.filtered(lambda payment: payment.state not in LIVE_PAYMENT_EXCLUDED))
        transition = 'has_payments' if payments else locked if posted else None
        # A document that carries a ZATCA chain index cannot change content (accepted, or waiting after a timeout):
        # the index travels with it, so neither action is offered (the routes refuse them with 422 invalid).
        # Of a closed document only one that waits in a test environment cannot be judged: that asks for the link of the journal.
        final = posted and not (closed and waits_in_test_environment(invoice)) and zatca_content_final(invoice)
        offers = []
        if draft:
            transition = 'approval_frozen' if invoice.liwan_approval_request_id else None
            capitalised = invoice.invoice_line_ids.filtered('asset_profile_id')
            can_manage_assets = not capitalised or self.env['liwan.access.service']._liwan_has_capability(
                self.env.user, 'finance.assets.manage', company=invoice.company_id,
            )
            # Posting a profiled line without an asset creates it: the post and schedule routes ask for that capability too.
            can_book = can_manage_assets or not capitalised.filtered(lambda line: not line.asset_id)
            offers += [offer for offer in self._liwan_schedule_offers(invoice, 'invoices', transition) if can_book or offer[0] != 'schedule']
            # The full editor replaces the lines; the PATCH route requires assets.manage to retain their profiles.
            if can_manage_assets:
                offers.append(('edit', 'finance.invoices.manage', transition))
            if not invoice._liwan_has_recurring_copies():
                offers.append(('delete', 'finance.invoices.manage', transition))
            if can_book:
                offers.append(('post', 'finance.invoices.post', PARENT_JOURNAL if closed else (
                    locked or invoice_tax_post_block(invoice) or post_block(invoice) or self._liwan_zatca_posting_block(invoice)
                )))
        elif not final:
            offers.append(('reset_to_draft', 'finance.invoices.post', transition))
        if invoice.state != 'cancel' and not final:
            offers.append(('cancel', 'finance.invoices.post', transition))
        if posted:
            offers += self._liwan_posted_invoice_offers(invoice, closed)
        if closed:
            offers = [(action, capability, None if capability.endswith('.read') else PARENT_JOURNAL) for action, capability, _reason in offers]
        return self._liwan_resolve(invoice.company_id, offers, write_block)

    @api.model
    def _liwan_zatca_posting_block(self, invoice):
        """``zatca_not_onboarded`` when Odoo will refuse to post: the journal sends ZATCA e-invoices and is not linked."""
        return 'zatca_not_onboarded' if zatca_blocks_posting(invoice) else None

    @api.model
    def _liwan_send_block(self, invoice):
        """Why a posted customer document cannot be mailed to its customer now, else ``None``; its route refuses with the same code."""
        if not invoice._is_ready_to_be_sent():
            return 'zatca_pending'
        if not document_mail_address(invoice.partner_id, invoice.commercial_partner_id):
            return 'customer_email_missing'
        if invoice._liwan_mail_delivery()[invoice.id]['status'] == 'waiting':
            return 'mail_waiting'
        return None

    @api.model
    def _liwan_posted_invoice_offers(self, invoice, closed):
        offers = [('pdf', 'finance.invoices.read', None)]
        # An invoice of another ZATCA environment has no note and is not mailed: the routes refuse it with 422
        # ``zatca_test_document``. Every write on a ``closed`` one is refused first (422 ``parent_journal``), the mail too.
        genuine = not is_other_environment_invoice(invoice)
        if genuine and invoice.move_type in CUSTOMER_MOVE_TYPES:
            offers.append(('send', 'finance.invoices.post', self._liwan_send_block(invoice)))
        if genuine and invoice.move_type in DEBITABLE_MOVE_TYPES and not invoice.debit_origin_id:
            offers.append(('debit_note', 'finance.invoices.manage', None))
        if genuine and invoice.move_type in CREDITABLE_MOVE_TYPES:
            offers.append(('credit_note', 'finance.invoices.manage', None))
        if invoice.amount_residual > 0 and invoice.payment_state != 'paid':
            mode = self.env['liwan.finance.settings']._liwan_choice('payment_posting_mode', invoice.company_id)
            offers.append(('register_payment', 'finance.payments.post' if mode == 'immediate' else 'finance.payments.manage', None))
        if invoice.country_code == 'SA' and invoice.is_sale_document():
            state = dump_zatca_submission(invoice)['state']
            action = 'zatca_submit' if state in FIRST_SEND_STATES else 'zatca_retry' if state in RESEND_STATES else None
            if action and zatca_document(invoice):
                onboarding = 'zatca_not_onboarded' if not closed and not invoice.journal_id._liwan_zatca_linked() else None
                offers.append((action, 'finance.zatca.submit', onboarding))
        return offers

    @api.model
    def _liwan_entry_actions(self, entry, write_block=UNSET):
        write_block = self._liwan_write_block() if write_block is UNSET else write_block
        locked = 'period_locked' if is_period_locked(entry.date, entry.journal_id, company=entry.company_id) else None
        offers = []
        # Generated FX entries are read-only evidence: their routes refuse every manual action.
        if entry.liwan_check_deposit_id or entry.liwan_bounced_payment_id or source_managed(entry) or entry.liwan_fx_role:
            return self._liwan_resolve(entry.company_id, [], write_block)
        if entry.state == 'draft':
            frozen = 'approval_frozen' if entry.liwan_approval_request_id else None
            offers += self._liwan_schedule_offers(entry, 'entries', frozen)
            offers.append(('edit', 'finance.entries.manage', frozen))
            if not entry._liwan_has_recurring_copies():
                offers.append(('delete', 'finance.entries.manage', frozen))
            offers.append(('post', 'finance.entries.post', locked or post_block(entry)))
        elif entry.state == 'posted':
            reconciled = entry.line_ids.filtered(lambda line: line.matched_debit_ids or line.matched_credit_ids)
            can_post = self.env['liwan.access.service']._liwan_has_capability(
                self.env.user, 'finance.entries.post', company=entry.company_id,
            )
            asset_linked = can_post and entry._liwan_is_asset_linked_entry()
            if not asset_linked:
                offers.append(('reset_to_draft', 'finance.entries.post', 'has_reconciliations' if reconciled else locked))
            if reconciled:
                counterparts = (reconciled.matched_debit_ids.debit_move_id | reconciled.matched_credit_ids.credit_move_id).move_id
                if (entry | counterparts)._liwan_closed_documents():
                    reason = PARENT_JOURNAL
                elif any(is_period_locked(move.date, move.journal_id, company=move.company_id) for move in entry | counterparts):
                    reason = 'period_locked'
                else:
                    reason = None
                offers.append(('unreconcile', 'finance.entries.post', reason))
        return self._liwan_resolve(entry.company_id, offers, write_block)

    @api.model
    def _liwan_payment_actions(self, payment, unallocated, allocated, write_block=UNSET):
        """``unallocated`` is what the posted payment holds open and ``allocated`` the invoices it is set against."""
        write_block = self._liwan_write_block() if write_block is UNSET else write_block
        revivable = payment.state in ('canceled', 'rejected')
        posted = payment.state in ('in_process', 'paid')
        locked = 'period_locked' if is_period_locked(payment.date, payment.journal_id, company=payment.company_id) else None
        if source_managed(payment):
            return self._liwan_resolve(payment.company_id, [], write_block)
        editable = payment.state == 'draft' and not payment.paired_internal_transfer_payment_id and not payment.liwan_intent_ids
        frozen = 'approval_frozen' if payment.state == 'draft' and canonical(payment).liwan_approval_request_id else None
        # The same evaluator as the posting: a staged settlement of an uncovered bill, or a withholding payment that
        # would settle something it was not registered for.
        uncovered = None
        if payment.state == 'draft':
            if payment.liwan_intent_ids and missing_coverage(payment.liwan_intent_ids.move_line_id.move_id):
                uncovered = REQUIRED
            elif advance_blocked(payment):
                uncovered = BILL_FIRST
        reused = REALLOCATION if payment.withholding_line_ids else None
        settled = payment.liwan_intent_ids.move_line_id.move_id if payment.state == 'draft' else allocated
        closed = PARENT_JOURNAL if settled._liwan_closed_documents() else None
        # A cancelled withholding payment stays final (its lines were computed for the bills it settled).
        revival_block = 'payment_intent_stale' if payment.withholding_line_ids else None
        offers = [
            ('cancel', 'finance.payments.post' if posted else 'finance.payments.manage', closed or locked if posted else frozen) if not revivable else None,
            ('reset_to_draft', 'finance.payments.post' if payment.move_id else 'finance.payments.manage', locked or revival_block) if revivable else None,
            ('post', 'finance.payments.post', locked or closed or uncovered or post_block(payment)) if payment.state == 'draft' else None,
            ('edit', 'finance.payments.manage', frozen) if editable else None,
            ('allocate', 'finance.payments.manage', reused) if posted and unallocated > 0 else None,
            # Undoing its settlement would leave its withholding standing against nothing: cancel it instead.
            ('unallocate', 'finance.payments.manage', reused or closed) if posted and allocated else None,
        ]
        return self._liwan_resolve(payment.company_id, [
            (action, capability, payment._liwan_cheque_action_block(action) or reason)
            for action, capability, reason in filter(None, offers)
        ], write_block)

    @api.model
    def _liwan_budget_actions(self, budget, write_block=UNSET):
        write_block = self._liwan_write_block() if write_block is UNSET else write_block
        draft = budget.state == 'draft'
        offers = [
            ('confirm', 'finance.budgets.manage', None) if draft else None,
            ('reset_to_draft', 'finance.budgets.manage', None) if not draft else None,
            ('cancel', 'finance.budgets.manage', None) if budget.state != 'cancelled' else None,
            ('edit_lines', 'finance.budgets.manage', None) if draft else None,
        ]
        return self._liwan_resolve(budget.company_id, [offer for offer in offers if offer], write_block)

    @api.model
    def _liwan_asset_actions(self, asset, write_block=UNSET):
        write_block = self._liwan_write_block() if write_block is UNSET else write_block
        manage = 'finance.assets.manage'
        if asset.state == 'draft':
            delete_block = 'has_posted_depreciation' if asset._liwan_has_posted_entry_history() else None
            offers = [('validate', manage, None), ('edit', manage, None), ('delete', manage, delete_block)]
        elif asset.state in ('open', 'close'):
            offers = [('dispose', manage, None)]
            posted = asset._liwan_posted_depreciate_lines()
            if asset.state == 'open':
                offers.append(('correct', manage, None))
                can_reset_opening = (
                    not asset.liwan_opening_date
                    or self.env['liwan.access.service']._liwan_has_capability(
                        self.env.user, 'finance.setup.manage', company=asset.company_id,
                    )
                )
                if can_reset_opening:
                    offers.append(('reset_to_draft', manage, 'has_posted_depreciation' if posted else None))
            if posted:
                last_move = posted[-1].move_id
                locked = 'period_locked' if is_period_locked(
                    last_move.date, last_move.journal_id, company=asset.company_id,
                ) else None
                offers.append(('reverse_last_depreciation', manage, locked))
        else:
            offers = []
        return self._liwan_resolve(asset.company_id, offers, write_block)
