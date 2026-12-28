# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

FEATURE = 'inventory.enabled'
# Whether confirming an order creates its delivery transfers: no, or yes (stock's picking per order).
DELIVERY_MODES = ('none', 'picking')
# How a new goods product is invoiced: the quantity ordered, or the quantity delivered.
INVOICE_POLICIES = ('ordered', 'delivered')
# The open deliveries a refusal to turn deliveries off lists.
LISTED_DELIVERIES = 50
# A delivery move of a sale line that stock has neither done nor cancelled.
OPEN_DELIVERIES = [('sale_line_id', '!=', False), ('state', 'not in', ('done', 'cancel'))]


def _refuse(code, message, field, details=None):
    raise LiwanAccessRule(code, message, field=field, status=422, details=details)


class LiwanSalesSettings(models.Model):
    """What the Inventory bridge adds to the tenant's Sales policy: whether a confirmed order is delivered out of stock and
    how a new goods product is invoiced (``ordered`` or ``delivered``).

    Written only by a caller who may manage both the Sales and the Inventory settings. Delivering needs the Inventory
    application: without it the effective mode is ``none`` (``_liwan_effective_delivery_mode``).
    """
    _inherit = 'liwan.sales.settings'

    delivery_mode = fields.Selection([(mode, mode) for mode in DELIVERY_MODES], required=True, default='none')
    # The policy a goods product made from now on takes; a product that exists keeps its own.
    goods_invoice_policy_default = fields.Selection([(mode, mode) for mode in INVOICE_POLICIES], required=True, default='ordered')

    def _liwan_effective_delivery_mode(self):
        """``picking`` when deliveries are on and the tenant's plan includes Inventory, else ``none``: the one reading of the mode."""
        self.ensure_one()
        included = self.env['liwan.entitlement.service']._liwan_feature_included(FEATURE)
        return 'picking' if self.delivery_mode == 'picking' and included else 'none'

    @api.model
    def _liwan_patch_parsers(self):
        return {
            **super()._liwan_patch_parsers(),
            'delivery_mode': self._liwan_parse_delivery_setting('delivery_mode', DELIVERY_MODES),
            'goods_invoice_policy_default': self._liwan_parse_delivery_setting('goods_invoice_policy_default', INVOICE_POLICIES),
        }

    @api.model
    def _liwan_parse_delivery_setting(self, field, modes):
        """The parser of ``field``: the value is one of ``modes``, the caller manages the Inventory settings too (403 else),
        and the tenant's plan includes Inventory."""
        def parser(value):
            if value not in modes:
                _refuse('invalid', f'{field} must be one of {modes}', field)
            if not self.env['liwan.inventory.settings']._liwan_can_manage():
                code = 'forbidden'
                raise LiwanAccessRule(code, 'delivery settings need the Inventory settings right too', status=403)
            self.env['liwan.entitlement.service'].require(FEATURE)
            return value
        return parser

    def _liwan_wire_extras(self):
        extras = super()._liwan_wire_extras()
        entitlements = self.env['liwan.entitlement.service']
        if not entitlements._liwan_feature_read(FEATURE):
            return extras
        return {
            **extras, 'delivery_mode': self.delivery_mode, 'goods_invoice_policy_default': self.goods_invoice_policy_default,
            # The Inventory half of the right to write the two keys above; a retained feature is read only.
            'can_manage_delivery': entitlements._liwan_feature_write(FEATURE) and self.env['liwan.inventory.settings']._liwan_can_manage(),
        }

    def _liwan_preset_extras(self):
        """Services and contracting sell no goods out of a warehouse; trading and distribution deliver them and invoice
        what was delivered."""
        presets = super()._liwan_preset_extras()
        none = {'delivery_mode': 'none', 'goods_invoice_policy_default': 'ordered'}
        deliver = {'delivery_mode': 'picking', 'goods_invoice_policy_default': 'delivered'}
        choices = {'services': none, 'trading': deliver, 'contracting': none, 'import_distribution': deliver}
        return {**presets, **{sector: {**presets.get(sector, {}), **values} for sector, values in choices.items()}}

    def _liwan_apply(self, values, revision):
        """Refuse what the new pair of settings would break (422), after the 403 and the 409 of the write itself."""
        self.ensure_one()
        if self.revision == revision and self._liwan_can_manage():
            after = {key: values.get(key, self[key]) for key in ('delivery_mode', 'goods_invoice_policy_default')}
            if after == {'delivery_mode': 'none', 'goods_invoice_policy_default': 'delivered'}:
                _refuse('invalid', 'goods cannot be invoiced on delivery while deliveries are off', 'goods_invoice_policy_default', after)
            if after['delivery_mode'] == 'none' and self.delivery_mode == 'picking':
                self._liwan_refuse_deliveries_off()
        return super()._liwan_apply(values, revision)

    def _liwan_refuse_deliveries_off(self):
        """422 ``open_deliveries`` while a delivery move is open anywhere in the tenant (``details.items`` lists the first
        ones the caller reads, ``details.hidden`` counts the others), and ``delivered_products_exist`` while a goods product of
        any company, archived or not, is invoiced on delivery: turning deliveries off must not strand either."""
        Move = self.env['stock.move']
        moves = Move.search(OPEN_DELIVERIES, order='id', limit=LISTED_DELIVERIES)
        everywhere = self.env['liwan.inventory.settings'].with_context(active_test=False)._liwan_count_everywhere
        hidden = everywhere('stock.move', OPEN_DELIVERIES) - Move.search_count(OPEN_DELIVERIES)
        if moves or hidden:
            items = [
                {
                    'picking': {'id': move.picking_id.id, 'name': move.picking_id.name},
                    'product': {'id': move.product_id.id, 'name': move.product_id.display_name},
                }
                for move in moves
            ]
            _refuse('open_deliveries', 'validate or cancel the open deliveries first', 'delivery_mode', {'items': items, 'hidden': hidden})
        delivered = everywhere('product.template', [('type', '=', 'consu'), ('invoice_policy', '=', 'delivery')])
        if delivered:
            _refuse('delivered_products_exist', 'goods are invoiced on delivery', 'delivery_mode', {'count': delivered})
