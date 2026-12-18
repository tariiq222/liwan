# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_inventory.serializers.common import dump_location_ref


def dump_warehouse(warehouse):
    """Whitelist the wire shape; never send a raw read() result."""
    return {
        'id': warehouse.id,
        'name': warehouse.name,
        'code': warehouse.code,
        'company': ref(warehouse.company_id),
        'stock_location': dump_location_ref(warehouse.lot_stock_id),
    }
