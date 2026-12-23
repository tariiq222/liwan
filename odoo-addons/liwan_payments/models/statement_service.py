# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import secrets

from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import MissingError, UserError
from odoo.fields import Domain
from odoo.tools import consteq

from .statement import SECRET_PURPOSE
from odoo.addons.liwan_core.models import secret_box

_logger = logging.getLogger(__name__)

STATEMENT_PATH = '/pay/statement/%s?access_token=%s'
TOKEN_BYTES = 32
MAX_TOKEN_LENGTH = 128
# The widest id a PostgreSQL ``integer`` column holds: a larger one names no record.
MAX_RECORD_ID = 2 ** 31 - 1
# The budgets of one link a minute on the shared public counter: every request, and the ones that reach a gateway.
STATEMENT_SCOPE = 'payments.statement'
STATEMENT_LIMIT = 120
GATEWAY_SCOPE = 'payments.statement_gateway'
GATEWAY_LIMIT = 10
OPEN_PAYMENT_STATES = ('not_paid', 'partial')
RECEIVED_PAYMENT_STATES = ('in_process', 'paid')


class StatementOff(UserError):
    """The company switched the statement portal off: no link is issued."""


class StatementConflict(UserError):
    """Another request issued the statement link of this customer at the same moment."""


class LiwanPaymentsStatementService(models.AbstractModel):
    """The statement portal: a customer's own link, and what its holder sees.

    ``_liwan_statement_open`` is the public entry: it checks the link and returns its row elevated. Everything the holder
    sees is then read in that row's own environment, through the domains below, so a route never names a record outside
    them. Issuing, rotating and revoking run in the caller's environment and the caller authorizes them, as for the charge
    service; ``company`` may be a branch, a link always belongs to its root company.
    """

    _inherit = 'liwan.payments.service'

    # ---- the link, for staff and other services ----

    @api.model
    def _liwan_statement_of(self, partner, company):
        """The statement link of ``partner`` in the root company of ``company``, or an empty recordset."""
        return self.env['liwan.payments.statement'].search([
            ('partner_id', '=', partner.id), ('company_id', '=', company.root_id.id),
        ])

    @api.model
    def _liwan_statement_issue(self, partner, company):
        """The statement link of ``partner``, created when it has none.

        :raise StatementOff: when the company switched the portal off.
        :raise StatementConflict: when another request created it at the same moment.
        """
        self._liwan_statement_require_on(company)
        statement = self._liwan_statement_of(partner, company)
        if statement:
            return statement
        try:
            with self.env.cr.savepoint():
                return self.env['liwan.payments.statement'].create({
                    'partner_id': partner.id, 'company_id': company.root_id.id, **self._liwan_statement_new_token(),
                })
        except UniqueViolation as error:
            raise StatementConflict(self.env._("The statement link of this customer was issued just now.")) from error

    @api.model
    def _liwan_statement_rotate(self, partner, company):
        """Replace the token of the customer's link, so the old link stops at once; a first link when it has none.

        :raise StatementOff, StatementConflict: as ``_liwan_statement_issue``.
        """
        self._liwan_statement_require_on(company)
        statement = self._liwan_statement_of(partner, company)
        if not statement:
            return self._liwan_statement_issue(partner, company)
        statement.write(self._liwan_statement_new_token())
        return statement

    @api.model
    def _liwan_statement_revoke(self, partner, company):
        """Delete the customer's link, so it stops at once; a customer without one stays as it is."""
        self._liwan_statement_of(partner, company).unlink()

    @api.model
    def _liwan_statement_path(self, statement):
        """The portal path of a link, with its token: a path, not a URL, like ``_liwan_payment_path``."""
        return STATEMENT_PATH % (statement.id, secret_box.decrypt(self.env, SECRET_PURPOSE, statement.token_enc))

    @api.model
    def _liwan_statement_new_token(self):
        token = secrets.token_urlsafe(TOKEN_BYTES)
        return {'token_enc': secret_box.encrypt(self.env, SECRET_PURPOSE, token), 'issued_at': fields.Datetime.now()}

    @api.model
    def _liwan_statement_require_on(self, company):
        if not self.env['liwan.payments.settings']._liwan_statement_options(company)['statement_portal']:
            raise StatementOff(self.env._("The statement portal is switched off in the payments settings."))

    # ---- the holder of a link ----

    @api.model
    def _liwan_statement_open(self, statement_id, token):
        """The statement whose link the caller holds, elevated and in its company.

        :raise MissingError: the same for an unknown id, a wrong or malformed token, a customer that became a contact of
            another one and a portal the company switched off, so a refusal tells nothing.
        """
        missing = MissingError(self.env._("Record does not exist"))
        # ``isascii``: the constant-time comparison raises on any other string.
        if not (isinstance(token, str) and 0 < len(token) <= MAX_TOKEN_LENGTH and token.isascii()):
            raise missing
        if not 0 < statement_id <= MAX_RECORD_ID:
            raise missing
        # The visitor has no session: the statement, invoice, payment and card models are closed to the public user.
        statement = self.env['liwan.payments.statement'].sudo().search([('id', '=', statement_id)])
        if not statement or not self._liwan_statement_holds(statement, token):
            raise missing
        partner, company = statement.partner_id, statement.company_id
        options = self.env['liwan.payments.settings']._liwan_statement_options(company)
        if partner != partner.commercial_partner_id or not options['statement_portal']:
            raise missing
        return statement.with_company(company)

    @api.model
    def _liwan_statement_holds(self, statement, token):
        """Whether ``token`` is the statement's; a stored token that cannot be decrypted matches nothing."""
        try:
            stored = secret_box.decrypt(statement.env, SECRET_PURPOSE, statement.token_enc)
        except UserError as error:
            _logger.warning('The token of statement %s cannot be read: %s', statement.id, type(error).__name__)
            return False
        return consteq(stored, token)

    @api.model
    def _liwan_statement_count(self, statement, gateway=False):
        """Count one request of a verified link against its budgets; whether it is within all of them.

        Counted on a cursor of its own, so a request that is refused later and rolls back still counts.

        :param gateway: whether the request may reach a payment gateway, which has a smaller budget too.
        """
        budgets = {STATEMENT_SCOPE: STATEMENT_LIMIT, **({GATEWAY_SCOPE: GATEWAY_LIMIT} if gateway else {})}
        with self._liwan_charge_env() as env:
            counter = env['liwan.api.public.limit']
            counts = {scope: counter._liwan_count_read(scope, statement.id) for scope in budgets}
        return all(counts[scope] <= limit for scope, limit in budgets.items())

    @api.model
    def _liwan_statement_booked_domain(self, statement):
        """The entries whose receivable journal items are booked on the customer: the one rule of whose a row is.

        The items decide, not the entry's own ``commercial_partner_id``: when a customer becomes a contact of another one,
        Odoo re-books every item but leaves that field on the entries of the customer's own contacts.
        """
        return Domain('line_ids', 'any', [
            ('account_id.account_type', '=', 'asset_receivable'),
            ('partner_id.commercial_partner_id', '=', statement.partner_id.id),
        ])

    @api.model
    def _liwan_statement_invoice_domain(self, statement):
        """The posted invoices booked on the customer in the company and its branches."""
        return self._liwan_statement_booked_domain(statement) & Domain([
            ('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
            ('company_id', 'child_of', statement.company_id.id),
        ])

    @api.model
    def _liwan_statement_open_domain(self, statement):
        """The invoices of ``_liwan_statement_invoice_domain`` that still ask for money."""
        return self._liwan_statement_invoice_domain(statement) & Domain([
            ('payment_state', 'in', OPEN_PAYMENT_STATES), ('amount_residual', '>', 0),
        ])

    @api.model
    def _liwan_statement_invoices(self, statement, only_open, limit, offset):
        """One page of the customer's invoices and how many there are: the open ones by due date, else newest first."""
        Invoice = statement.env['account.move']
        if only_open:
            domain, order = self._liwan_statement_open_domain(statement), 'invoice_date_due, id'
        else:
            domain, order = self._liwan_statement_invoice_domain(statement), 'invoice_date desc, id desc'
        return Invoice.search(domain, order=order, limit=limit, offset=offset), Invoice.search_count(domain)

    @api.model
    def _liwan_statement_invoice(self, statement, invoice_id):
        """The customer's invoice ``invoice_id``; any other one is the not-found of a missing record."""
        invoice = statement.env['account.move']
        if 0 < invoice_id <= MAX_RECORD_ID:
            invoice = invoice.search(self._liwan_statement_invoice_domain(statement) & Domain('id', '=', invoice_id))
        if not invoice:
            raise MissingError(self.env._("Record does not exist"))
        return invoice

    @api.model
    def _liwan_statement_balances(self, statement):
        """What the customer owes, ``[(currency, amount)]`` over its open invoices, one entry per currency."""
        return statement.env['account.move']._read_group(
            self._liwan_statement_open_domain(statement), ['currency_id'], ['amount_residual:sum'], order='currency_id',
        )

    @api.model
    def _liwan_statement_payment_domain(self, statement):
        """The received or refunded payments booked on the customer in the company and its branches.

        One that names a document booked on another customer, or is matched with another customer's journal item, is on
        nobody's statement: the facts disagree, and its amount may be the other customer's money.
        """
        booked = self._liwan_statement_booked_domain(statement)
        others = ('partner_id.commercial_partner_id', '!=', statement.partner_id.id)
        settles_others = Domain('account_id.account_type', '=', 'asset_receivable') & (
            Domain('matched_debit_ids', 'any', [('debit_move_id', 'any', [others])])
            | Domain('matched_credit_ids', 'any', [('credit_move_id', 'any', [others])])
        )
        return Domain('move_id', 'any', booked & Domain('line_ids', 'not any', settles_others)) & Domain([
            ('invoice_ids', 'not any', ~booked),
            ('partner_type', '=', 'customer'), ('state', 'in', RECEIVED_PAYMENT_STATES),
            ('company_id', 'child_of', statement.company_id.id),
        ])

    @api.model
    def _liwan_statement_payments(self, statement, limit, offset):
        """One page of the customer's payments and refunds, newest first, and how many there are."""
        Payment = statement.env['account.payment']
        domain = self._liwan_statement_payment_domain(statement)
        return Payment.search(domain, order='date desc, id desc', limit=limit, offset=offset), Payment.search_count(domain)

    @api.model
    def _liwan_statement_paid_invoices(self, statement, payments):
        """The customer's own invoices among those ``payments`` paid; an invoice of anyone else is left out."""
        return (payments.invoice_ids | payments.reconciled_invoice_ids).filtered_domain(
            self._liwan_statement_invoice_domain(statement),
        )

    @api.model
    def _liwan_statement_cards(self, statement):
        """The customer's saved cards in the root company, newest first."""
        return self._liwan_cards_for(statement.partner_id, statement.company_id)

    @api.model
    def _liwan_statement_card(self, statement, card_id):
        """The saved card ``card_id`` of the customer; any other one is the not-found of a missing record."""
        card = self._liwan_statement_cards(statement).filtered(lambda card: card.id == card_id)
        if not card:
            raise MissingError(self.env._("Record does not exist"))
        return card

    @api.model
    def _liwan_statement_card_provider(self, statement):
        """The root company's gateway a new card is saved at, or an empty recordset when customers may save none."""
        if not self.env['liwan.payments.settings']._liwan_statement_options(statement.company_id)['statement_cards']:
            return statement.env['payment.provider']
        providers = self.env['liwan.payments.card.setup']._liwan_providers(statement)
        return providers.filtered('moyasar_publishable_key')[:1]
