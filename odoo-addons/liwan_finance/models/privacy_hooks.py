# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError, ConcurrencyError
from odoo.fields import Domain

from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    ACTION_RETAIN,
    refuse_incomplete,
)

OWNER = 'liwan_finance'
DOCUMENT_KEY = 'finance_documents'
LINE_KEY = 'finance_entry_lines'
PAYMENT_KEY = 'finance_payments'
STATEMENT_KEY = 'finance_statement_lines'
DRAFT_KEY = 'finance_draft_copies'
ANNOUNCEMENT_KEY = 'finance_paid_announcements'
ANNOUNCEMENT = 'liwan.finance.paid.announcement'
ANNOUNCEMENT_RACE = 'an invoice of the customer was announced after this snapshot opened; the request is replayed'
# The e-mail a draft document was received from is a copy of the person's address; a posted document keeps it.
DRAFT_PERSONAL_FIELDS = ('invoice_source_email',)
MANAGE_DRAFTS = 'finance.invoices.manage'
# The capability that opens the records of a model on its finance route, asked in the company of each record. Stock groups
# that other applications imply (salesman, purchase user) also read accounting documents, so the ACL is not the gate.
READ_CAPABILITIES = {
    'account.move': 'finance.invoices.read',
    'account.move.line': 'finance.invoices.read',
    'account.payment': 'finance.payments.read',
    'account.bank.statement.line': 'finance.bank.read',
}
# The finance records that keep a party's declared tax residence after an erase.
HOLDER_MODELS = ('account.move', 'account.move.line', 'account.payment', 'account.bank.statement.line')


def document_domain(partners):
    return [('partner_id', 'in', partners.ids)]


def draft_domain(partners):
    return [('partner_id', 'in', partners.ids), ('state', '=', 'draft')]


def announcement_domain(partners):
    """The paid-invoice announcements made about one of ``partners``: the commercial party of the invoice when it was
    announced, whose reference they copied, whatever party the invoice names now. A contact's erase leaves those of its
    company."""
    return [('commercial_partner_id', 'in', partners.ids)]


