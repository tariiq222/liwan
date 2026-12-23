# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Subscriptions datasets of the tenant export: the subscriptions, their lines, charges and log, and the settings."""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import REASON_LOG, model_dataset

APP = 'subscriptions'


class LiwanSubscriptionsTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(self.env, APP, 'subscriptions', 'Subscriptions', 'liwan.subscription'),
            model_dataset(self.env, APP, 'subscription_lines', 'Subscription lines', 'liwan.subscription.line'),
            model_dataset(self.env, APP, 'subscription_charges', 'Subscription charges', 'liwan.subscription.charge'),
            model_dataset(
                self.env, APP, 'subscription_charge_lines', 'Subscription charge lines', 'liwan.subscription.charge.line',
            ),
            model_dataset(self.env, APP, 'subscription_log', 'Subscription log', 'liwan.subscription.log'),
            model_dataset(self.env, APP, 'subscriptions_settings', 'Settings', 'liwan.subscriptions.settings'),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        return {**super()._liwan_export_technical_models(), 'liwan.subscription.notice': REASON_LOG}
