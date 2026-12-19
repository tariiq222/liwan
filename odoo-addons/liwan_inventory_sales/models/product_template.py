# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

INVOICE_POLICY = 'invoice_policy'
# The wire values of the key and what stock stores for them.
STORED = {'ordered': 'order', 'delivered': 'delivery'}
WIRE = {stored: wire for wire, stored in STORED.items()}


def _refuse(code, message):
    raise LiwanAccessRule(code, message, field=INVOICE_POLICY, status=422)


def _parse_invoice_policy(env, value, company):
    if not isinstance(value, str) or value not in STORED:
        _refuse('invalid', f'invoice_policy must be one of {sorted(STORED)}')
    return STORED[value]


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    @api.model
    def _liwan_product_extension_specs(self):
        """The product's ``invoice_policy`` key (``ordered`` or ``delivered``; stock's ``invoice_policy``): shown and
        accepted while the tenant delivers by picking. A new goods product takes the Sales default; a service has none."""
        return [*super()._liwan_product_extension_specs(), {
            'name': INVOICE_POLICY,
            'field': INVOICE_POLICY,
            'applies': lambda env: env['liwan.sales.settings']._liwan_current()._liwan_effective_delivery_mode() == 'picking',
            'parse': _parse_invoice_policy,
            'default': lambda env, company: None,
            'blank': {INVOICE_POLICY: 'order'},
            'write': lambda product, stored: product._liwan_store_invoice_policy(stored),
            'dump': lambda product: WIRE[product.invoice_policy],
        }]

    def write(self, vals):
        """Stock resets the policy to ``order`` whenever a service becomes goods: give the product the Sales default instead."""
        converted = self.filtered(lambda template: template.type != 'consu') if vals.get('type') == 'consu' else self.browse()
        result = super().write(vals)
        if INVOICE_POLICY not in vals:
            for product in converted:
                product._liwan_store_invoice_policy(None)
        return result

    def _liwan_store_invoice_policy(self, stored):
        """Store ``stored`` (stock's value), or the Sales default for a goods product when ``stored`` is None. 422 ``invalid`` for
        a service, 422 ``policy_in_use`` when changing the policy would change what a confirmed line of the product bills."""
        self.ensure_one()
        if self.type != 'consu':
            if stored is not None:
                _refuse('invalid', 'only goods have an invoicing policy')
            return
        if stored is None:
            stored = self._liwan_default_invoice_policy()
        elif stored != self.invoice_policy and self._liwan_count_billing_lines():
            _refuse('policy_in_use', 'a confirmed order line of the product is still being invoiced')
        if stored != self.invoice_policy:
            self.write({INVOICE_POLICY: stored})

    @api.model
    def _liwan_default_invoice_policy(self):
        """The policy a goods product takes by default (stock's value): the Sales default while the tenant delivers."""
        settings = self.env['liwan.sales.settings']._liwan_current()
        delivered = settings._liwan_effective_delivery_mode() == 'picking' and settings.goods_invoice_policy_default == 'delivered'
        return STORED['delivered' if delivered else 'ordered']

    def _liwan_count_billing_lines(self):
        """How many confirmed order lines of this product, in any company of the tenant, are invoiced (a draft invoice counts)
        and would bill otherwise under the other policy (``sale.order.line._liwan_billed_alike``). Only the count leaves: the
        lines are read elevated so that a policy change does not stop at the caller's branch fence or at the Sales visibility,
        and the domain is fixed here, so the elevation reads nothing else."""
        variants = self.with_context(active_test=False).product_variant_ids.ids
        lines = self.env['sale.order.line'].sudo().search([
            ('product_id', 'in', variants), ('state', '=', 'sale'), ('qty_invoiced', '!=', 0),
        ])
        return len(lines.filtered(lambda line: not line._liwan_billed_alike()))
