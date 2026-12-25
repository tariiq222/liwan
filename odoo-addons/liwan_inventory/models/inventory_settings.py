# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .access_service import SETTINGS_MANAGE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

NEGATIVE_STOCK_MODES = ('allow', 'block')
# The negative quants an `allow` to `block` refusal lists.
LISTED_NEGATIVES = 50

# The only models the elevated count may read (see `_liwan_count_everywhere`).
COUNTABLE_MODELS = frozenset({'stock.quant', 'stock.move', 'product.template'})


class LiwanInventorySettings(models.Model):
    """The tenant's Inventory policy: whether a stock move may take a storable product below zero.

    One record per tenant database, changed only by a holder of ``inventory.settings.manage`` in the working company and
    in the root company. ``revision`` refuses a write based on a stale read.
    """
    _name = 'liwan.inventory.settings'
    _description = 'LiwanOS Inventory settings'
    # Every branch reads the same policy.
    _liwan_scope = 'tenant'
    _liwan_approval_exempt = 'Whether stock may go below zero: it gives nobody a right.'

    # allow: a move may leave a quant below zero; block: it is refused (``stock.move._action_done``, models/stock_move.py).
    negative_stock = fields.Selection([(mode, mode) for mode in NEGATIVE_STOCK_MODES], required=True, default='block')
    revision = fields.Integer(required=True, default=1)

    _revision_positive = models.Constraint('CHECK(revision > 0)', 'the revision is a positive number')

    @api.model
    def _liwan_current(self):
        """The tenant's settings record, installed with the defaults by ``data/inventory_settings.xml``."""
        return self.env.ref('liwan_inventory.inventory_settings')

    @api.model
    def _liwan_can_manage(self):
        """Whether the caller holds ``inventory.settings.manage`` in the working company and in the root company: the
        settings bind every branch, so the manager of one branch only reads them."""
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        access = self.env['liwan.access.service']
        return all(
            access._liwan_has_capability(self.env.user, SETTINGS_MANAGE, company=company)
            for company in (self.env.company, root)
        )

    @api.model
    def _liwan_delivery_pickings_enabled(self, company):
        """Whether confirming a sale of ``company`` creates its delivery transfers. No: Inventory ships the engine, and the
        application that delivers goods overrides this with its own setting (``sale.order.line._action_launch_stock_rule``)."""
        return False

    @api.model
    def _liwan_patch_parsers(self):
        """The keys a settings write accepts beyond Inventory's own, as ``{key: parser}``: none here; a bridge adds
        its own with ``super()``. A parser takes the raw value and returns the checked one or raises ``LiwanAccessRule``."""
        return {}

    def _liwan_wire_extras(self):
        """The settings the wire shape carries beyond Inventory's own, as ``{key: value}``: none here; a bridge adds
        its own with ``super()``."""
        self.ensure_one()
        return {}

    def _liwan_preset_extras(self):
        """The values the sector presets (``models/inventory_presets.py``) hold beyond Inventory's own, as
        ``{preset: {key: value}}``: none here; a bridge adds its own with ``super()``. Each key is one the settings may
        not carry, so a tenant that does not carry it never sees the value."""
        self.ensure_one()
        return {}

    def _liwan_apply(self, values, revision):
        """Write ``values`` read at ``revision``.

        403 ``forbidden`` unless ``_liwan_can_manage``; 409 ``conflict`` on a stale read; 422 ``negative_stock_exists``
        when ``block`` is turned on while a storable product holds a negative quantity. A refusal changes nothing.
        """
        self.ensure_one()
        if not self._liwan_can_manage():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'the Inventory settings belong to the managers of the root company', status=403)
        if self.revision != revision:
            code = 'conflict'
            raise LiwanAccessRule(code, 'the Inventory settings changed since they were read', status=409)
        if values.get('negative_stock') == 'block' and self.negative_stock == 'allow':
            self._liwan_refuse_negative_quants()
        self.write({**values, 'revision': revision + 1})

    def _liwan_refuse_negative_quants(self):
        """422 ``negative_stock_exists`` when a storable product holds a negative quantity in an internal location of any
        company of the tenant. ``details.items`` lists the first ``LISTED_NEGATIVES`` of the quants the caller's session
        reads (the working company and the branches where the caller holds the stock capability: the branch fence of
        ``liwan_core``); ``details.hidden`` counts the others, which the caller may not read and which are never named."""
        domain = [
            ('quantity', '<', 0),
            ('product_id.is_storable', '=', True),
            ('location_id.usage', '=', 'internal'),
        ]
        Quant = self.env['stock.quant']
        quants = Quant.search(domain, order='id', limit=LISTED_NEGATIVES)
        negatives = quants.filtered(lambda quant: quant.product_uom_id.compare(quant.quantity, 0.0) < 0)
        hidden = self._liwan_count_everywhere('stock.quant', domain) - Quant.search_count(domain)
        if negatives or hidden:
            code = 'negative_stock_exists'
            raise LiwanAccessRule(
                code, 'turn blocking on after the negative quantities are corrected', field='negative_stock', status=422,
                details={
                    'items': [
                        {
                            'product': {'id': quant.product_id.id, 'name': quant.product_id.display_name},
                            'location': {'id': quant.location_id.id, 'name': quant.location_id.display_name},
                            'quantity': quant.quantity,
                        }
                        for quant in negatives
                    ],
                    'hidden': hidden,
                },
            )

    @api.model
    def _liwan_count_everywhere(self, model, domain):
        """How many records of ``model`` match ``domain`` in every company of the tenant: a count only, never a record or
        a field, so that a check that protects stock across branches does not stop at the caller's branch fence. Only
        the models the integrity checks count are accepted; any other model is a programming error."""
        if model not in COUNTABLE_MODELS:
            raise ValueError(f'_liwan_count_everywhere counts only {sorted(COUNTABLE_MODELS)}, not {model!r}')
        return self.env[model].sudo().search_count(domain)
