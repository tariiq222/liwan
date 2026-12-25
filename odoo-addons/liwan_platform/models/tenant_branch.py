# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .read_only_guard import SETTLE_MARKER, settle_write


class LiwanTenantBranch(models.Model):
    _name = 'liwan.tenant.branch'
    _description = 'LiwanOS tenant commercial branch'
    _liwan_scope = 'company'
    _check_company_auto = True
    # Which branch keeps a full seat decides who may write in it. Creating a branch is administration, not this.
    _liwan_account_fields = frozenset({'read_only', 'seat_choice', 'restore_priority'})

    branch_uid = fields.Char(required=True, index=True)
    company_id = fields.Many2one(
        'res.company', required=True, ondelete='restrict', index=True,
    )
    operation_id = fields.Char(required=True)
    target_revision_id = fields.Char()
    state = fields.Selection(
        [('active', 'Active'), ('archived', 'Archived')],
        default='active', required=True,
    )
    # A branch above the purchased `branches.extra_limit` stays active and readable but takes no writes
    # (`read_only_guard`). `seat_choice` is who decided: the settle, or the customer who picked it, and
    # `restore_priority` is the customer's order for reopening branches when capacity grows (0 = not set).
    read_only = fields.Boolean(default=False, required=True, copy=False)
    seat_choice = fields.Selection(
        [('auto', 'Automatic'), ('customer', 'Customer')], default='auto', required=True, copy=False,
    )
    restore_priority = fields.Integer(default=0, required=True, copy=False)

    _branch_uid_unique = models.Constraint(
        'UNIQUE(branch_uid)', 'liwan branch uid must be unique',
    )
    _company_unique = models.Constraint(
        'UNIQUE(company_id)', 'a company can be bound to one liwan branch',
    )
    _restore_priority_positive = models.Constraint(
        'CHECK(restore_priority >= 0)', 'liwan branch restore priority cannot be negative',
    )

    def _liwan_concerns_other_account(self, changes):
        # The settle moves branches between full and read-only for the tenant, whoever's request made it run.
        return not settle_write(self.env, self._name, set(changes)) and super()._liwan_concerns_other_account(changes)

    def write(self, vals):
        result = super().write(vals)
        if 'state' in vals and not self.env.cr.precommit.data.get(SETTLE_MARKER):
            # An archived branch frees its seat: the next read-only branch reopens.
            self.env['liwan.entitlement.service']._liwan_settle_branches()
        return result
