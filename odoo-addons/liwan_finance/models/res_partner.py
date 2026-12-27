# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.serializers.zatca import ZATCA_FORMAT_CODE
from odoo.addons.liwan_notify.models.mail_send import same_mail_address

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

    def _liwan_owns_documents(self):
        """Any journal item that names the customer or a contact under it is the customer's: a document, a payment, a manual
        entry or a bank statement line. So are an invoice, bill, credit note or receipt whose header names it and a payment
        made with it, whoever their items name. Elevated: only whether one exists leaves this method."""
        if super()._liwan_owns_documents():
            return True
        env = self.sudo().env
        own = Domain('partner_id.commercial_partner_id', 'in', self.ids)
        return bool(
            env['account.move.line'].search_count(own & Domain('parent_state', '!=', 'cancel'), limit=1)
            or env['account.move'].search_count(
                Domain('move_type', 'in', env['account.move'].get_invoice_types(include_receipts=True))
                & Domain('state', '!=', 'cancel') & Domain('commercial_partner_id', 'in', self.ids), limit=1,
            ) or env['account.payment'].search_count(own & Domain('state', 'not in', ('canceled', 'rejected')), limit=1),
        )

    def write(self, vals):
        changed = self.browse()
        if 'email' in vals:
            changed = self.filtered(lambda partner: not same_mail_address(partner.email, vals['email']))
        result = super().write(vals)
        if changed:
            changed._liwan_redirect_waiting_mail()
        return result

    def _liwan_redirect_waiting_mail(self):
        """The email of these partners changed: a mail of a customer document that has not left must not reach the old one.

        ``email`` is all the address of such a mail is made of (``document_mail_address`` of ``liwan_notify``): the contact's,
        else that of the customer the document is booked on. A mail that waits belongs to a document marked as sent."""
        moves = self._liwan_every_move()
        moves.search([
            ('move_type', 'in', moves.get_sale_types()), ('state', '=', 'posted'), ('is_move_sent', '=', True),
            '|', ('partner_id', 'in', self.ids), ('commercial_partner_id', 'in', self.ids),
        ])._liwan_redirect_customer_mail()

    @api.model
    def _liwan_every_move(self):
        """The journal entries of every company, elevated on purpose (one documented case in tools/arch_documented_sudo.json):
        whoever moves a contact or corrects its email may hold no invoice right, and the contact may have documents in
        companies the caller does not work in."""
        return self.env['account.move'].sudo()

    @api.model
    def _liwan_contacts_left(self, former):
        """The invoices, bills, credit notes and receipts of a contact stay with the customer they were booked on.

        Each one that names the contact but is not booked on its present customer is addressed to the customer it is
        booked on (``_liwan_booked_customer``), in every state, whichever customer the contact left last. A delivery
        address that names the contact becomes that customer too, unless the document belongs to a customer the contact did
        not leave. Amounts, journal items, due dates, terms and matching do not change. Only a person who picks another
        customer on a draft changes its customer.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9). A move stores the customer it was
        booked on (``commercial_partner_id``), but the ZATCA document takes the buyer from ``partner_id`` as it is when
        it is sent (account_edi_ubl_cii/models/account_edi_xml_ubl_20.py:153, then the name and VAT number of its present
        company in l10n_sa_edi/models/account_edi_xml_ubl_21_zatca.py:272-303), so an invoice of the former customer
        would be sent to ZATCA in the name of the new one. Remove it when stock builds the buyer from the booked
        customer: ``test_canary_stock_still_names_the_present_company`` fails then. The PDF and the payment reminders
        read ``partner_id`` too: check them before removing it.

        Elevated on purpose (``_liwan_every_move``). ``former`` may hold contacts the caller cannot read: only their ids are
        used here.
        """
        super()._liwan_contacts_left(former)
        contact_ids = [contact.id for contact in former]
        moves = self._liwan_every_move()
        groups = moves.search([
            ('move_type', 'in', moves.get_invoice_types(include_receipts=True)),
            '|', ('partner_id', 'in', contact_ids), ('partner_shipping_id', 'in', contact_ids),
        ]).grouped(lambda move: self._liwan_left_addresses(move, former))
        groups.pop((), None)
        moves = moves.union(*groups.values())
        self._liwan_refuse_frozen_drafts(moves)
        self._liwan_hold_zatca_sends(moves.edi_document_ids.filtered(
            lambda document: document.edi_format_id.code == ZATCA_FORMAT_CODE,
        ).move_id.company_id)
        for addresses, group in groups.items():
            kept = [name for name in (*BOOKED_MOVE_FIELDS, 'partner_shipping_id') if name in group._fields and name not in addresses]
            for (customer, stored), booked in group.grouped(
                lambda move: (self._liwan_booked_customer(move), move.commercial_partner_id),
            ).items():
                vals = dict.fromkeys(addresses, customer.id)
                if 'partner_id' in addresses and customer != stored:
                    # The header follows its items: written as it is, stock would rewrite the posted items.
                    vals['commercial_partner_id'] = customer.id
                with booked.env.protecting([booked._fields[name] for name in kept], booked):
                    booked.with_context(**HEADER_ONLY_CONTEXT).write(vals)
            if 'partner_id' in addresses:
                group._liwan_redirect_payment_reminders()
                group._liwan_redirect_customer_mail()

    @api.model
    def _liwan_booked_customer(self, move):
        """The customer ``move`` (read elevated) is booked on: the one its journal items name. When a customer becomes a
        contact of another one, stock re-books its items on that one (account/models/partner.py:768), but not the header of
        a document that names one of its contacts. The header decides only while the items name no customer or several."""
        customer = move.line_ids.partner_id
        return customer if len(customer) == 1 else move.commercial_partner_id

    @api.model
    def _liwan_left_addresses(self, move, former):
        """The address fields of ``move`` (read elevated) that name a contact of ``former`` and must name its booked customer."""
        customer, partner, delivery = self._liwan_booked_customer(move), move.partner_id, move.partner_shipping_id
        stays = partner in former and customer not in (partner, partner.commercial_partner_id)
        # The customer the contact left may be the one the booked customer belongs to now.
        delivered = delivery in former and (former[delivery] == customer.commercial_partner_id or (stays and delivery == partner))
        return (*(('partner_id',) if stays else ()), *(('partner_shipping_id',) if delivered else ()))

    @api.model
    def _liwan_refuse_frozen_drafts(self, moves):
        """422 ``approval_frozen`` naming the drafts of ``moves`` that wait for or hold an approval, which freezes them.

        The caller may hold no invoice right, and a draft may be another company's: each is named by its kind and number
        (its id while it has none), never by its free-text reference."""
        frozen = moves.filtered(lambda move: move.state == 'draft' and move.liwan_approval_request_id)
        if not frozen:
            return
        names = [f'{move._get_move_display_name()}{"" if move.name else f" #{move.id}"}' for move in frozen]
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
