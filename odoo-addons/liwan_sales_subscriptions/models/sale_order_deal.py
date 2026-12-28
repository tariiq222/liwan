# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The deal of a quotation with subscription terms: its agreed prices, the check that it can open, the subscription its
confirmation opens and the payments that prepay it."""
from contextlib import contextmanager

from odoo import models
from odoo.exceptions import LockError, UserError
from odoo.tools import float_round

from .sale_order import ADMIN_FIELDS, WORKSPACE_FIELDS
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_sales.models.sale_order import QUOTATION_STATES, ConfirmationHeld
from odoo.addons.liwan_subscriptions.models.access_service import MANAGE
from odoo.addons.liwan_subscriptions.models.errors import invalid

FEATURE = 'subscriptions.enabled'


def refuse_first(*rules):
    """422 ``invalid`` for the first of the ``(broken, reason, message)`` rules that is broken: ``details.reason`` says why the
    quotation cannot open its subscription."""
    for broken, reason, message in rules:
        if broken:
            invalid(None, message, reason)


@contextmanager
def refused_as(reason, message=None):
    """A refusal of a service called in the block, restated as ours: its reason when it gives one, else ``reason``; ``message`` when given."""
    try:
        yield
    except LiwanAccessRule as error:
        invalid(None, message or error.message, (error.details or {}).get('reason') or reason)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _liwan_public_subscription_terms(self):
        """Agreed billing terms, retained like the PDF even when Subscriptions is closed."""
        self.ensure_one()
        if self.liwan_subscription_cycle and not self.liwan_founding_ends_on:
            invalid('founding_ends_on', 'the first billing day is missing: save the subscription terms again', 'founding_ends_on_missing')
        return {'cycle': self.liwan_subscription_cycle, 'founding_ends_on': self.liwan_founding_ends_on.isoformat()} if self.liwan_subscription_cycle else None

    def _liwan_subscription_lines(self):
        """The product lines the subscription takes: no section, note, down payment or line of quantity zero."""
        self.ensure_one()
        return self._liwan_lines().filtered(lambda line: not line.display_type and line.product_uom_qty)

    def _liwan_subscription_prices(self):
        """``{line: price of one unit for one cycle}``, tax exclusive, from what each line charges after its discount.

        Each is rounded down, then lowered one currency step at a time until one cycle's invoice is within the order's total:
        a customer who paid all of it in advance is never left owing a rounding difference.
        """
        self.ensure_one()
        currency = self.currency_id
        lines = self._liwan_subscription_lines()
        step = currency.rounding
        prices = {
            line: float_round(line.price_subtotal / line.product_uom_qty, precision_rounding=step, rounding_method='DOWN')
            for line in lines
        }
        while currency.compare_amounts(self._liwan_cycle_total(prices), self.amount_total) > 0:
            priced = lines.filtered(lambda line: currency.compare_amounts(prices[line], 0.0) > 0)
            if not priced:
                break
            lowered = min(priced, key=lambda line: line.product_uom_qty)
            prices[lowered] = currency.round(prices[lowered] - step)
        return prices

    def _liwan_cycle_total(self, prices):
        """The total of one cycle's invoice at ``prices``, in the ``total_excluded`` mode a subscription invoice uses."""
        AccountTax = self.env['account.tax']
        base_lines = [
            line._prepare_base_line_for_taxes_computation(price_unit=price, discount=0.0, special_mode='total_excluded')
            for line, price in prices.items()
        ]
        AccountTax._add_tax_details_in_base_lines(base_lines, self.company_id)
        AccountTax._round_base_lines_tax_details(base_lines, self.company_id)
        return AccountTax._get_tax_totals_summary(base_lines, self.currency_id, self.company_id)['total_amount_currency']

    def _liwan_env_of(self, user):
        """The environment of ``user`` working in the company of this order alone, with no elevation left on."""
        return self.with_user(user).with_context(allowed_company_ids=self.company_id.ids).env

    def _liwan_manages_subscriptions(self, user):
        """Whether ``user`` holds ``subscriptions.manage`` in the company of this order now. The system user holds every
        capability and is nobody: a payment recorded by a cron opens nothing in its name."""
        access = self.env['liwan.access.service'].with_company(self.company_id)
        return bool(user) and not user._is_superuser() and access._liwan_has_capability(user, MANAGE, company=self.company_id)

    def _liwan_check_subscription(self, user, needs_lines=True):
        """422 ``invalid`` with ``details.reason`` unless this quotation can open its subscription in the name of ``user``
        now. Writes nothing. Without ``needs_lines`` a quotation that has no product line yet is judged on the rest."""
        self._liwan_public_subscription_terms()
        company = self.company_id
        closed = not self.env['liwan.entitlement.service']._liwan_feature_write(FEATURE)
        refuse_first(
            (closed, 'subscriptions_closed', 'Subscriptions is not open for changes in this plan'),
            (self.currency_id != company.currency_id, 'currency', 'a subscription is sold in the currency of the company'),
            (not all(self[name] for name in ADMIN_FIELDS), 'administrator_missing', 'the workspace administrator is missing: save the terms again'),
            (not self._liwan_manages_subscriptions(user), 'seller_not_allowed', 'the salesperson of this quotation cannot manage subscriptions in this company'),
        )
        env = self._liwan_env_of(user)
        Subscription = env['liwan.subscription']
        with refused_as('administrator_missing', 'the login of the workspace administrator is not an email address of at most 100 characters: save the terms again'):
            Subscription._liwan_clean_workspace_terms(self._liwan_workspace_terms())
        with refused_as('seller_not_allowed'):
            Subscription._liwan_seller(self.user_id.id, company)
        with refused_as('customer_unavailable'):
            customer = env['liwan.sales.service']._liwan_customer(self.partner_id.commercial_partner_id.id, company)
        if env['liwan.subscriptions.settings']._liwan_current().one_live_per_customer and Subscription.search_count(
            [('partner_id', '=', customer.id), ('status', '!=', 'ended')],
        ):
            invalid(None, 'this customer already has a live subscription', 'customer_has_live_subscription')
        if needs_lines or self._liwan_subscription_lines():
            self._liwan_check_subscription_lines(Subscription, customer)

    def _liwan_check_subscription_lines(self, Subscription, customer):
        lines = self._liwan_subscription_lines()
        refuse_first(
            (not lines, 'no_product_line', 'a subscription has at least one product line'),
            (any(not line.product_uom_qty.is_integer() for line in lines), 'quantity_not_whole', 'a subscription is sold in whole quantities'),
            (any(line.liwan_subscription_price < 0 for line in lines), 'price_negative', 'a subscription has no negative price'),
            (len(lines.product_id.product_tmpl_id) != len(lines), 'product_repeated', 'a product appears once in a subscription'),
        )
        with refused_as('product_unavailable'):
            resolved = Subscription._liwan_line_values(self._liwan_subscription_specs(), customer, self.company_id)
        if [variant.id for variant, _values in resolved] != lines.product_id.ids:
            invalid(None, 'a line sells a variant that Subscriptions does not', 'product_unavailable')

    def _liwan_workspace_terms(self):
        return {name.removeprefix('liwan_subscription_'): self[name] for name in WORKSPACE_FIELDS}

    def _liwan_subscription_specs(self):
        """The lines as ``liwan.subscription._liwan_create_subscription`` takes them, at the agreed prices."""
        return [{
            'product_id': line.product_id.product_tmpl_id.id, 'quantity': int(line.product_uom_qty),
            'unit_price': line.liwan_subscription_price,
        } for line in self._liwan_subscription_lines()]

    def _liwan_require_openable(self):
        """Refuse terms that could not open a subscription in the salesperson's name on acceptance or payment."""
        self.ensure_one()
        if self._liwan_public_subscription_terms() and self.state in QUOTATION_STATES:
            self._liwan_check_subscription(self.user_id)

    def _liwan_subscription_problem(self):
        """``{reason, message}`` why this quotation could not open its subscription now, or None."""
        try:
            self._liwan_require_openable()
        except LiwanAccessRule as error:
            return {'reason': error.details['reason'], 'message': error.message}
        return None

    def _liwan_confirmation_held(self):
        """Also while its subscription could not open: no payment of it is offered then."""
        return super()._liwan_confirmation_held() or bool(self._liwan_subscription_problem())

    def _liwan_open_subscription(self):
        """Open the subscription of this order, just confirmed in the same transaction; nothing when it has one. The person
        who confirms creates it when they hold ``subscriptions.manage``, else the salesperson. A refusal is a ``ConfirmationHeld``:
        the confirmation is undone and the acceptance or payment stays recorded. A lost lock is not a refusal: it is retried."""
        self.ensure_one()
        if self.liwan_subscription_id:
            return
        user = self.env.user if self._liwan_manages_subscriptions(self.env.user) else self.user_id
        try:
            self._liwan_check_subscription(user)
            Subscription = self._liwan_env_of(user)['liwan.subscription']
            subscription = Subscription._liwan_create_subscription({
                'customer_id': self.partner_id.commercial_partner_id.id, 'lines': self._liwan_subscription_specs(),
                'cycle': self.liwan_subscription_cycle,
                # An agreed day that passed before the confirmation is today.
                'founding_ends_on': max(self.liwan_founding_ends_on, Subscription._liwan_today(self.company_id)),
                'user_id': self.user_id.id, **self._liwan_workspace_terms(),
            })
        except LockError:
            raise
        except UserError as error:
            held = ConfirmationHeld('subscription_not_opened', getattr(error, 'message', str(error)))
            held.details = {'reason': (getattr(error, 'details', None) or {}).get('reason') or 'refused'}
            raise held from error
        # Subscriptions holds the administrator and the address from now on; the cycle and the day stay as what the customer signed.
        self.write({'liwan_subscription_id': subscription.id, **dict.fromkeys(WORKSPACE_FIELDS, False)})
        self._liwan_prepay_subscription()

    def _liwan_prepay_subscription(self):
        """Hand this order's recorded payments, even a cancelled order's, to its subscription, once each. It is locked before they
        are written, so an invoice posting and a hand-over never miss each other: the later one fails serialization and reruns."""
        self.ensure_one()
        if not self.liwan_subscription_id:
            return
        # Sales elevates this read (``_liwan_own_payments``): whoever confirms holds no right on payments. All below stays in it.
        received = self._liwan_own_payments(('done',)).filtered(
            lambda tx: tx.payment_id.state in ('in_process', 'paid') and not tx.payment_id.liwan_subscription_id,
        )
        if not received:
            return
        subscription = self.liwan_subscription_id.with_env(received.env)._liwan_lock()
        # Earlier refunds take back their money first, so only the money kept prepays; what a credit note still needs stays open.
        order, service = self.with_env(received.env), self.env['liwan.payments.service']
        for refund in order._liwan_recorded_refunds():
            service._liwan_return_payments(order, refund, service._liwan_refund_to_credit(order, refund))
        received.payment_id.write({'liwan_subscription_id': subscription.id})
        subscription._liwan_receive_payment()
