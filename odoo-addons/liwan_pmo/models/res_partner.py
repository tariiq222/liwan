# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Stock gives a project without a company the one its customer gets, without a write: the fence is asked about it as if
        it were written."""
        super()._liwan_fence_approvals(vals, deleted=deleted)
        if vals and vals.get('company_id'):
            projects = self.env['project.project']
            projects.browse(projects._search(
                [('partner_id', 'in', self.ids), ('company_id', '=', False)], active_test=False, bypass_access=True,
            ))._liwan_fence_approvals({'company_id': vals['company_id']})
