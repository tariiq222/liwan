# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.image import image_data_uri

from . import approval_control as control
from .account_payment_cheque import CHEQUE_BOUNCE
from .credit_limit import (
    commit_collected_invoice_post_warning,
    evaluate_collected_invoice_post,
    open_cheque_exposure,
)
from .purchase_tax import require_valid_move_taxes
from .vendor_withholding import check_manual_payment_entry, check_partial
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_finance.models.posting_gate import (
    PARENT_JOURNAL,
    PostingKind,
    PostingRefused,
    accounting_date,
    is_period_locked,
)
from odoo.addons.liwan_finance.serializers.zatca import (
    TEST_ENVIRONMENTS,
    ZATCA_FORMAT_CODE,
    is_dead_test_document,
    is_other_environment_invoice,
    zatca_document,
)

MOVE_TYPE_KINDS = {
    'out_invoice': 'customer_invoice', 'out_receipt': 'customer_invoice', 'out_refund': 'customer_credit_note',
    'in_invoice': 'vendor_bill', 'in_receipt': 'vendor_bill', 'in_refund': 'vendor_credit_note', 'entry': 'entry',
}
_KIND = object()
_CLOSING = object()
_CASH_BASIS = 'liwan.finance.cash_basis'
_REVERSAL = 'liwan.finance.reversal'
CHEQUE_DEPOSIT = object()
# The rate difference and cash basis entries of the partials being unlinked, which stock reverses after the partials are
# gone (``account.partial.reconcile.unlink``); set only there.
_UNDONE_EXCHANGE = 'liwan.finance.undone_exchange'
_UNDONE_CASH_BASIS = 'liwan.finance.undone_cash_basis'


class AccountPartialReconcile(models.Model):
    _inherit = 'account.partial.reconcile'

    @api.model_create_multi
    def create(self, vals_list):
        """Every payable match (registration, allocation, bank matching, a direct ORM reconcile) passes the vendor
        withholding guard; a refusal rolls the whole reconciliation back."""
        partials = super().create(vals_list)
        for partial in partials:
            check_partial(partial)
        return partials

    def _create_tax_cash_basis_moves(self):
        with marked(self.env, {_CASH_BASIS: self.ids}):
            return super()._create_tax_cash_basis_moves()

    def unlink(self):
        """Stock unlinks the partials first and then reverses their rate difference and cash basis entries, which by then
        have lost the link that makes them system entries (``exchange_move_id``, ``tax_cash_basis_rec_id``). They keep
        their kind for the call, so their reversals post as theirs, never as journal entries typed by hand."""
        cash_basis = self.env['account.move'].search([('tax_cash_basis_rec_id', 'in', self.ids)])
        undone = self.env.cr.precommit.data
        with marked(self.env, {
            _UNDONE_EXCHANGE: {*undone.get(_UNDONE_EXCHANGE, ()), *self.exchange_move_id.ids},
            _UNDONE_CASH_BASIS: {*undone.get(_UNDONE_CASH_BASIS, ()), *cash_basis.ids},
        }):
            return super().unlink()


