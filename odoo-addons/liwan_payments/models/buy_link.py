# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import json
import math
import secrets
from datetime import timedelta

from odoo import Command, api, fields, models
from odoo.exceptions import (
    AccessError,
    LockError,
    MissingError,
    UserError,
    ValidationError,
)
from odoo.tools import consteq

from .access_service import LINKS_MANAGE, SETTINGS_MANAGE
from .buy_product_policy import public_product
from .order_service import OPEN_STATES
from .payment_provider import test_checkout_allowed
from odoo.addons.liwan_api.controllers.common import ApiError

MAX_QUANTITY = 1_000_000
QUOTE_TTL = timedelta(minutes=10)
# ``details.reason`` a buyer's page reads of a link that sells nothing now.
LINK_UNAVAILABLE = 'buy_link_unavailable'


def token_digest(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()


def valid_token(token):
    return isinstance(token, str) and 20 <= len(token) <= 128 and token.isascii()


class BuyLinkConflict(UserError):
    def __init__(self, message, reason='conflict'):
        super().__init__(message)
        self.reason = reason


class SellerNotReady(ValidationError):
    """The tenant is not set up to take the payment of a link. Its text tells staff what to set up, so no public route answers it."""


class LiwanOSPaymentsBuyLink(models.Model):
    """A seller-issued, company-scoped invitation to buy one server-priced service.

    There are deliberately no ACLs: private methods authorize the seller or the
    constant-time bearer token before entering this model's elevated environment.
    """
    _name = 'liwan.payments.buy.link'
    _description = 'LiwanOS product buy link'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, ondelete='cascade', index=True)
    partner_id = fields.Many2one('res.partner', ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, ondelete='restrict')
    product_code = fields.Char(copy=False)
    token_digest = fields.Char(required=True, copy=False, index=True)
    expires_at = fields.Datetime(required=True)
    min_quantity = fields.Integer(required=True)
    max_quantity = fields.Integer(required=True)
    revoked_at = fields.Datetime(copy=False)
    purchase_revision = fields.Integer(default=0, copy=False)

    _token_unique = models.Constraint('UNIQUE(token_digest)', 'A buy link token must be unique.')
    _quantity_bounds = models.Constraint(
        'CHECK(min_quantity > 0 AND max_quantity >= min_quantity AND max_quantity <= 1000000)',
        'Invalid buy link quantity bounds.',
    )

    @api.model
    def _liwan_require_buy_links(self):
        entitlement = self.env['liwan.entitlement.service']
        entitlement.require('payments.enabled')
        entitlement.require('payments.buy_links')

    @api.model
    def _liwan_merchant(self):
        self._liwan_require_buy_links()
        access = self.env['liwan.access.service']
        company = self.env.company
        if company not in self.env.user.company_ids or access._liwan_is_vendor_support(self.env.user) or not all(
            access._liwan_has_capability(self.env.user, key, company=company)
            for key in (LINKS_MANAGE, SETTINGS_MANAGE)
        ):
            raise AccessError(self.env._('forbidden'))
        # Staff have no model ACL: only the two company capabilities above authorize this entry.
        return self.sudo().with_company(company)

    @api.model
    def _liwan_issue_buy_link(self, product, partner, minimum, maximum, expires_at):
        links = self._liwan_merchant()
        if not isinstance(minimum, int) or isinstance(minimum, bool) or not isinstance(maximum, int) or isinstance(maximum, bool):
            raise ValidationError(self.env._('Invalid buy link quantity bounds.'))
        if not 0 < minimum <= maximum <= MAX_QUANTITY or expires_at <= fields.Datetime.now():
            raise ValidationError(self.env._('Invalid buy link quantity bounds or expiry.'))
        # Re-resolve through owning hooks in this actor's ordinary environment.
        # An internal caller cannot smuggle an elevated product/customer record.
        service = self.env['liwan.payments.service']
        product = service._liwan_buy_product(product.product_tmpl_id.id)
        if partner:
            partner = service._liwan_buy_customer(partner.id)
        product.check_access('read')
        if partner:
            partner.check_access('read')
        link = links.new({
            'company_id': self.env.company.id, 'product_id': product.id, 'partner_id': partner.id,
            'product_code': product.default_code, 'min_quantity': minimum, 'max_quantity': maximum,
            'expires_at': expires_at,
        })
        link._liwan_eligible()
        token = secrets.token_urlsafe(32)
        values = {
            'company_id': self.env.company.id, 'product_id': product.id, 'partner_id': partner.id,
            'product_code': product.default_code, 'min_quantity': minimum, 'max_quantity': maximum,
            'expires_at': expires_at, 'token_digest': token_digest(token),
        }
        return links.create(values), '/pay/buy/' + token

    @api.model
    def _liwan_open(self, token, quote_token=None):
        missing = MissingError(self.env._('Record does not exist'))
        if not valid_token(token):
            raise missing
        digest = token_digest(token)
        # The anonymous visitor has no ACL. A digest lookup reveals no customer or product before token comparison.
        link = self.sudo().search([('token_digest', '=', digest)], limit=1)
        if not link or not consteq(link.token_digest, digest):
            raise missing
        link = link.with_company(link.company_id).with_context(allowed_company_ids=[link.company_id.id])
        link._liwan_require_active()
        link._liwan_eligible(quote=link._liwan_quote_of(quote_token))
        return link

    def _liwan_eligible(self, partner=None, quote=None):
        """Refuse what this link may not sell, to ``partner`` when the buyer is known. ``quote`` is the one being confirmed: once it
        has its order, confirming it again answers that order, paid or not, and neither makes one nor takes a payment, so nothing is
        asked about the tenant's setup."""
        self.ensure_one()
        product = self.product_id
        customer = partner or self.partner_id
        confirmed = quote and quote.order_id and customer in (quote.partner_id, self.env['res.partner'])
        if not confirmed:
            self._liwan_commercial_ready()
            if not self._liwan_existing_order(customer):
                self.env['liwan.payments.service']._liwan_require_order_invoicing(self.company_id, customer)
        if not self.env['liwan.payments.service']._liwan_buy_product_eligible(self.company_id, product) or product.default_code != self.product_code:
            raise self._liwan_unavailable()
        if not self.partner_id and not self._liwan_public_product(product):
            raise ValidationError(self.env._('This product requires a named customer.'))
        if customer and (not self._liwan_buyer_eligible(customer) or (self.partner_id and self.partner_id != customer)):
            raise ValidationError(self.env._('This customer is not available for purchase.'))

    @api.model
    def _liwan_unavailable(self):
        """The refusal of a link that sells nothing now, which tells a buyer no more than that. ``details.reason`` is for the buyer's
        page: nothing the buyer enters would change it."""
        return ApiError(422, 'invalid', self.env._('This product is not available for purchase.'), details={'reason': LINK_UNAVAILABLE})

    def _liwan_commercial_ready(self):
        company = self.company_id
        codes = tuple(self.env['liwan.payments.provider.registry']._liwan_provider_map())
        providers = self.env['payment.provider'].search([
            ('company_id', '=', company.id), ('code', 'in', codes), ('state', 'in', ['enabled', 'test']),
        ]).filtered(lambda provider: provider._liwan_takes_payments() and (provider.is_published or test_checkout_allowed()))
        invoices_when_paid = self.env['liwan.payments.settings']._liwan_invoices_when_paid()
        if not providers or (invoices_when_paid and not self.env['account.journal'].search_count([
            ('company_id', '=', company.id), ('type', '=', 'sale'),
        ], limit=1)):
            raise SellerNotReady(self.env._('Set up invoicing and a live payment gateway before issuing buy links.'))

    @api.model
    def _liwan_public_product(self, product):
        """Server-only extension point; operator classification never comes from the buyer."""
        return public_product(product.default_code)

    def _liwan_buyer_candidates(self, email_normalized):
        return self.env['liwan.payments.service']._liwan_buy_buyer_candidates(self.company_id, email_normalized)

    def _liwan_buyer_eligible(self, partner):
        return self.env['liwan.payments.service']._liwan_buy_buyer_eligible(self.company_id, partner)

    def _liwan_require_active(self):
        self.ensure_one()
        self._liwan_require_buy_links()
        if self.revoked_at or self.expires_at <= fields.Datetime.now() or not self.company_id.active:
            raise MissingError(self.env._('Record does not exist'))

    def _liwan_take(self):
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise BuyLinkConflict(self.env._('Another purchase is being processed.')) from error
        self.invalidate_recordset()
        # A real write fence makes a stale REPEATABLE READ request retry, even
        # when two buyers arrive with distinct proofs and quote tokens.
        self.purchase_revision += 1
        self._liwan_require_active()

    def _liwan_proof(self, buyer_token, quote=None):
        self.ensure_one()
        verification = self.env['liwan.payments.buy.verification']
        proof = verification._liwan_proof(self, buyer_token)
        try:
            proof.partner_id.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise BuyLinkConflict(self.env._('Another purchase is being processed.')) from error
        proof.partner_id.invalidate_recordset()
        # Customer erasure/archival and recipient changes serialize on the same party.
        proof = verification._liwan_proof(self, buyer_token)
        self._liwan_eligible(proof.partner_id, quote)
        return proof

    def _liwan_quantity(self, quantity):
        if isinstance(quantity, bool) or not isinstance(quantity, int) or not self.min_quantity <= quantity <= self.max_quantity:
            raise ValidationError(self.env._('The quantity is outside this link\'s limits.'))

    def _liwan_price_locks(self, partner):
        """Lock stock's pricing inputs before quoting/consuming; ORM locks only, no Odoo-table SQL."""
        product = self.product_id
        price = partner.with_company(self.company_id).property_product_pricelist
        records = (
            partner, product.product_tmpl_id, product, price,
            price._get_applicable_rules(product, fields.Datetime.now()), product.taxes_id,
            partner.property_account_position_id,
        )
        try:
            for record in records:
                record.lock_for_update(allow_referencing=True)
                record.invalidate_recordset()
        except LockError as error:
            raise BuyLinkConflict(self.env._('Pricing is being updated; try again.')) from error

    def _liwan_priced_order(self, partner, quantity):
        """Stock computes a NewId order and its line; no sale order is persisted by a quote.

        Odoo orm/models.py:new and sale/models/sale_order_line.py:_compute_price_unit
        explicitly support NewId records and the stock tax/pricelist computation.
        """
        return self.env['sale.order'].with_company(self.company_id).new({
            'company_id': self.company_id.id, 'partner_id': partner.id,
            'date_order': fields.Datetime.now(), 'require_payment': True, 'require_signature': False,
            'prepayment_percent': 1.0,
            'order_line': [Command.create({'product_id': self.product_id.id, 'product_uom_qty': quantity})],
        })

    @api.model
    def _liwan_terms(self, order):
        if not all(math.isfinite(amount) for amount in (order.amount_total, order.amount_untaxed, order.amount_tax)):
            raise ValidationError(self.env._('This product has no payable price.'))
        canonical = json.dumps({
            'partner': order.partner_id.id, 'company': order.company_id.id,
            'currency': order.currency_id.id, 'currency_name': order.currency_id.name,
            'currency_rounding': order.currency_id.rounding, 'pricelist': order.pricelist_id.id,
            'fiscal_position': order.fiscal_position_id.id,
            'total': order.amount_total, 'untaxed': order.amount_untaxed, 'tax': order.amount_tax,
            'lines': [{
                'product': line.product_id.id, 'quantity': line.product_uom_qty,
                'unit': line.price_unit, 'discount': line.discount, 'taxes': line.tax_ids.ids,
                'subtotal': line.price_subtotal, 'total': line.price_total,
            } for line in order.order_line],
        }, sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def _liwan_existing_order(self, partner):
        """The order this link opened for ``partner`` that may still be paid; for any buyer while ``partner`` is empty."""
        domain = [('link_id', 'in', self.ids), ('order_id', '!=', False)]
        if partner:
            domain.append(('partner_id', '=', partner.id))
        quotes = self.env['liwan.payments.buy.quote'].search(domain, order='id desc')
        return quotes.order_id.filtered(lambda order: order.state in OPEN_STATES and not order._liwan_past_deadline())[:1]

    def _liwan_quote(self, buyer_token, quantity):
        self._liwan_take()
        proof = self._liwan_proof(buyer_token)
        self._liwan_quantity(quantity)
        self._liwan_price_locks(proof.partner_id)
        self._liwan_eligible(proof.partner_id)
        existing = self._liwan_existing_order(proof.partner_id)
        if existing and existing.order_line.product_uom_qty != quantity:
            raise BuyLinkConflict(self.env._('Complete the existing order before changing quantity.'), 'order_open')
        order = existing or self._liwan_priced_order(proof.partner_id, quantity)
        if not math.isfinite(order.amount_total) or order.currency_id.compare_amounts(order.amount_total, 0.0) <= 0:
            raise ValidationError(self.env._('This product has no payable price.'))
        token = secrets.token_urlsafe(32)
        quote = self.env['liwan.payments.buy.quote'].create({
            'link_id': self.id, 'partner_id': proof.partner_id.id, 'token_digest': token_digest(token),
            'quantity': quantity, 'terms': self._liwan_terms(order),
            'expires_at': min(self.expires_at, fields.Datetime.now() + QUOTE_TTL),
            'order_id': existing.id,
        })
        return {
            'quote_token': token, 'quantity': quote.quantity, 'total': order.amount_total,
            'currency': order.currency_id.name, 'product_name': self.product_id.name,
        }

    def _liwan_check_order(self, order, partner, quantity, terms):
        order.lock_for_update(allow_referencing=True)
        order.invalidate_recordset()
        if order.state == 'cancel' or (order.state in OPEN_STATES and order._liwan_past_deadline()):
            raise BuyLinkConflict(self.env._('Confirm a fresh price before ordering.'), 'price_changed')
        lines = order.order_line.filtered(lambda line: not line.display_type)
        if order.company_id != self.company_id or order.partner_id != partner or len(lines) != 1 or lines.product_id != self.product_id or lines.product_uom_qty != quantity:
            raise BuyLinkConflict(self.env._('This order no longer matches the confirmed purchase.'))
        if not consteq(terms, self._liwan_terms(order)):
            raise BuyLinkConflict(self.env._('The price changed; confirm the new price.'), 'price_changed')

    def _liwan_quote_of(self, quote_token):
        """The quote of this link that ``quote_token`` names, or none."""
        quotes = self.env['liwan.payments.buy.quote']
        if not valid_token(quote_token):
            return quotes
        digest = token_digest(quote_token)
        quote = quotes.search([('link_id', '=', self.id), ('token_digest', '=', digest)], limit=1)
        return quote if quote and consteq(quote.token_digest, digest) else quotes

    def _liwan_order(self, buyer_token, quote_token, quantity):
        self._liwan_take()
        quote = self._liwan_quote_of(quote_token)
        proof = self._liwan_proof(buyer_token, quote)
        self._liwan_quantity(quantity)
        if not quote or quote.partner_id != proof.partner_id or quote.quantity != quantity:
            raise MissingError(self.env._('Record does not exist'))
        try:
            with self.env.cr.savepoint():
                return self._liwan_consume_quote(quote, proof, quantity)
        except BuyLinkConflict as error:
            if error.reason != 'price_changed':
                raise
            # Keep the burned confirmation even if prices later return to their old value.
            # The controller returns this outcome without raising through api_handler.
            quote.invalidated = True
            return error

    def _liwan_committed_terms(self, partner, quantity):
        # A new primary ORM cursor gives a fresh committed pricing snapshot independent of
        # this request's REPEATABLE READ snapshot (TestCursor may share its cursor).
        # This read is the acceptance decision point: subsequent changes follow
        # the frozen order; no company/global lock or stock mutation hook is needed.
        # readonly=True routes to a potentially lagging replica in Odoo; acquire
        # the primary and perform only ORM reads/in-memory computations here.
        with self.env.registry.cursor() as cursor:
            env = api.Environment(cursor, self.env.uid, {
                **self.env.context, 'allowed_company_ids': [self.company_id.id],
            }, su=self.env.su)
            link = env['liwan.payments.buy.link'].browse(self.id).exists()
            buyer = env['res.partner'].browse(partner.id).exists()
            if not link or not buyer:
                raise MissingError(self.env._('Record does not exist'))
            link._liwan_require_active()
            link._liwan_eligible(buyer)
            return link._liwan_terms(link._liwan_priced_order(buyer, quantity))

    def _liwan_consume_quote(self, quote, proof, quantity):
        if quote.invalidated:
            raise BuyLinkConflict(self.env._('Confirm a fresh price before ordering.'), 'price_changed')
        if quote.order_id:
            # A confirmed replay keeps its original order/invoice even after the quote's own expiry.
            self._liwan_check_order(quote.order_id, proof.partner_id, quantity, quote.terms)
            return {'path': quote.order_id.get_portal_url()}
        if quote.expires_at <= fields.Datetime.now():
            raise BuyLinkConflict(self.env._('Confirm a fresh price before ordering.'), 'price_changed')
        self._liwan_price_locks(proof.partner_id)
        self._liwan_eligible(proof.partner_id)
        existing = self._liwan_existing_order(proof.partner_id)
        if existing:
            if existing.order_line.product_uom_qty != quantity:
                raise BuyLinkConflict(self.env._('Complete the existing order before changing quantity.'), 'order_open')
            self._liwan_check_order(existing, proof.partner_id, quantity, quote.terms)
            quote.order_id = existing
            return {'path': existing.get_portal_url()}
        if not consteq(quote.terms, self._liwan_committed_terms(proof.partner_id, quantity)):
            raise BuyLinkConflict(self.env._('The price changed; confirm the new price.'), 'price_changed')
        priced = self._liwan_priced_order(proof.partner_id, quantity)
        if not consteq(quote.terms, self._liwan_terms(priced)):
            raise BuyLinkConflict(self.env._('The price changed; confirm the new price.'), 'price_changed')
        service = self.env['liwan.payments.service']
        order = service._liwan_new_order(self.company_id, proof.partner_id)
        service._liwan_add_line(order, self.product_id, quantity)
        if not consteq(quote.terms, self._liwan_terms(order)):
            raise BuyLinkConflict(self.env._('The price changed; confirm the new price.'), 'price_changed')
        # Existing service rejects missing invoicing, held orders, disabled/demo providers.
        path = service._liwan_payment_path(order)
        quote.order_id = order
        return {'path': path}


class LiwanOSPaymentsBuyQuote(models.Model):
    _name = 'liwan.payments.buy.quote'
    _description = 'LiwanOS confirmed buy-link price'
    _liwan_scope = 'company'

    link_id = fields.Many2one('liwan.payments.buy.link', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='link_id.company_id', store=True, index=True)
    partner_id = fields.Many2one('res.partner', required=True, ondelete='restrict')
    token_digest = fields.Char(required=True, copy=False, index=True)
    quantity = fields.Integer(required=True)
    terms = fields.Char(required=True)
    expires_at = fields.Datetime(required=True)
    invalidated = fields.Boolean(copy=False)
    order_id = fields.Many2one('sale.order', ondelete='restrict', copy=False, index=True)

    _token_unique = models.Constraint('UNIQUE(token_digest)', 'A buy quote token must be unique.')

    @api.model
    def _liwan_purge_expired(self):
        self.search([('order_id', '=', False), ('expires_at', '<=', fields.Datetime.now())], limit=1000).unlink()


class LiwanOSPaymentsBuyService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_buy_product_options(self, query, limit, offset):
        return self.env['product.template'].browse(), 0

    @api.model
    def _liwan_buy_product(self, product_template_id):
        raise MissingError(self.env._('Record does not exist'))

    @api.model
    def _liwan_buy_product_eligible(self, company, product):
        return False

    @api.model
    def _liwan_buy_customer_options(self, query, limit, offset):
        return self.env['res.partner'].browse(), 0

    @api.model
    def _liwan_buy_customer(self, partner_id):
        raise MissingError(self.env._('Record does not exist'))

    @api.model
    def _liwan_buy_buyer_candidates(self, company, email_normalized):
        return self.env['res.partner'].browse()

    @api.model
    def _liwan_buy_buyer_eligible(self, company, partner):
        return False
