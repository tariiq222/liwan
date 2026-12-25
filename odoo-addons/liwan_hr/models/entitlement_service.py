# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .warning_type import SEED_CONTEXT, SEED_TOKEN

# What every leave route and leave decision needs: the application and its leave module.
LEAVE_FEATURES = ('hr.enabled', 'hr.leave')


class LiwanHrEntitlementService(models.AbstractModel):
    _inherit = 'liwan.entitlement.service'

    @api.model
    def _liwan_terminology_keys(self):
        return super()._liwan_terminology_keys() | frozenset({
            'nav.organization',
            'nav.employees',
            'nav.departments',
            'hr.directory.title',
            'hr.depts.title',
        })

    @api.model
    def _liwan_require_leave(self, *, write=True):
        """Refuse unless the tenant holds the leave module; ``write=False`` also accepts it while only its reads remain."""
        require = self.require if write else self.require_read
        for key in LEAVE_FEATURES:
            require(key)

    @api.model
    def _liwan_leave_writable(self):
        return all(self._liwan_feature_write(key) for key in LEAVE_FEATURES)

    @api.model
    def _liwan_leave_readable(self):
        return all(self._liwan_feature_read(key) for key in LEAVE_FEATURES)

    @api.model
    def _liwan_read_only_allowances(self):
        # The first visit of a warnings manager seeds the company's warning types, on a read.
        allowances = super()._liwan_read_only_allowances()
        return {**allowances, 'seed': {**allowances['seed'], SEED_CONTEXT: SEED_TOKEN}}
