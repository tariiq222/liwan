# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from .fiscal_position import SA_FPOS_GCC, SA_FPOS_KSA
from odoo.addons.account.models.chart_template import template


class AccountChartTemplate(models.AbstractModel):
    _inherit = 'account.chart.template'

    @template('sa', 'account.fiscal.position')
    def _get_sa_fiscal_position_arabic_names(self):
        """Stock ships no Arabic for the Saudi fiscal positions; its translation loader reads these."""
        return {
            SA_FPOS_KSA: {'name@ar': 'المملكة العربية السعودية'},
            SA_FPOS_GCC: {'name@ar': 'خارج المملكة العربية السعودية'},
        }

    def _post_load_data(self, template_code, company, template_data):
        """Override reason: the deducted withholding taxes are loaded by the chart, so their numbering sequence is
        provisioned when the chart is loaded (stock has no public hook after the load). Only the installer provisions it;
        a chart another user loads is numbered by the next ``_liwan_provision_all`` and refused as
        ``withholding_setup_missing`` until then."""
        result = super()._post_load_data(template_code, company, template_data)
        if self.env.su:
            self.env['account.tax']._liwan_provision_withholding_sequences(company or self.env.company)
        return result
