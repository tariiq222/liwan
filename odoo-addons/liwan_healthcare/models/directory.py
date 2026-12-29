# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanHealthcareDirectory(models.AbstractModel):
    _inherit = 'liwan.directory'

    @api.model
    def _liwan_directory_feature_keys(self):
        # A practitioner is picked from the people of the company.
        return (*super()._liwan_directory_feature_keys(), 'healthcare.enabled')
