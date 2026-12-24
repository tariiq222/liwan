# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.serializers.zatca import ZATCA_FORMAT_CODE

# The partner routes write a party's accounting fields under this marker, after liwan.customers.service wrote its
# identity: the liwan_core write guard lets a protected actor (a system administrator holding finance.partners.manage)
# write exactly these fields of a party that is no user's and no company's partner.
FINANCE_PARTNER_MARKER = 'liwan_finance.partner_ids'
FINANCE_PARTNER_FIELDS = frozenset({
    'vat', 'company_registry', 'street', 'city', 'state_id', 'country_id', 'customer_rank', 'supplier_rank',
    'property_account_position_id',
    'credit_limit', 'use_partner_credit_limit',
})

# The stored fields of a move that stock computes again when its ``partner_id`` is written. A document that stays with its
# customer keeps them as booked: its terms and due date, fiscal position, bank account, payment method, salesperson, team
# and note. ``team_id`` exists only with the stock ``sale`` module.
BOOKED_MOVE_FIELDS = (
    'commercial_partner_id', 'fiscal_position_id', 'invoice_date_due', 'invoice_payment_term_id', 'invoice_user_id',
    'narration', 'partner_bank_id', 'preferred_payment_method_line_id', 'team_id',
)
# Stock's own keys (account/models/account_move.py:3963, :3767, :3982): a posted move accepts the write of its header, the
# journal items are not rebuilt from it, and a draft is not marked as edited by hand.
HEADER_ONLY_CONTEXT = {'skip_readonly_check': True, 'skip_invoice_sync': True, 'skip_is_manually_modified': True}


class ResPartner(models.Model):
    _inherit = 'res.partner'

    @api.model
    def _liwan_marked_write_fields(self):
        return {**super()._liwan_marked_write_fields(), FINANCE_PARTNER_MARKER: FINANCE_PARTNER_FIELDS}

    @api.model
    def _liwan_contacts_left(self, former):
        """The invoices, bills, credit notes and receipts of a contact stay with the customer they were booked on.

        Each one that names the contact and is booked on its former customer is addressed to that customer, in every
        state; amounts, journal items, due dates, terms and matching do not change. Only a person who picks another
        customer on a draft changes its customer.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9). A move stores the customer it was
        booked on (``commercial_partner_id``), but the ZATCA document takes the buyer from ``partner_id`` as it is when
        it is sent (account_edi_ubl_cii/models/account_edi_xml_ubl_20.py:153, then the name and VAT number of its present
        company in l10n_sa_edi/models/account_edi_xml_ubl_21_zatca.py:272-303), so an invoice of the former customer
        would be sent to ZATCA in the name of the new one. Remove it when stock builds the buyer from the booked
        customer: ``test_canary_stock_still_names_the_present_company`` fails then. The PDF and the payment reminders
        read ``partner_id`` too: check them before removing it.

        Elevated on purpose (one documented case in tools/arch_documented_sudo.json): whoever moves the contact may hold no
        invoice right, and the contact may have documents in companies the caller does not work in. ``former`` may hold
        contacts the caller cannot read: only their ids are used here.
        """
        super()._liwan_contacts_left(former)
        moves = self.env['account.move'].sudo().search([
            ('move_type', 'in', self.env['account.move'].get_invoice_types(include_receipts=True)),
            ('partner_id', 'in', [contact.id for contact in former]),
        ]).filtered(lambda move: move.commercial_partner_id == former[move.partner_id])
        self._liwan_refuse_frozen_drafts(moves)
        self._liwan_hold_zatca_sends(moves.edi_document_ids.filtered(
            lambda document: document.edi_format_id.code == ZATCA_FORMAT_CODE,
        ).move_id.company_id)
        # The delivery address may be another contact that left with this one.
        for (customer, ships_to_leaver), group in moves.grouped(
            lambda move: (move.commercial_partner_id, former.get(move.partner_shipping_id) == move.commercial_partner_id),
        ).items():
            vals, kept = {'partner_id': customer.id}, [*BOOKED_MOVE_FIELDS]
            if ships_to_leaver:
                vals['partner_shipping_id'] = customer.id
            else:
                kept.append('partner_shipping_id')
            with group.env.protecting([group._fields[name] for name in kept if name in group._fields], group):
                group.with_context(**HEADER_ONLY_CONTEXT).write(vals)
        # A reminder still in the mail queue carries the address of the contact.
        moves._liwan_cancel_payment_reminders()

    @api.model
    def _liwan_refuse_frozen_drafts(self, moves):
        """422 ``approval_frozen`` naming the drafts of ``moves`` that wait for or hold an approval, which freezes them.

        The caller may hold no invoice right: a draft is named by its own display name (and its id while it has no
        number), nothing else."""
        frozen = moves.filtered(lambda move: move.state == 'draft' and move.liwan_approval_request_id)
        if not frozen:
            return
        names = [move.display_name if move.name else f'{move.display_name} #{move.id}' for move in frozen]
        code = 'approval_frozen'
        raise LiwanAccessRule(code, self.env._(
            'This contact has draft documents under approval: %(documents)s. Withdraw their approval or post them, then '
            'move the contact.', documents=', '.join(names),
        ))

    @api.model
    def _liwan_hold_zatca_sends(self, companies):
        """Let no ZATCA send of ``companies`` run into the documents this transaction writes: take the ZATCA lock of each,
        or 409 ``zatca_environment_busy``.

        After ZATCA accepts an invoice, stock writes on the other blocked invoices of its journal
        (l10n_sa_edi/models/account_journal.py:93). Had this transaction written one of them meanwhile, the sender would
        roll back an accepted invoice and send it again. The lock is released at commit, and a sender whose snapshot is
        older would then still take it; the empty write (``write_date``) makes that sender's lock fail with a
        serialization error instead, before it sends anything, and it is replayed."""
        for company in companies.sorted('id'):
            if not company._liwan_try_lock_zatca():
                code = 'zatca_environment_busy'
                raise LiwanAccessRule(code, self.env._(
                    'Invoices are being sent to ZATCA right now. Try again in a moment.',
                ), status=409)
        companies.write({})
