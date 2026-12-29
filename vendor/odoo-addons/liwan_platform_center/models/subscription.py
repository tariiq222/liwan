# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_subscriptions.models.errors import invalid


class LiwanSubscription(models.Model):
    _inherit = 'liwan.subscription'

    @api.model
    def _liwan_check_line_options(self, variant, options):
        """Accept a list of registered modules that holds what each of them requires. Replaces the refusal of
        ``liwan_subscriptions``, so there is no ``super()``. Which application the line's product sells is not judged here:
        Odoo holds no such link, and the control plane judges it."""
        registry = self.env['liwan.feature.registry']
        for key in options:
            if not registry._liwan_feature_parent(key):
                if key not in registry._liwan_feature_map():
                    invalid('lines', f'{key} is not a known module', 'module_unknown')
                invalid('lines', f'{key} is not a module', 'feature_not_module')
            for needed in registry._liwan_feature_requires(key):
                if needed not in options:
                    invalid('lines', f'{key} requires {needed} in the same list', 'module_requirement_missing')

    @api.model
    def _liwan_check_line_limits(self, variant, limits):
        """Accept numbers for registered limits. Replaces the refusal of ``liwan_subscriptions``, so there is no
        ``super()``. Which application the line's product sells is not judged here, as for the modules."""
        registry = self.env['liwan.feature.registry']
        limit_keys = registry._liwan_limit_keys()
        for key in limits:
            if key not in limit_keys:
                if key not in registry._liwan_feature_map():
                    invalid('lines', f'{key} is not a known limit', 'limit_unknown')
                invalid('lines', f'{key} is not a limit', 'feature_not_limit')
