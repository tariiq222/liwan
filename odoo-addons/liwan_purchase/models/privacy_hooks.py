# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    ACTION_RETAIN,
    refuse_incomplete,
)

OWNER = 'liwan_purchase'
ORDER_KEY = 'purchase_orders'
LINE_KEY = 'purchase_order_lines'
RECEIPT_KEY = 'purchase_receipts'
PRICE_KEY = 'purchase_vendor_prices'


def order_domain(partners):
    return ['|', ('partner_id', 'in', partners.ids), ('dest_address_id', 'in', partners.ids)]


def line_domain(partners):
    return [('partner_id', 'in', partners.ids)]


def receipt_domain(partners):
    """The transfers of a purchase order (its receipts) that name the party."""
    return [('partner_id', 'in', partners.ids), ('purchase_id', '!=', False)]


def price_domain(partners):
    return [('partner_id', 'in', partners.ids)]


class LiwanPurchasePrivacyHooks(models.AbstractModel):
    """What Purchasing holds about a vendor: purchase orders and their receipts, which are kept, and the vendor's price list.

    A purchase order, its lines and its receipts are commercial documents: an erase changes none of them, and the party
    they point to is anonymised, so they then show the marker name. The vendor price rows that stock Purchase writes
    when an order is confirmed (product, vendor, price, delay) are deleted. Reads run as the caller; a caller without
    ``purchase.orders.read`` finds no ACL on the orders, so the preview reports them incomplete, and a caller who may
    not delete vendor price rows refuses the erase before anything is written.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {
            **super()._liwan_subject_coverage(),
            ORDER_KEY: ('purchase.order', order_domain),
            LINE_KEY: ('purchase.order.line', line_domain),
            RECEIPT_KEY: ('stock.picking', receipt_domain),
            PRICE_KEY: ('product.supplierinfo', price_domain),
        }

    @api.model
    def _liwan_purchase_search(self, model_name, domain):
        """The records of ``model_name`` the domain finds as the caller (archived included); none without an ACL."""
        try:
            return self.env[model_name].with_context(active_test=False).search(domain)
        except AccessError:
            return self.env[model_name]

    @api.model
    def _liwan_purchase_subject(self, partners):
        search = self._liwan_purchase_search
        return {
            ORDER_KEY: search('purchase.order', order_domain(partners)),
            LINE_KEY: search('purchase.order.line', line_domain(partners)),
            RECEIPT_KEY: search('stock.picking', receipt_domain(partners)),
            PRICE_KEY: search('product.supplierinfo', price_domain(partners)),
        }

    @api.model
    def _liwan_subject_export(self, partners):
        subject = self._liwan_purchase_subject(partners)
        return [
            *super()._liwan_subject_export(partners),
            {
                'key': ORDER_KEY, 'title': 'Purchase orders',
                'header': ['id', 'number', 'vendor_id', 'state', 'order_date', 'untaxed', 'tax', 'total', 'currency'],
                'rows': [
                    [order.id, order.name, order.partner_id.id, order.state, order.date_order, order.amount_untaxed,
                     order.amount_tax, order.amount_total, order.currency_id.name]
                    for order in subject[ORDER_KEY]
                ],
            },
            {
                'key': PRICE_KEY, 'title': 'Vendor prices',
                'header': ['id', 'vendor_id', 'product', 'price', 'currency', 'min_qty', 'delay_days'],
                'rows': [
                    [price.id, price.partner_id.id, price.product_tmpl_id.name, price.price, price.currency_id.name,
                     price.min_qty, price.delay]
                    for price in subject[PRICE_KEY]
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        subject = self._liwan_purchase_subject(partners)
        actions = {ORDER_KEY: ACTION_RETAIN, LINE_KEY: ACTION_RETAIN, RECEIPT_KEY: ACTION_RETAIN, PRICE_KEY: ACTION_ERASE}
        return [
            *super()._liwan_subject_erase_preview(partners),
            *({'key': key, 'owner': OWNER, 'action': action, 'count': len(subject[key])} for key, action in actions.items()),
        ]

    @api.model
    def _liwan_subject_erase(self, partners):
        prices = self._liwan_purchase_search('product.supplierinfo', price_domain(partners))
        if prices and not prices.has_access('unlink'):
            # Before the writes of any other hook: a refusal leaves nothing changed.
            refuse_incomplete([{'key': PRICE_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}])
        counts = super()._liwan_subject_erase(partners)
        subject = self._liwan_purchase_subject(partners)
        removed = len(prices)
        prices.unlink()
        return {**counts, **{key: len(records) for key, records in subject.items() if key != PRICE_KEY}, PRICE_KEY: removed}
