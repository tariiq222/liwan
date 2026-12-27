# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextvars import ContextVar

from odoo import api, models
from odoo.exceptions import AccessError

from .sale_order import CONFIRMED, FINANCE_FEATURE, SALES_FEATURE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.approval_control import lock
from odoo.addons.liwan_finance.models.credit_limit import (
    CREDIT_LIMIT_WARNING,
    confirmation_blocked,
    is_credit_limit_blocking,
    prepare_confirm_credit_check,
    prepare_deliver_credit_check,
)
from odoo.addons.liwan_sales.models.sale_order import (
    ConfirmationHeld,
    record_confirm_warning,
)

BLOCKED_MSG = 'Order cannot be confirmed because the customer credit limit would be exceeded.'
DELIVERY_HELD_MSG = 'The order cannot be delivered because the customer is above the credit limit.'
_CONFIRMING = ContextVar('liwan_sales_finance_confirming', default=None)


def _checked_confirm_active(orders):
    active = _CONFIRMING.get()
    return bool(active and active[0] is orders.env.cr and set(orders.ids) <= active[1])


class SaleOrderCreditLimit(models.Model):
    _inherit = 'sale.order'

    def _liwan_credit_bridge_active(self):
        entitlement = self.env['liwan.entitlement.service']
        return bool(entitlement._liwan_feature_included(SALES_FEATURE) and entitlement._liwan_feature_included(FINANCE_FEATURE))

    def _liwan_delivery_hold(self):
        """Hold the delivery of a confirmed order whose customer is above the limit without it, in block mode only."""
        super()._liwan_delivery_hold()
        if self._liwan_credit_bridge_active() and prepare_deliver_credit_check(self) == 'block':
            code = 'credit_limit_hold'
            raise LiwanAccessRule(code, DELIVERY_HELD_MSG, status=422)

    def _liwan_confirmation_held(self):
        """Also when the credit limit would refuse the confirmation. An online order that asks to be paid whole is exempt then."""
        whole = self._liwan_open_online() and self.currency_id.compare_amounts(self._get_prepayment_required_amount(), self.amount_total) >= 0
        return super()._liwan_confirmation_held() or (not whole and self._liwan_credit_bridge_active() and confirmation_blocked(self))

    def _liwan_open_online(self):
        """Whether this is an open online order with a total to pay: the kind that its own payment may exempt."""
        return bool(
            not self.liwan_staff_document and self.liwan_payment_deadline and self.require_payment
            and self.state in ('draft', 'sent') and self.currency_id.compare_amounts(self.amount_total, 0.0) > 0,
        )

    def _liwan_exempt_paid(self):
        """True iff this non-staff online order is fully collected in the same currency via verified captures."""
        self.ensure_one()
        if not self.env.su or not self._liwan_open_online():
            return False
        self.env.flush_all()
        lock(self)
        lock(self.order_line)
        lock(self.transaction_ids)
        lock(self.transaction_ids.child_transaction_ids)
        if not self._liwan_open_online():
            return False
        registered = set(self.env['liwan.payments.provider.registry']._liwan_provider_map())
        payments = self.transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation != 'refund')
        if not payments or self.transaction_ids.filtered(
            lambda tx: tx.state == 'done' and tx.operation == 'refund' and tx.source_transaction_id not in payments,
        ):
            return False
        seen = set()
        for tx in payments:
            identity = (tx.provider_id.id, tx.provider_reference)
            if (
                self.currency_id.compare_amounts(tx.amount, 0.0) <= 0 or tx.operation != 'online_redirect'
                or tx.provider_code not in registered or not tx.provider_reference or identity in seen
                or tx.sale_order_ids != self or tx.company_id != self.company_id
                # The order is confirmed before the payment is recorded, or by a later run after it: both count.
                or not (tx.partner_id == self.partner_id or tx._liwan_will_be_booked_on(self.partner_id)
                        or tx.payment_id._liwan_records_money_of(tx, self.partner_id))
                or tx.currency_id != self.currency_id or tx.source_transaction_id or (tx.invoice_ids - self.invoice_ids)
            ):
                return False
            seen.add(identity)
            if any(child.operation != 'refund' for child in tx.child_transaction_ids):
                return False
            for refund in tx.child_transaction_ids.filtered(lambda c: c.state == 'done'):
                if (
                    self.currency_id.compare_amounts(refund.amount, 0.0) >= 0 or refund.source_transaction_id != tx
                    or refund.company_id != self.company_id or refund.currency_id != self.currency_id
                    or (refund.sale_order_ids - self)
                ):
                    return False
        return self.currency_id.compare_amounts(self._liwan_net_received(), self.amount_total) >= 0

    def _liwan_scoped_sale_company_ids(self, operation):
        if self.env.su or self.env.user.has_group('base.group_system'):
            return None
        return set(self.env['liwan.access.service']._liwan_model_company_ids('sale.order', operation))

    @api.model_create_multi
    def create(self, vals_list):
        if vals_list and self._liwan_credit_bridge_active():
            default_state = self.env.context.get('default_state')
            confirmed = [vals for vals in vals_list if vals.get('state', default_state) == CONFIRMED]
            if confirmed:
                self.browse().check_access('create')
                default_company_id = self.default_get(['company_id']).get('company_id') or self.env.company.id
                scoped_ids = self._liwan_scoped_sale_company_ids('create')
                companies = [self.env['res.company'].browse(vals.get('company_id') or default_company_id) for vals in confirmed]
                if not self.env.su and any(
                    not company or company not in self.env.companies
                    or (scoped_ids is not None and company.id not in scoped_ids)
                    for company in companies
                ):
                    raise AccessError(self.env._('Access denied for company.'))
                for company in companies:
                    if company.exists() and is_credit_limit_blocking(company):
                        raise ConfirmationHeld(CREDIT_LIMIT_WARNING, BLOCKED_MSG)
        return super().create(vals_list)

    def write(self, vals):
        if self and vals.get('state') == CONFIRMED and self._liwan_credit_bridge_active() and not _checked_confirm_active(self):
            self.check_access('write')
            target_company = self.env['res.company'].browse(vals['company_id']) if vals.get('company_id') else self.env['res.company']
            scoped_ids = self._liwan_scoped_sale_company_ids('write') if target_company else None
            if not self.env.su and (
                ((self.company_id | target_company) - self.env.companies)
                or (scoped_ids is not None and target_company.id not in scoped_ids)
            ):
                raise AccessError(self.env._('Access denied for company.'))
            for order in self.filtered(lambda o: o.state != CONFIRMED):
                company = target_company or order.company_id
                if company.exists() and is_credit_limit_blocking(company):
                    raise ConfirmationHeld(CREDIT_LIMIT_WARNING, BLOCKED_MSG)
        return super().write(vals)

    def action_confirm(self):
        if not self or not self._liwan_credit_bridge_active():
            return super().action_confirm()
        self.check_access('write')
        if not self.env.su and (self.company_id - self.env.companies):
            raise AccessError(self.env._('Access denied for company.'))
        if not self.filtered(lambda o: o.state in ('draft', 'sent')):
            return super().action_confirm()
        defer_mail = len(self) > 1 and bool(self.env.context.get('send_email'))
        with self.env.cr.savepoint():
            result = True
            for order in self.sorted('id'):
                verdict, touch_fence = ('allow', None)
                if order.state in ('draft', 'sent') and not order._liwan_exempt_paid():
                    verdict, touch_fence = prepare_confirm_credit_check(order)
                    if verdict == 'block':
                        raise ConfirmationHeld(CREDIT_LIMIT_WARNING, BLOCKED_MSG)
                token = _CONFIRMING.set((self.env.cr, frozenset((order.id,))))
                try:
                    target = order.with_context(send_email=False) if defer_mail else order
                    result = super(SaleOrderCreditLimit, target).action_confirm()
                finally:
                    _CONFIRMING.reset(token)
                if touch_fence:
                    touch_fence()
                if verdict == 'warn' and order.state == CONFIRMED:
                    record_confirm_warning(order, CREDIT_LIMIT_WARNING)
                self.env.flush_all()
            if defer_mail:
                self._send_order_confirmation_mail()
            return result
