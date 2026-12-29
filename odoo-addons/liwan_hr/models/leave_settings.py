# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_api.controllers.common import ApiError

CANCELLATION_POLICIES = ('manager_approval', 'direct_employee', 'manager_only')
APPROVAL_MODES = ('manager_then_hr', 'hr_only')
DEFAULT_APPROVAL_MODE = 'manager_then_hr'


class LiwanHrLeaveSettings(models.Model):
    _name = 'liwan.hr.leave.settings'
    _description = 'LiwanOS leave settings'
    _liwan_scope = 'company'
    _liwan_approval_fields = frozenset({'cancellation_policy', 'approval_mode'})

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    cancellation_policy = fields.Selection([
        ('manager_approval', 'Manager approval'), ('direct_employee', 'Direct employee cancellation'),
        ('manager_only', 'Manager only'),
    ], required=True, default='manager_approval')
    approval_mode = fields.Selection([
        ('manager_then_hr', 'Manager then HR'), ('hr_only', 'HR only'),
    ], required=True, default=DEFAULT_APPROVAL_MODE)
    revision = fields.Integer(required=True, default=1)
    _company_unique = models.Constraint('UNIQUE(company_id)', 'A company has one leave policy.')
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'A saved revision must be positive.')

    @api.model
    def _liwan_require_config(self, *, write=True):
        service = self.env['liwan.entitlement.service']
        (service.require if write else service.require_read)('hr.enabled')
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, 'hr.leave.config', company=self.env.company):
            raise AccessError(self.env._('Leave configuration permission is required.'))

    @api.model
    def _liwan_current(self):
        self._liwan_require_config(write=False)
        return self.search([('company_id', '=', self.env.company.id)], limit=1)

    @api.model
    def _liwan_effective_row(self, company):
        """The company's saved settings, or no row while it uses the defaults.

        Whoever cannot read them is refused, so a row hidden from the caller never passes for the defaults.
        """
        service = self.env['liwan.access.service']
        if not self.env.is_superuser() and (
            company.id not in service._liwan_scoped_company_ids()
            or not any(service._liwan_has_capability(self.env.user, key, company=company)
                       for key in ('hr.leave.read', 'hr.leave.config'))
        ):
            raise AccessError(self.env._('Leave policy read permission in the owning company is required.'))
        return self.search([('company_id', '=', company.id)], limit=1)

    @api.model
    def _liwan_effective_policy(self, company):
        row = self._liwan_effective_row(company)
        return row.cancellation_policy if row else 'manager_approval'

    @api.model
    def _liwan_effective_approval_mode(self, company):
        row = self._liwan_effective_row(company)
        return row.approval_mode if row else DEFAULT_APPROVAL_MODE

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            self._liwan_require_config()
            for vals in vals_list:
                if set(vals) - {'company_id', 'cancellation_policy', 'approval_mode'} or vals.get('company_id') != self.env.company.id:
                    raise AccessError(self.env._('Use the current company leave settings.'))
        rows = super().create(vals_list)
        rows.filtered(lambda row: row.approval_mode != DEFAULT_APPROVAL_MODE)._liwan_notify_new_deciders()
        return rows

    def write(self, vals):
        if not self.env.is_superuser():
            self._liwan_require_config()
            if set(vals) - {'approval_mode'} != {'cancellation_policy', 'revision'} or any(row.company_id != self.env.company for row in self):
                raise AccessError(self.env._('Use a revision checked leave settings update.'))
            if isinstance(vals['revision'], bool) or any(row.revision != vals['revision'] for row in self):
                raise ApiError(409, 'conflict', 'leave settings changed; reload before saving')
            vals = {**vals, 'revision': vals['revision'] + 1}
        changed = self.filtered(lambda row: vals.get('approval_mode', row.approval_mode) != row.approval_mode)
        result = super().write(vals)
        changed._liwan_notify_new_deciders()
        return result

    def _liwan_notify_new_deciders(self):
        """Another approval mode gives the undecided requests of these companies another decider."""
        if self:
            self.env['hr.leave']._liwan_notify_waiting([('company_id', 'in', self.company_id.ids)])

    def unlink(self):
        if not self.env.is_superuser():
            raise AccessError(self.env._('Leave policy cannot be deleted.'))
        return super().unlink()

    @api.model
    def action_save(self, cancellation_policy, revision, approval_mode=None):
        """Save the current company settings; an omitted approval mode keeps its value."""
        self._liwan_require_config()
        if cancellation_policy not in CANCELLATION_POLICIES or isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ApiError(422, 'invalid', 'valid policy and nonnegative revision are required')
        if approval_mode is not None and approval_mode not in APPROVAL_MODES:
            raise ApiError(422, 'invalid', 'unknown approval mode', field='approval_mode')
        vals = {'cancellation_policy': cancellation_policy}
        if approval_mode is not None:
            vals['approval_mode'] = approval_mode
        row = self._liwan_current()
        if revision != (row.revision if row else 0):
            raise ApiError(409, 'conflict', 'leave settings changed; reload before saving')
        try:
            with self.env.cr.savepoint():
                if row:
                    row.write({**vals, 'revision': revision})
                else:
                    row = self.create({**vals, 'company_id': self.env.company.id})
        except UniqueViolation as error:
            raise ApiError(409, 'conflict', 'leave settings changed; reload before saving') from error
        return row
