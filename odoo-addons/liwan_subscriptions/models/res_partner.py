# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

# The partner fields the outbound snapshot of a subscription carries (``liwan_legal_name`` joins them where it exists).
PARTNER_SNAPSHOT_FIELDS = (
    'name', 'liwan_legal_name', 'vat', 'company_registry', 'street', 'city', 'zip', 'country_id', 'phone', 'email',
    'image_1920', 'ref',
)


class LiwanSubscriptionsResPartner(models.Model):
    _inherit = 'res.partner'

    # What ``rule_res_partner_subscriptions_integration_key`` tells the customers of the machine routes by.
    liwan_subscription_ids = fields.One2many(
        'liwan.subscription', 'partner_id', groups='liwan_subscriptions.group_cap_subscriptions_read',
    )

    @api.model
    def _liwan_subscription_partner_fields(self):
        return tuple(name for name in PARTNER_SNAPSHOT_FIELDS if name in self._fields)

    def write(self, vals):
        """A change of a field the snapshot carries raises the revision of the customer's subscriptions."""
        watched = [name for name in self._liwan_subscription_partner_fields() if name in vals]
        if not watched:
            return super().write(vals)
        before = {partner.id: tuple(partner[name] for name in watched) for partner in self}
        result = super().write(vals)
        changed = self.filtered(lambda partner: tuple(partner[name] for name in watched) != before[partner.id])
        self.env['liwan.subscription']._liwan_bump_partners(changed.ids)
        return result
