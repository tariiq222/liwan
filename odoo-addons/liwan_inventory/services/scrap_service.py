# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .refusals import invalid


class LiwanInventoryScrapService(models.AbstractModel):
    """Scrap: stock thrown away, done as it is recorded. Callers pass values already parsed by ``serializers/scrap.py``."""

    _name = 'liwan.inventory.scrap.service'
    _description = 'LiwanOS Inventory scrap service'

    @api.model
    def _liwan_list(self, filters, limit, offset):
        """``(scraps, total)`` of the working company, newest first, narrowed by ``filters`` (``product_id``,
        ``location_id``)."""
        domain = [('company_id', '=', self.env.company.id), ('state', '=', 'done')]
        if filters['product_id']:
            domain.append(('product_id', '=', filters['product_id']))
        if filters['location_id']:
            domain.append(('location_id', '=', filters['location_id']))
        Scrap = self.env['stock.scrap']
        return Scrap.search(domain, limit=limit, offset=offset), Scrap.search_count(domain)

    @api.model
    def _liwan_create(self, values):
        """Scrap ``values['quantity']`` of a product from an internal location.

        ``do_scrap`` is stock's own: it moves the stock to the loss location and the negative stock guard still
        decides whether a scrap beyond what is on hand is allowed. The reason is kept as the scrap's source document.
        """
        product = self.env['liwan.inventory.stock.service']._liwan_storable_products([values['product_id']], ['product_id'])[values['product_id']]
        location = self.env['liwan.inventory.location.service']._liwan_internal(values['location_id'], 'location_id')
        scrap = self.env['stock.scrap'].create({
            'company_id': self.env.company.id,
            'product_id': product.id,
            'product_uom_id': product.uom_id.id,
            'location_id': location.id,
            'scrap_qty': values['quantity'],
            'origin': values['reason'],
        })
        scrap.do_scrap()
        if scrap.state != 'done':
            invalid('the scrap could not be completed', code='invalid_state')
        return scrap
