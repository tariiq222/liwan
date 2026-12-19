# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

TRACK_INVENTORY = 'track_inventory'
FEATURE = 'inventory.enabled'
# A move that is neither finished nor cancelled still changes stock.
CLOSED_MOVE_STATES = ('done', 'cancel')


def _refuse(code, message, field=TRACK_INVENTORY):
    raise LiwanAccessRule(code, message, field=field, status=422)


def _parse_track_inventory(env, value, company):
    if not isinstance(value, bool):
        _refuse('invalid', 'track_inventory must be true or false')
    return value


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    @api.model
    def _liwan_product_extension_specs(self):
        """The product's ``track_inventory`` key (stock's ``is_storable``): shown and accepted while the tenant has the
        Inventory feature. Only goods can be tracked; a product that holds stock or has an open move stays tracked."""
        return [*super()._liwan_product_extension_specs(), {
            'name': TRACK_INVENTORY,
            'field': 'is_storable',
            'applies': lambda env: env['liwan.entitlement.service']._liwan_feature_read(FEATURE),
            'parse': _parse_track_inventory,
            'default': lambda env, company: False,
            'blank': {'is_storable': False},
            'write': lambda product, tracked: product._liwan_store_track_inventory(tracked),
            'dump': lambda product: product.is_storable,
        }]

    def write(self, vals):
        """A tracked product that holds stock or has an open move stays goods: stock clears ``is_storable`` by itself
        when ``type`` leaves ``consu``, which would bypass the ``track_inventory`` guard."""
        if 'type' in vals and vals['type'] != 'consu':
            for product in self.filtered(lambda template: template.type == 'consu' and template.is_storable):
                if product._liwan_in_use():
                    _refuse('product_in_use', 'the product holds stock or has an open move', field='type')
        return super().write(vals)

    def _liwan_store_track_inventory(self, tracked):
        """Store ``tracked`` on this product: 422 ``invalid`` for a product that is not goods, 422 ``product_in_use`` when
        turning it off while the product holds stock or has an open move."""
        self.ensure_one()
        if tracked == self.is_storable:
            return
        if tracked and self.type != 'consu':
            _refuse('invalid', 'only goods can track inventory')
        if not tracked and self._liwan_in_use():
            _refuse('product_in_use', 'the product holds stock or has an open move')
        self.write({'is_storable': tracked})

    def _liwan_in_use(self):
        """Whether this product holds a quantity in an internal location or has a move that is not finished, in any
        company of the tenant: a product shared by the root company is used by every branch, so the caller's branch
        fence must not hide a branch's stock from the check (only counts are read, see ``_liwan_count_everywhere``)."""
        settings = self.env['liwan.inventory.settings']
        variants = self.with_context(active_test=False).product_variant_ids.ids
        if settings._liwan_count_everywhere('stock.quant', [
            ('product_id', 'in', variants), ('location_id.usage', '=', 'internal'), ('quantity', '!=', 0),
        ]):
            return True
        return bool(settings._liwan_count_everywhere('stock.move', [
            ('product_id', 'in', variants), ('state', 'not in', CLOSED_MOVE_STATES),
        ]))
