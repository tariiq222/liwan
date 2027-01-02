# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .constants import SITE_COMPONENT_MODEL, SITE_MODEL
from odoo.addons.liwan_api.models.tenant_export_hooks import model_dataset

APP = 'integrations'
# Explicit allowlists: a new field, or one an application adds to the site, is not exported until someone decides it belongs
# in the export.
SITE_FIELDS = (
    'id',
    'name',
    'active',
    'company_id',
    'human_check_connection_id',
    'visitor_limit_per_minute',
    'create_date',
    'write_date',
)
# A row is a component that is switched on.
COMPONENT_FIELDS = (
    'id',
    'site_id',
    'component',
    'company_id',
    'create_date',
    'write_date',
)
# What the settings page shows of a website's key; ``bound_res_id`` is the site. Never its value or its hash.
SITE_KEY_FIELDS = (
    'id',
    'bound_res_id',
    'company_id',
    'prefix',
    'allowed_origins',
    'rate_limit_per_minute',
    'rotated_at',
    'create_date',
    'write_date',
)
SITE_KEY_SCOPE = 'the settings of the keys of websites, without their values; secret keys are not exported'


class LiwanIntegrationsTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(self.env, APP, 'integrations_sites', 'Websites', SITE_MODEL, fields=SITE_FIELDS),
            model_dataset(
                self.env, APP, 'integrations_site_components', 'Enabled site components', SITE_COMPONENT_MODEL,
                fields=COMPONENT_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'integrations_site_keys', 'Website keys', 'liwan.integration.key', fields=SITE_KEY_FIELDS,
                domain=[('bound_model', '=', SITE_MODEL)], scope=SITE_KEY_SCOPE,
            ),
        ]
