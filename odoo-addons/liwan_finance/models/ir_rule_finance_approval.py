# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

FINANCE_SCOPE = object()
PREFIX = 'finance_'
APPROVAL_GROUPS = (
    'setup_read', 'setup_manage', 'approvals_review', 'invoices_read', 'invoices_manage',
    'entries_read', 'entries_manage', 'payments_read', 'payments_manage',
)


def scoped(records, execution_kind):
    return records.with_context(_finance_approval=FINANCE_SCOPE, _finance_kind=execution_kind)


def in_scope(env, execution_kind):
    return env.context.get('_finance_approval') is FINANCE_SCOPE and env.context.get('_finance_kind') == execution_kind


# Negative relational domains must classify *all* rows, including those whose
# parent is invisible under the very same fence. Normal `any` loses such rows.
PATHS = {
    'liwan.operation.process': (),
    'liwan.operation.process.step': ('process_id',),
    'liwan.operation.request': (),
    'liwan.operation.event': ('request_id',),
    'tier.definition': ('operations_process_id',),
    'tier.review': ('definition_id', 'operations_process_id'),
}


def _through(path, domain):
    for relation in reversed(path):
        domain = Domain(relation, 'any!', domain)
    return domain


class FinanceApprovalRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _finance_other_workflows(self, model_name, mode):
        """Adding Finance ACLs must not, by itself, open the shared engine's other applications."""
        groups = set(self.env.user._get_group_ids())
        for key in APPROVAL_GROUPS:
            group = self.env.ref(f'liwan_finance.group_cap_finance_{key}', raise_if_not_found=False)
            if group:
                groups.discard(group.id)
        return self.env['ir.model.access']._get_access_groups(model_name, mode).matches(groups)

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if self.env.su or model_name not in PATHS:
            return domain
        path = PATHS[model_name]
        # No Operations grant (even monitoring), generic tier access or export
        # opens Finance evidence. Only the owning workflow sets this identity.
        if self._finance_other_workflows(model_name, mode):
            domain &= ~_through(path, Domain('execution_kind', '=like', r'finance\_%'))
        else:
            domain = Domain.FALSE
        kind = self.env.context.get('_finance_kind')
        if in_scope(self.env, kind) and kind and kind.startswith(PREFIX):
            exact = Domain('execution_kind', '=', kind) & Domain('company_id', '=', self.env.company.id)
            if model_name in ('liwan.operation.request', 'liwan.operation.event'):
                target = self.env.context.get('_finance_target')
                if not target:
                    return domain
                exact &= Domain(target[0], '=', target[1])
            domain |= _through(path, exact)
        return domain
