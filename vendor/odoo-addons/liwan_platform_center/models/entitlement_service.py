# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .feature_registry import PLATFORM_CENTER_FEATURE


class LiwanPlatformCenterEntitlementService(models.AbstractModel):
    _inherit = 'liwan.entitlement.service'

    @api.model
    def _liwan_legacy_features_for(self, selected_modules):
        """The one-shot legacy policy grants every installed application; the platform center is never granted by it.

        The key stays closed until a policy write turns it on, so installing the addon opens no route by itself.
        """
        features = super()._liwan_legacy_features_for(selected_modules)
        if PLATFORM_CENTER_FEATURE in features:
            features[PLATFORM_CENTER_FEATURE] = False
        return features

    @api.model
    def _liwan_feature_read(self, key):
        """A read of the platform center follows the policy now: the retained-read list never keeps it open.

        Retained reads let a tenant keep reading what it no longer buys. The platform center is not sold, so
        switching it off closes its reads at once.
        """
        if key == PLATFORM_CENTER_FEATURE:
            return self._liwan_feature_included(key)
        return super()._liwan_feature_read(key)

    @api.model
    def _liwan_merge_retained(self, previous, features):
        """Turning the platform center on never lists it as a retained read: the key is not sold, so nothing keeps it."""
        return [key for key in super()._liwan_merge_retained(previous, features) if key != PLATFORM_CENTER_FEATURE]
