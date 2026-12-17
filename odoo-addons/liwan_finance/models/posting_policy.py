# Part of Odoo. See LICENSE file for full copyright and licensing details.
import math

from odoo import api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

SEGREGATION = [('off', 'Off'), ('creator_cannot_post', 'Separate creator and poster'),
               ('create_approve_post', 'Separate creator, reviewer and poster')]
APPROVAL = [('off', 'Off'), ('always', 'Always'), ('above_threshold', 'Above threshold')]
INVOICE_DATE = [('keep', 'Keep invoice date'), ('set_at_post', 'Use posting day')]
ENUMS = {'segregation': SEGREGATION, 'approval': APPROVAL, 'invoice_date_on_post': INVOICE_DATE}
DEFAULTS = {'segregation': 'off', 'approval': 'off', 'process_id': None, 'threshold': 0.0}


def invalid(path):
    code = 'invalid'
    raise LiwanAccessRule(code, 'Invalid posting policy setting.', field=path)


def validate_patch(env, patch, enabled):
    if not isinstance(patch, dict) or not patch:
        invalid('policy')
    kinds = env['account.move']._liwan_policy_kinds()
    for key, values in patch.items():
        kind = kinds.get(key)
        if not kind or not isinstance(values, dict) or not values:
            invalid(f'policy.{key}')
        if kind.adapter and not kind.adapter(env, env.company):
            code = 'forbidden'
            raise LiwanAccessRule(code, status=403)
        for field, value in values.items():
            path = f'policy.{key}.{field}'
            if field == 'process_id':
                if value is not None and (type(value) is not int or not 0 < value <= 2147483647):
                    invalid(path)
            elif field == 'threshold':
                if (type(value) not in (float, int) or not 0 <= value < 1e30 or not math.isfinite(value)
                        or env.company.currency_id.round(value) != value):
                    invalid(path)
            elif (field not in ENUMS or not isinstance(value, str) or value not in dict(ENUMS[field])
                  or (field == 'invoice_date_on_post' and key != 'customer_invoice')
                  or (not enabled and ((field == 'approval' and value != 'off') or value == 'create_approve_post'))):
                invalid(path)


class LiwanOSFinancePostingPolicy(models.Model):
    _name = 'liwan.finance.posting.policy'
    _description = 'Finance posting policy'
    _rec_name = 'kind'
    _liwan_scope = 'company'
    _check_company_auto = True

    settings_id = fields.Many2one('liwan.finance.settings', required=True, index=True, ondelete='cascade', check_company=True)
    company_id = fields.Many2one(related='settings_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    kind = fields.Selection(selection='_policy_selection', required=True)
    segregation = fields.Selection(SEGREGATION, default='off', required=True)
    approval = fields.Selection(APPROVAL, default='off', required=True)
    threshold = fields.Monetary(currency_field='currency_id', default=0, required=True)
    process_id = fields.Many2one('liwan.operation.process', check_company=True, ondelete='restrict', index=True)
    invoice_date_on_post = fields.Selection(INVOICE_DATE, default='keep', required=True)

    _unique_kind = models.Constraint('UNIQUE(settings_id, kind)', 'One posting policy per kind and company.')
    _nonnegative = models.Constraint('CHECK(threshold >= 0)', 'The threshold cannot be negative.')

    @api.model
    def _policy_selection(self):
        return [(key, key.replace('_', ' ').title()) for key in self.env['account.move']._liwan_policy_kinds()]

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('Change posting policies through Finance settings.'))

    def write(self, vals):
        raise AccessError(self.env._('Change posting policies through Finance settings.'))

    def unlink(self):
        raise AccessError(self.env._('Change posting policies through Finance settings.'))

    @api.model
    def _liwan_ensure_policy_rows(self, settings):
        missing = self.env['account.move']._liwan_policy_kinds().keys() - set(settings.policy_ids.mapped('kind'))
        if missing:
            super().create([{'settings_id': settings.id, 'kind': key} for key in sorted(missing)])

    def _liwan_update_policy(self, patch, changes):
        for row in self:
            values = {}
            for field, value in patch.get(row.kind, {}).items():
                before = (row.process_id.id or None) if field == 'process_id' else row[field]
                if before == value:
                    continue
                if field == 'process_id' and value:
                    row._liwan_validate_process(self.env['liwan.operation.process'].browse(value))
                changes[f'policy.{row.kind}.{field}'] = (before, value)
                values[field] = value
            if values:
                super(LiwanOSFinancePostingPolicy, row).write(values)

    def _liwan_validate_process(self, process):
        if (not process.exists() or process.company_id != self.company_id or process.purpose != 'work'
                or process.state != 'published' or process.execution_kind != f'finance_{self.kind}'
                or process.finance_source_id):
            invalid(f'policy.{self.kind}.process_id')

    def _liwan_validate_effective(self, local):
        kinds = self.env['account.move']._liwan_policy_kinds()
        if not kinds.keys() <= set(self.mapped('kind')):
            invalid('policy')
        active = local.module_approvals and local.company_id.active
        for row in self:
            if active and row.currency_id != local.company_id.currency_id:
                invalid('branch_policy')
            if row.process_id:
                row._liwan_validate_process(row.process_id)
                if active:
                    row.process_id._liwan_local_process(local.company_id, publish=True)
            if row.approval != 'off' and not row.process_id:
                invalid(f'policy.{row.kind}.process_id')
            if row.segregation == 'create_approve_post' and row.approval == 'off':
                invalid(f'policy.{row.kind}.approval')
            if (active and kinds[row.kind].family == 'payments'
                    and row.settings_id.payment_posting_mode == 'immediate'
                    and (row.segregation != 'off' or row.approval != 'off')):
                invalid('payment_posting_mode')