class AccountMove(models.Model):
    _inherit = 'account.move'

    # Set only by the fiscal year-end close (controllers/finance_closing.py); never editable through the API.
    # Consumers of P&L actuals (reports, budgets) leave the moves with this year set out.
    liwan_closing_year = fields.Integer(string='Year-end closing of fiscal year', readonly=True, copy=False, index=True)
    liwan_check_deposit_id = fields.Many2one('account.check.deposit', readonly=True, copy=False, check_company=True,
                                           ondelete='set null', index='btree_not_null')
    liwan_bounced_payment_id = fields.Many2one('account.payment', readonly=True, copy=False, check_company=True,
                                              ondelete='restrict', index='btree_not_null')

    _closing_year_unique = models.UniqueIndex(
        '(company_id, liwan_closing_year) WHERE liwan_closing_year != 0',
        'A company has one year-end closing entry per fiscal year.',
    )

    def _build_credit_warning_message(self, record, current_amount=0.0, exclude_current=False, exclude_amount=0.0):
        """Count the customer's uncollected incoming cheques as exposure, for invoices and sales orders alike.

        A cheque already lowered the receivable (``credit``) at once, so a post-dated one would free credit the bank may
        never pay. Stock adds ``current_amount`` to ``credit`` and ``credit_to_invoice``; the open cheques ride on it.
        """
        partner = record.partner_id.commercial_partner_id
        if partner.credit_limit:
            current_amount += open_cheque_exposure(partner, record.company_id)
        return super()._build_credit_warning_message(
            record, current_amount=current_amount, exclude_current=exclude_current, exclude_amount=exclude_amount,
        )

    def _liwan_branch_journal(self, company, currency):
        """The branch ``company``'s own journal for this invoice, bill or note in ``currency``; 422 ``no_journal`` when it has
        none."""
        journal = self.env['account.journal']._liwan_own_journal(company, self._get_valid_journal_types()[0], currency)
        if not journal:
            raise PostingRefused(
                self.env._('Create a journal for this kind of document in the finance settings first.'), 'no_journal', 'journal_id',
            )
        return journal

    def _search_default_journal(self):
        """Override reason: stock also matches the journals of the parent companies (``_check_company_domain``), so an invoice
        of a branch could be booked in a journal the branch cannot read. A branch invoice takes the branch's own journal,
        one in the invoice's currency first as in stock; root companies and entries keep stock. Remove when ``test_stock_still_picks_a_parent_journal`` fails: stock no
        longer gives a branch its parent's journal (docs/odoo-update-assessment.md, section 9)."""
        company = self.company_id or self.env.company
        if company.parent_id and self.is_invoice(include_receipts=True):
            currency = self.env['res.currency']
            # As in stock: a currency not computed yet waits for the journal, so it is not asked for here.
            if self.env.cache.contains(self, self._fields['currency_id']):
                currency = self.currency_id or currency.browse(self.env.context.get('default_currency_id'))
            return self._liwan_branch_journal(company, currency)
        return super()._search_default_journal()

    def copy_data(self, default=None):
        """A reversal, a debit note and a recurring copy take the journal of their source: a branch invoice recorded in a
        parent journal is copied into the branch's own one."""
        vals_list = super().copy_data(default)
        for move, vals in zip(self, vals_list):
            company = move.company_id
            if (company.parent_id and move.is_invoice(include_receipts=True) and vals.get('journal_id')
                    and not self.env['account.journal']._liwan_is_own(company, vals['journal_id'])):
                vals['journal_id'] = move._liwan_branch_journal(company, move.currency_id).id
        return vals_list

    def _liwan_closed_documents(self):
        """The documents of a branch among these whose journal, or the journal of the invoice they reverse, is a parent
        company's journal the caller cannot read. A document the caller cannot read at all is not one of them: a cheque of the
        parent may settle a branch invoice its bank clerk never sees.

        Ask in the environment of the request: ``with_company(branch)`` closes the parent's journals to a user of both.
        """
        moves = self._filtered_access('read').filtered('company_id.parent_id')
        journals = (moves | moves.reversed_entry_id).journal_id
        closed = journals - journals._liwan_readable()
        return moves.filtered(lambda move: (move.journal_id | move.reversed_entry_id.journal_id) & closed)

    def _liwan_require_open_journal(self):
        """422 ``parent_journal`` when one of these is a document ``_liwan_closed_documents`` names."""
        closed = self._liwan_closed_documents()
        if closed:
            raise self._liwan_parent_journal_refusal(closed[0].company_id)

    @api.model
    def _liwan_parent_journal_refusal(self, branch):
        """The one refusal of a write on, or through, a document of ``branch`` in a closed parent journal. The parent company is
        named only to a caller who reads it."""
        parent = branch.with_env(self.env).parent_id._filtered_access('read')
        return PostingRefused(self.env._(
            'This document, or one it pays, credits or is matched with, is recorded in a journal of the parent company, so '
            'this cannot be done from this branch. Ask the finance staff of %(company)s.',
            company=parent.name or self.env._('the parent company'),
        ), PARENT_JOURNAL)

    @api.model
    def _liwan_closing_entry(self, values):
        return self.with_context(_closing=_CLOSING).create(values).with_env(self.env)

    def _reverse_moves(self, default_values_list=None, cancel=False):
        if any(move.state == 'draft' and move.liwan_approval_request_id for move in self):
            raise PostingRefused(self.env._('Withdraw the approval before changing this draft.'), 'approval_frozen')
        # Stock copies the original CABA partial id on a reversal, before assigning its own link.
        with marked(self.env, {_REVERSAL: self.ids, _CASH_BASIS: self.tax_cash_basis_rec_id.ids}):
            return super()._reverse_moves(default_values_list=default_values_list, cancel=cancel)

    def _liwan_check_origins(self, vals):
        origins = self.env.cr.precommit.data
        cash_basis = vals.get('tax_cash_basis_rec_id') or self.env.context.get('default_tax_cash_basis_rec_id')
        reversal = vals.get('reversed_entry_id') or self.env.context.get('default_reversed_entry_id')
        if ((cash_basis and cash_basis not in origins.get(_CASH_BASIS, ()))
                or (reversal and reversal not in origins.get(_REVERSAL, ()) and self.browse(reversal)._liwan_posting_kind().system)):
            raise AccessError(self.env._('The document origin cannot be changed.'))

    @api.model_create_multi
    def create(self, vals_list):
        control.guard_create(self, vals_list)
        for vals in vals_list:
            self._liwan_check_origins(vals)
            for field, marker in (('liwan_check_deposit_id', CHEQUE_DEPOSIT), ('liwan_bounced_payment_id', CHEQUE_BOUNCE)):
                origin = vals.get(field, self.env.context.get(f'default_{field}'))
                if origin and self.env.context.get('liwan_cheque_origin') != (marker, origin):
                    raise AccessError(self.env._('Use the cheque action to create this accounting entry.'))
            payment = vals.get('origin_payment_id') or self.env.context.get('default_origin_payment_id')
            if payment and not control.is_posting(self.env['account.payment'].browse(payment)):
                raise AccessError(self.env._('Generate the payment move through its payment.'))
            if (vals.get('liwan_closing_year') or self.env.context.get('default_liwan_closing_year')) and self.env.context.get('_closing') is not _CLOSING:
                raise AccessError(self.env._('Create a closing entry through the fiscal close.'))
            if vals.get('state', self.env.context.get('default_state')) == 'posted':
                raise AccessError(self.env._('Use the posting action.'))
            if vals.get('reversed_entry_id') in self.env.cr.precommit.data.get(_REVERSAL, ()):
                # The reversal wizard defaults future credits to auto-post. They need their own poster.
                vals['auto_post'] = 'no'
            self._liwan_prepare_schedule_create(vals)
        with marked(self.env, {'liwan.finance.creating': [True]}):
            # CE copy() runs dynamic line sync on its source. Exclude frozen drafts only;
            # posted source invoices must still participate in credit-note tax recomputation.
            source = self.filtered(lambda move: not (move.state == 'draft' and move.liwan_approval_request_id))
            moves = super(AccountMove, source).create(vals_list)
        for move in moves.filtered(lambda item: item.auto_post != 'no'):
            control.lock_policies(move.company_id)
            control.check_schedule(move, move.auto_post)
        return moves

    def write(self, vals):
        if {'liwan_check_deposit_id', 'liwan_bounced_payment_id'}.intersection(vals):
            raise AccessError(self.env._('The cheque entry origin cannot be changed.'))
        if vals.get('state') in ('draft', 'cancel'):
            self._liwan_guard_cheque_move_lifecycle()
        if self._liwan_cron_drop(vals):
            return self._liwan_recover_schedule()
        vals = self._liwan_prepare_schedule_write(vals)
        if 'reversed_entry_id' in vals and any(move.reversed_entry_id.id != vals['reversed_entry_id'] for move in self):
            raise AccessError(self.env._('The document origin cannot be changed.'))
        if {'tax_cash_basis_rec_id', 'reversed_entry_id'}.intersection(vals):
            self._liwan_check_origins(vals)
        if 'origin_payment_id' in vals and any(move.origin_payment_id.id != vals['origin_payment_id'] for move in self):
            raise AccessError(self.env._('The originating payment cannot be changed.'))
        if 'liwan_closing_year' in vals and any(move.liwan_closing_year != vals['liwan_closing_year'] for move in self):
            raise AccessError(self.env._('A closing year cannot be edited.'))
        if vals.get('state') == 'posted' and any(not control.is_posting(move) for move in self):
            raise AccessError(self.env._('Use the posting action.'))
        control.guard_edit(self, vals)
        if self._liwan_schedule_metadata_write(vals):
            # CE's invoice sync writes dirty flags even for metadata. Frozen drafts must keep their lines untouched.
            return super(AccountMove, self.with_context(skip_invoice_sync=True)).write(vals)
        return super().write(vals)

    def unlink(self):
        self._liwan_guard_cheque_move_lifecycle()
        control.guard_edit(self)
        if self._liwan_has_recurring_copies():
            raise PostingRefused(
                self.env._('This document is the origin of a recurring series and cannot be deleted.'),
                'has_recurring_copies',
            )
        return super().unlink()

    def button_draft(self):
        self._liwan_guard_cheque_move_lifecycle()
        self._liwan_free_zatca_test_document()
        return super().button_draft()

    def _liwan_free_zatca_test_document(self):
        """Take the chain index of each of these documents that waits under a test link which does not count here.

        Stock keeps the index of a document without an answer (a timeout, a 401 or 403), because ZATCA may have it, and then
        its content, its journal and the environment stay as they are until the answer. A test environment never holds a real
        invoice and nothing is sent to it any more, so that answer never comes.
        """
        self.filtered(is_dead_test_document).write({'l10n_sa_chain_index': False})

    def button_cancel(self):
        self._liwan_require_open_journal()
        self._liwan_guard_cheque_move_lifecycle()
        return super().button_cancel()

    def _is_ready_to_be_sent(self):
        """A document of another ZATCA environment never goes to its customer: ZATCA never received it as a real one.

        Odoo's hook for exactly this (account/models/account_move.py:7339), which account_edi extends the same way: stock
        holds a document back only while its EDI document waits, and one that the sandbox or the simulation accepted waits
        no more. Everything that mails a document asks here, so no caller checks the environment by itself; False makes
        stock and LiwanOS skip the mail and nothing else.
        """
        return super()._is_ready_to_be_sent() and not is_other_environment_invoice(self)

    def _liwan_guard_cheque_move_lifecycle(self):
        for move in self:
            if (move.liwan_bounced_payment_id or (move.liwan_check_deposit_id and
                    self.env.context.get('liwan_cheque_origin') != (CHEQUE_DEPOSIT, move.liwan_check_deposit_id.id))):
                raise AccessError(self.env._('Use the cheque or deposit to change its accounting entry.'))
            if move.origin_payment_id.liwan_is_cheque:
                move.origin_payment_id._liwan_guard_cheque_action('reset_to_draft')

    def _liwan_detail_extras(self):
        """What an installed bridge adds to the wire shape of this document's record page, as ``{key: value}``."""
        self.ensure_one()
        return {}

    def _liwan_sends_zatca(self):
        """Whether its journal sends this document to ZATCA: the journal carries the format and the format covers it
        (``account.edi.format._liwan_zatca_covers``)."""
        self.ensure_one()
        return any(
            edi_format.code == ZATCA_FORMAT_CODE and edi_format._liwan_zatca_covers(self)
            for edi_format in self.journal_id.edi_format_ids
        )

    def _liwan_credited_invoice(self):
        """The customer invoice this credit note reverses; empty for any other document.

        Stock reverses a credit note into an invoice (``TYPE_REVERSE_MAP``, account/models/account_move.py:59): that
        one is a new invoice, not a credit note, and credits nothing.
        """
        self.ensure_one()
        origin = self.reversed_entry_id
        if self.move_type == 'out_refund' and origin.move_type == 'out_invoice':
            return origin
        return self.env['account.move']

    def _liwan_credited_taxes(self):
        """The taxes of the invoice this credit note reverses: what a line typed on this document may carry while its
        establishment is not registered for VAT."""
        return self._liwan_credited_invoice().invoice_line_ids.tax_ids

    @api.model
    def _liwan_posting_kinds(self):
        """The origins of a posted entry, ``{name: PostingKind}``; an addon with an origin of its own adds it through super.

        A user kind is refused in a locked period. A system kind is posted by Odoo for a user action and keeps Odoo's
        behaviour (the accounting date moves to the first open day).
        """
        kinds = [
            PostingKind('customer_invoice', policy='customer_invoice', family='invoices'),
            PostingKind('customer_credit_note', policy='customer_invoice', family='invoices'),
            PostingKind('vendor_bill', policy='vendor_bill', family='invoices'),
            PostingKind('vendor_credit_note', policy='vendor_bill', family='invoices'),
            PostingKind('entry', policy='entry', family='entries'),
            PostingKind('payment', policy='payment', family='payments'),
            PostingKind('bank_statement_line'), PostingKind('asset'), PostingKind('closing'),
            PostingKind('check_deposit'), PostingKind('check_bounce'),
        ]
        kinds += [PostingKind(name, system=True) for name in ('exchange_difference', 'cash_basis', 'gateway_payment')]
        return {kind.name: kind for kind in kinds}

    @api.model
    def _liwan_policy_kinds(self):
        registry = {}
        for name, kind in self._liwan_posting_kinds().items():
            if not kind.policy:
                continue
            first = registry.setdefault(kind.policy, kind)
            if (name != kind.name or kind.system or kind.family not in ('entries', 'payments', 'invoices')
                    or first.family != kind.family or bool(first.adapter) != bool(kind.adapter)):
                raise ValueError(f'Incompatible posting kind: {name}')
        return registry

    def _liwan_as_posting_kind(self, name):
        """These moves, posted in the context of the registered kind ``name`` (an origin that leaves no stored trace
        before the post). The gate checks the kind against the registry, so a name sent from outside never counts."""
        return self.with_context(liwan_posting_kind=self._liwan_posting_kinds()[name], _liwan_origin=_KIND)

    @api.model
    def _liwan_creating_exchange_difference(self):
        """Whether this environment is stock creating the rate difference entries of a reconciliation
        (``account.move.line._create_exchange_difference_moves``, marked as the ``exchange_difference`` kind)."""
        return (self.env.context.get('_liwan_origin') is _KIND
                and self.env.context.get('liwan_posting_kind') == self._liwan_posting_kinds()['exchange_difference'])

    def _liwan_posting_kind(self):
        """The kind of this move: the one its caller marked, else what its stored facts say it is."""
        self.ensure_one()
        kinds = self._liwan_posting_kinds()
        marked = self.env.context.get('liwan_posting_kind')
        if marked is not None:
            if self.env.context.get('_liwan_origin') is not _KIND or marked not in kinds.values():
                raise PostingRefused(self.env._('Unknown posting kind.'), 'invalid')
            return marked
        undone = self.env.cr.precommit.data
        if self.move_type == 'entry' and (self.tax_cash_basis_rec_id or self.id in undone.get(_UNDONE_CASH_BASIS, ())):
            return kinds['cash_basis']
        if self.move_type == 'entry' and self.id in undone.get(_UNDONE_EXCHANGE, ()):
            return kinds['exchange_difference']
        if self.move_type == 'entry' and self.reversed_entry_id and self.reversed_entry_id._liwan_posting_kind().system:
            return self.reversed_entry_id._liwan_posting_kind()  # the reversal of a rate difference or cash basis entry
        if self.origin_payment_id:
            return self.origin_payment_id._liwan_posting_kind()
        if self.move_type == 'entry' and self.statement_line_id and self.statement_line_id.move_id == self:
            return kinds['bank_statement_line']
        if self.move_type == 'entry':
            assets = self.line_ids.asset_id
            active = self.env.cr.precommit.data.get('liwan.finance.depreciating', set())
            if assets and (set(assets.ids) <= active or self in assets.depreciation_line_ids.move_id):
                return kinds['asset']
            if active and self.reversed_entry_id:
                # OCA does not copy asset_id to reversal lines. Trust the origin only inside the asset operation.
                origin_assets = self.reversed_entry_id.line_ids.asset_id
                if origin_assets and set(origin_assets.ids) <= active:
                    return kinds['asset']
            if self.liwan_closing_year:
                return kinds['closing']
            if self.liwan_check_deposit_id:
                return kinds['check_deposit']
            if self.liwan_bounced_payment_id:
                return kinds['check_bounce']
        return kinds[MOVE_TYPE_KINDS[self.move_type]]

    def _liwan_require_postable(self, soft=False):
        """Refuse the posting of a move whose kind is not a system one when a lock date covers its accounting date.

        A soft post leaves a move dated after today to the cron that posts it on its date, as stock does, and the
        gate sees it again then.
        """
        today = fields.Date.context_today(self)
        for move in self:
            day = accounting_date(move)
            if move._liwan_posting_kind().system or (soft and move.date > today):
                continue
            if (is_period_locked(day, move.journal_id, move._affect_tax_report(), company=move.company_id)
                    or (move.move_type == 'out_invoice' and move.invoice_date and move.date != day and is_period_locked(
                        move.date, move.journal_id, move._affect_tax_report(), company=move.company_id))):
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=day), 'period_locked', 'date',
                )

    def _post(self, soft=True):
        """Post, once the gate lets every move through and no sales line of an establishment not registered for VAT
        carries a tax it does not keep.

        The constraint on ``account.move.line.tax_ids`` sees a write of the taxes only: a draft taxed while the
        establishment was registered would otherwise post with its VAT after it left the registration.
        """
        if not self:
            return super()._post(soft)
        if soft and self._liwan_scheduled_batch():
            return self._liwan_post_scheduled_batch()
        controlled = self.filtered(lambda move: move._liwan_posting_kind().policy and not move.origin_payment_id)
        control.lock_documents(controlled)
        self._liwan_require_postable(soft)
        self.invoice_line_ids._liwan_require_kept_taxes()
        today = fields.Date.context_today(self)
        for move in self:
            if move.liwan_check_deposit_id or move.liwan_bounced_payment_id:
                control.check_post_right(move, 'payments')
            if move.move_type in ('out_invoice', 'out_refund', 'in_invoice', 'in_refund') and not move._liwan_posting_kind().system:
                require_valid_move_taxes(move)
            if move.origin_payment_id and not control.is_posting(move.origin_payment_id) and not move._liwan_posting_kind().system:
                raise PostingRefused(self.env._('Post the originating payment instead.'), 'invalid_state')
            if not (soft and move.date > today):
                # Checked when the entry posts, a scheduled or approved one included, not when it is scheduled.
                check_manual_payment_entry(move)
        ready = controlled.filtered(lambda move: not soft or move.date <= today)
        for move in controlled - ready:
            control.check_schedule(move, move.auto_post if move.auto_post != 'no' else 'at_date')
        scheduled = self.filtered(lambda move: soft and move.date <= today and move.auto_post != 'no')
        for move in scheduled:
            move._liwan_require_unattended()
        for move in ready:
            control.check_post(move)
        with self.env.cr.savepoint(), control.posting(ready | (self - controlled)):
            for move in ready.filtered(control.rewrite_date):
                day = control.posting_day(move)
                move.write({'invoice_date': day, 'date': day})
                control.validate_rewrite(move, day)
            self._liwan_require_postable(soft)
            warned = {move.id for move in ready if evaluate_collected_invoice_post(move)}
            posted = super()._post(soft)
            for move in posted & scheduled:
                move._liwan_log_scheduled_post()
            posted.filtered('liwan_hold_reason')._liwan_clear_hold()
            for move in (posted & ready).filtered('liwan_approval_request_id'):
                control.consume(move)
            for move in posted:
                move._liwan_log_zatca_test_document()
                if move.id in warned:
                    commit_collected_invoice_post_warning(move)
            return posted

    def _liwan_log_zatca_test_document(self):
        """Record each document posted under a link to a ZATCA test environment: ZATCA never receives it as a real invoice."""
        environment = zatca_document(self).liwan_zatca_environment
        if environment in TEST_ENVIRONMENTS:
            self.env['liwan.finance.audit.event']._liwan_log('zatca_test_document_issued', self, outcome=environment)

    def _liwan_is_asset_linked_entry(self):
        """True when this journal entry is a fixed-asset depreciation/disposal move or its reversal.

        Checks ``account.move.line.asset_id`` across the move and its reversal chain as well as live
        ``account.asset.line`` links so both sides of a reversed depreciation entry remain protected from manual
        entry reset-to-draft even after ``asset_line.move_id`` is cleared or the asset is reset to draft.
        """
        self.ensure_one()
        if self.move_type != 'entry':
            return False
        related = self | self.reversed_entry_id | self.reversal_move_ids
        if any(line.asset_id for line in related.line_ids):
            return True
        return bool(self.env['account.asset.line'].search(
            [('move_id', 'in', related.ids), ('type', 'in', ('depreciate', 'remove'))], limit=1,
        ))

    def _liwan_zatca_qr_data_uri(self):
        """The ZATCA QR of a Saudi invoice as an inline PNG, so the PDF never fetches /report/barcode."""
        self.ensure_one()
        png = self.env['ir.actions.report'].barcode('QR', self.l10n_sa_qr_code_str, width=200, height=200)
        return image_data_uri(base64.b64encode(png))