class LiwanFinancePrivacyHooks(models.AbstractModel):
    """What Finance holds about a customer: accounting documents, which the law keeps.

    Invoices, credit notes, journal items, payments and bank statement lines keep their link to the customer, their
    numbers, dates and amounts: an erase changes none of them, and the customer record they point to is anonymised, so
    they then show the marker name. Three kinds of text stay on a posted document and are named in ``not_covered``: the
    name or address a document printed or stored when it was posted (the PDF and e-invoice XML of a posted invoice are
    stored documents), journal item descriptions, and the counterparty name a bank statement line copied from the
    bank's file. A draft is not yet a legal document: the address it was received from is cleared.

    A paid-invoice announcement copied the customer's external reference and never changes, so an erase deletes it with its
    lines; the invoice keeps its mark, is not announced again and leaves the pull.

    Reads, the draft write and the delete run as the caller; only whether a party keeps its declared tax residence is
    decided over every company (``_liwan_subject_retained_tax_residence``). The caller reaches the documents, payments and
    statement lines of the companies where they hold the finance capability that reads them (``READ_CAPABILITIES``),
    whatever another application's groups let the ORM show. The rest is neither exported nor counted nor erased and the
    service reports it incomplete, which refuses the erase; so does a draft of a company where the caller may read but not
    change drafts (``MANAGE_DRAFTS``). The announcements are opened by the privacy capabilities themselves.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {
            **super()._liwan_subject_coverage(),
            DOCUMENT_KEY: ('account.move', document_domain),
            LINE_KEY: ('account.move.line', document_domain),
            PAYMENT_KEY: ('account.payment', document_domain),
            STATEMENT_KEY: ('account.bank.statement.line', document_domain),
            DRAFT_KEY: ('account.move', draft_domain),
            ANNOUNCEMENT_KEY: (ANNOUNCEMENT, announcement_domain),
        }

    @api.model
    def _liwan_subject_not_covered(self):
        return [*super()._liwan_subject_not_covered(), 'accounting_name_copies']

    @api.model
    def _liwan_finance_reach(self, model_name, domain, capability=None):
        """``domain`` within the companies where the caller holds ``capability``, by default the one that reads
        ``model_name``; unchanged for a model no finance capability gates and for a superuser environment, as with record
        rules. What the hooks list and what the service counts as visible both go through it, so they never differ."""
        capability = capability or READ_CAPABILITIES.get(model_name)
        if not capability or self.env.su:
            return domain
        companies = self.env['liwan.access.service']._liwan_operation_capability_company_ids(capability)
        return Domain(domain) & Domain('company_id', 'in', companies)

    @api.model
    def _liwan_finance_search(self, model_name, domain):
        """The records of ``model_name`` the domain finds within the caller's reach (archived included); none without an
        ACL."""
        try:
            return self.env[model_name].with_context(active_test=False).search(self._liwan_finance_reach(model_name, domain))
        except AccessError:
            return self.env[model_name]

    @api.model
    def _liwan_finance_subject(self, partners):
        search = self._liwan_finance_search
        return {
            DOCUMENT_KEY: search('account.move', document_domain(partners)),
            LINE_KEY: search('account.move.line', document_domain(partners)),
            PAYMENT_KEY: search('account.payment', document_domain(partners)),
            STATEMENT_KEY: search('account.bank.statement.line', document_domain(partners)),
            DRAFT_KEY: search('account.move', draft_domain(partners)),
            ANNOUNCEMENT_KEY: search(ANNOUNCEMENT, announcement_domain(partners)),
        }

    @api.model
    def _liwan_subject_export(self, partners):
        subject = self._liwan_finance_subject(partners)
        return [
            *super()._liwan_subject_export(partners),
            {
                'key': DOCUMENT_KEY, 'title': 'Invoices and credit notes',
                'header': ['id', 'number', 'customer_id', 'type', 'date', 'due_date', 'state', 'payment_state',
                           'untaxed', 'tax', 'total', 'currency'],
                'rows': [
                    [move.id, move.name, move.partner_id.id, move.move_type, move.invoice_date, move.invoice_date_due,
                     move.state, move.payment_state, move.amount_untaxed, move.amount_tax, move.amount_total,
                     move.currency_id.name]
                    for move in subject[DOCUMENT_KEY].filtered(lambda move: move.is_invoice(include_receipts=True))
                ],
            },
            {
                'key': PAYMENT_KEY, 'title': 'Payments',
                'header': ['id', 'number', 'customer_id', 'type', 'date', 'state', 'amount', 'currency'],
                'rows': [
                    [payment.id, payment.name, payment.partner_id.id, payment.payment_type, payment.date,
                     payment.state, payment.amount, payment.currency_id.name]
                    for payment in subject[PAYMENT_KEY]
                ],
            },
            {
                'key': ANNOUNCEMENT_KEY, 'title': 'Paid invoice announcements',
                'header': ['id', 'invoice_id', 'announced_at', 'customer_reference'],
                'rows': [
                    [announcement.id, announcement.move_id.id, announcement.announced_at,
                     announcement.customer_external_ref or None]
                    for announcement in subject[ANNOUNCEMENT_KEY]
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        subject = self._liwan_finance_subject(partners)
        actions = {
            DOCUMENT_KEY: ACTION_RETAIN, LINE_KEY: ACTION_RETAIN, PAYMENT_KEY: ACTION_RETAIN,
            STATEMENT_KEY: ACTION_RETAIN, DRAFT_KEY: ACTION_ERASE, ANNOUNCEMENT_KEY: ACTION_ERASE,
        }
        return [
            *super()._liwan_subject_erase_preview(partners),
            *({'key': key, 'owner': OWNER, 'action': action, 'count': len(subject[key])} for key, action in actions.items()),
        ]

    @api.model
    def _liwan_subject_retained_tax_residence(self, partners):
        """A party Finance holds documents of keeps its declared tax residence with them (owner decision 2): its open
        bills are still paid under the withholding they were posted with.

        Fails closed: a party loses the flag only when no finance document names it or one of its contacts, or stores it
        as its commercial party, in any company. The caller may not see them all (no finance right, another branch), so
        each party is judged by the privacy service's elevated count, which answers only whether one exists."""
        service = self.env['liwan.customers.privacy.service']
        retained = partners.browse()
        for party in partners:
            named = ['|', ('partner_id', '=', party.id), ('partner_id.commercial_partner_id', '=', party.id)]
            holds = any(service._liwan_elevated_count(model, named) for model in HOLDER_MODELS)
            if holds or service._liwan_elevated_count('account.move', [('commercial_partner_id', '=', party.id)]):
                retained |= party
        return super()._liwan_subject_retained_tax_residence(partners) | retained

    @api.model
    def _liwan_refuse_unseen_announcements(self, partners):
        """Replay the erase when a payment announced an invoice of ``partners`` that this snapshot cannot see.

        An announcement is an insert, which does not conflict with the erase at REPEATABLE READ and would survive it. The
        service holds the rows of ``partners`` by now (``_liwan_lock``) and an announcement refers to its party, so none
        can be under way: one that was has committed. A cursor of its own (a new snapshot) then sees every announcement
        there is, counted by the service whatever the caller may see. ``ConcurrencyError`` makes Odoo's ``retrying`` replay
        the request in a snapshot that sees them too.
        """
        unseen = [
            *announcement_domain(partners),
            ('id', 'not in', self._liwan_finance_search(ANNOUNCEMENT, announcement_domain(partners)).ids),
        ]
        with self.env.registry.cursor() as cr:
            fresh = api.Environment(cr, self.env.uid, self.env.context)
            if fresh['liwan.customers.privacy.service']._liwan_elevated_count(ANNOUNCEMENT, unseen):
                raise ConcurrencyError(ANNOUNCEMENT_RACE)

    @api.model
    def _liwan_subject_erase(self, partners):
        of_partners = draft_domain(partners)
        drafts = self._liwan_finance_search('account.move', of_partners)
        if drafts != drafts.filtered_domain(self._liwan_finance_reach('account.move', of_partners, MANAGE_DRAFTS)):
            # A draft of a company where the caller may not change drafts, whatever the company of the session. Before the
            # writes of any other hook: a refusal leaves nothing changed.
            refuse_incomplete([{'key': DRAFT_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}])
        self._liwan_refuse_unseen_announcements(partners)
        counts = super()._liwan_subject_erase(partners)
        # No tracking: a tracked write would copy the old values into a new message.
        drafts.with_context(tracking_disable=True).write({name: False for name in DRAFT_PERSONAL_FIELDS})
        subject = self._liwan_finance_subject(partners)
        counts = {**counts, **{key: len(records) for key, records in subject.items()}}
        subject[ANNOUNCEMENT_KEY].unlink()
        return counts


class LiwanFinancePrivacyService(models.AbstractModel):
    _inherit = 'liwan.customers.privacy.service'

    @api.model
    def _liwan_visible_count(self, model_name, domain):
        """A finance record the hooks do not list to the caller is not visible to them, so the item is incomplete."""
        reach = self.env['liwan.customers.privacy.hooks']._liwan_finance_reach(model_name, domain)
        return super()._liwan_visible_count(model_name, reach)

    @api.model
    def _liwan_lock(self, customer):
        """Hold every party of the erase and not only the customer: a paid-invoice announcement of any of them then waits
        for the erase, or the erase answers 409 ``conflict`` while a payment that refers to one of them is running. Before
        any write, so that the lock is the exclusive one that a new reference to the row conflicts with."""
        super()._liwan_lock(self.env['liwan.customers.privacy.hooks']._liwan_subject_partners(customer))
