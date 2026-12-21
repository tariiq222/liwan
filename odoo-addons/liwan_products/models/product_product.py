# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .product_template import PRODUCT_MARKER, refuse
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# Fields of a variant that change its service product: its own activity, template and image (stock shows
# ``image_variant_1920`` before the template's image), and the price it writes through to the template.
VARIANT_FIELDS = frozenset({'active', 'product_tmpl_id', 'lst_price', 'image_variant_1920'})


class ProductProduct(models.Model):
    _inherit = 'product.product'

    @api.model_create_multi
    def create(self, vals_list):
        """A variant of a service product is made only while the service creates or writes its template (stock
        ``_create_variant_ids`` runs then). The check follows the create, on the variants made: Odoo applies
        ``default_*`` context keys (``default_product_tmpl_id``) inside the base ``create``."""
        variants = super().create(vals_list)
        if (
            not self.env.is_superuser() and not self._liwan_through_service()
            and any(variants.product_tmpl_id.mapped('liwan_product'))
        ):
            refuse(self._name, 'create', set().union(*vals_list))
        return variants

    @api.constrains('default_code')
    def _check_liwan_default_code(self):
        """No two service products (archived included) carry the same code when they have the same company or either
        is shared. Stock stores no company on a variant (it is the template's), so this constraint is the only
        guarantee; it runs as the superuser, so it sees every company's products."""
        for product in self.filtered(lambda p: p.default_code and p.product_tmpl_id.liwan_product):
            domain = [
                ('default_code', '=', product.default_code),
                ('product_tmpl_id.liwan_product', '=', True),
                ('product_tmpl_id', '!=', product.product_tmpl_id.id),
            ]
            company = product.product_tmpl_id.company_id
            if company:
                domain.append(('product_tmpl_id.company_id', 'in', [False, company.id]))
            if self.with_context(active_test=False).search_count(domain, limit=1):
                code = 'invalid'
                msg = 'this product code is already used by another product'
                raise LiwanAccessRule(code, msg, field='code', status=422)

    def write(self, vals):
        if (
            not self.env.is_superuser()
            and (VARIANT_FIELDS | self.env['product.template']._liwan_product_definition_fields()).intersection(vals)
            and any(self.product_tmpl_id.mapped('liwan_product'))
            and not self._liwan_templates_marked()
        ):
            refuse(self._name, 'write', vals)
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser() and any(self.product_tmpl_id.mapped('liwan_product')):
            refuse(self._name, 'unlink', {'product_tmpl_id'})
        return super().unlink()

    @api.model
    def _liwan_through_service(self):
        """Whether the service is creating a product in this transaction for the caller."""
        return self.env['product.template']._liwan_through_service()

    def _liwan_templates_marked(self):
        """Whether the service is writing the templates of every variant here (or creating one for the caller)."""
        marked_ids = self.env.cr.precommit.data.get(PRODUCT_MARKER, set())
        return self._liwan_through_service() or set(self.product_tmpl_id.ids) <= marked_ids
