# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, MissingError, ValidationError

from .approval_control import lock
from .ir_rule_finance_approval import PREFIX, in_scope, scoped
from odoo.addons.liwan_approval_service.models.common import check_revision
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

REVIEW = 'finance.approvals.review'
RESOLVER = 'finance_reviewers'


def is_finance(kind):
    return isinstance(kind, str) and kind.startswith(PREFIX)


def posting_kind(env, execution_kind):
    kind = env['account.move']._liwan_policy_kinds().get(execution_kind.removeprefix(PREFIX))
    if not kind:
        raise MissingError(env._('This approval process is unavailable.'))
    return kind


def can_read_kind(env, user, company, kind):
    if not env['liwan.access.service']._liwan_has_capability(user, f'finance.{kind.family}.read', company=company):
        return False
    return not kind.adapter or kind.adapter(env['account.move'].with_user(user).env, company)


class FinanceApprovalProcess(models.Model):
    _inherit = 'liwan.operation.process'

    # A mirror is an immutable publication, not an independently editable branch policy.
    finance_source_id = fields.Many2one('liwan.operation.process', readonly=True, copy=False, ondelete='restrict', index='btree_not_null')
    finance_source_revision = fields.Integer(readonly=True, copy=False)
    _finance_publication = models.Constraint(
        'UNIQUE(company_id, finance_source_id, finance_source_revision)',
        'This approval process revision has already been published in this company.',
    )

    @api.model
    def _liwan_finance_scope(self, kind):
        return scoped(self, PREFIX + kind)

    @api.model_create_multi
    def create(self, vals_list):
        if is_finance(self.env.context.get('default_execution_kind')) or any(
            key.startswith('default_finance_source_') for key in self.env.context
        ):
            raise AccessError(self.env._('Finance process bindings cannot be supplied as defaults.'))
        return super().create(vals_list)

    @api.model
    def _operations_feature(self, execution_kind):
        return 'finance.enabled' if is_finance(execution_kind) else super()._operations_feature(execution_kind)

    @api.model
    def _operations_manage_capability(self, execution_kind):
        if not is_finance(execution_kind):
            return super()._operations_manage_capability(execution_kind)
        if not in_scope(self.env, execution_kind):
            raise AccessError(self.env._('Manage approval processes from Finance settings.'))
        return 'finance.setup.manage'

    @api.model
    def _operations_application_kinds(self):
        return (*super()._operations_application_kinds(), *(PREFIX + key for key in self.env['account.move']._liwan_policy_kinds()))

    @api.model
    def _operations_execution_kinds(self):
        kinds = super()._operations_execution_kinds()
        # Publishing and versioning are private to Finance; the generic editor must not offer these actions.
        key = self.env.context.get('_finance_kind')
        if is_finance(key) and in_scope(self.env, key):
            posting_kind(self.env, key)
            return (*kinds, {'key': key, 'label': self.env._('Finance approval')})
        return kinds

    @api.model
    def _operations_reviewer_resolvers(self, execution_kind):
        if is_finance(execution_kind):
            return ({'key': RESOLVER, 'label': self.env._('Finance reviewers'), 'capability': REVIEW},)
        return super()._operations_reviewer_resolvers(execution_kind)

    def _operations_named_review_capability(self):
        return REVIEW if is_finance(self.execution_kind) else super()._operations_named_review_capability()

    def _ineligible_reviewers(self, users):
        refused = super()._ineligible_reviewers(users)
        if is_finance(self.execution_kind):
            kind = posting_kind(self.env, self.execution_kind)
            refused |= users.filtered(lambda u: not can_read_kind(self.env, u, self.company_id, kind))
        return refused

    def _operations_check_publishable(self):
        super()._operations_check_publishable()
        if is_finance(self.execution_kind) and self.purpose != 'work':
            raise ValidationError(self.env._('Choose a Finance work process.'))

    def _liwan_local_process(self, company, publish=False):
        """Resolve an exact publication. Reads and submissions cannot create missing mirrors."""
        self.ensure_one()
        if (not is_finance(self.execution_kind) or self.state != 'published' or self.purpose != 'work'
                or self.finance_source_id):
            raise ValidationError(self.env._('Choose a published Finance approval process.'))
        if company == self.company_id:
            return self
        if self.company_id not in company.with_env(self.env).parent_ids:
            raise ValidationError(self.env._('The process must belong to the governing company.'))
        processes = scoped(self.with_company(company), self.execution_kind)
        local = processes.search([
            ('company_id', '=', company.id), ('finance_source_id', '=', self.id),
            ('finance_source_revision', '=', self.revision), ('state', '=', 'published'),
        ], limit=1)
        if not local and publish:
            steps = [{'name': step.name, 'reviewer_ids': step.reviewer_ids.ids, 'resolver': step.reviewer_resolver or None}
                     for step in self.step_ids.sorted('sequence')]
            local = processes._operations_seed(company, {
                'name': self.name, 'description': self.description, 'purpose': 'work',
                'execution_kind': self.execution_kind, 'stage_approval_mode': self.stage_approval_mode,
                'finance_source_id': self.id, 'finance_source_revision': self.revision,
            }, steps)
        if not local:
            raise ValidationError(self.env._('The approval process has not been published in this branch.'))
        return local

    def _liwan_republish_finance(self, settings_sudo):
        """Only update branches still inheriting this exact active binding; never return descendant data."""
        self.ensure_one()
        branches_sudo = settings_sudo.search([
            ('company_id', 'child_of', self.company_id.id), ('company_id', '!=', self.company_id.id),
            ('company_id.active', '=', True), ('module_approvals', '=', True),
        ], order='company_id')
        for row_sudo in branches_sudo:
            effective_sudo = settings_sudo._liwan_effective(row_sudo.company_id)
            if effective_sudo.company_id == self.company_id and self in effective_sudo.policy_ids.process_id:
                self.with_env(settings_sudo.env)._liwan_local_process(row_sudo.company_id, publish=True)

    @api.model
    def _liwan_finance_settings(self, kind, *, manage=False):
        settings = self.env['liwan.finance.settings']
        company = self.env.company
        descriptor = posting_kind(self.env, PREFIX + kind)
        if not settings._liwan_holds('finance.setup.read') or (descriptor.adapter and not descriptor.adapter(self.env, company)):
            raise AccessError(self.env._('This approval process is unavailable.'))
        settings._liwan_require_module('approvals', company)
        effective = settings._liwan_effective(company)
        if manage:
            if not settings._liwan_can_manage() or effective.company_id != company:
                raise AccessError(self.env._('Only the governing company can manage this approval process.'))
        return effective

    @api.model
    def _liwan_finance_processes(self, kind):
        return self._liwan_finance_scope(kind).search([
            ('company_id', '=', self.env.company.id), ('execution_kind', '=', PREFIX + kind),
            ('finance_source_id', '=', False), ('purpose', '=', 'work'), ('state', '=', 'published'),
        ])

    @api.model
    def _liwan_finance_process(self, kind, process_id):
        process = self._liwan_finance_processes(kind).filtered(lambda p: p.id == process_id)
        if not process:
            raise MissingError(self.env._('This approval process is unavailable.'))
        return process

    @api.model
    def _liwan_default_process(self, kind, revision):
        settings = self._liwan_finance_settings(kind, manage=True)
        lock(settings)
        check_revision(settings, revision)
        if settings.policy_ids.filtered(lambda p: p.kind == kind).process_id:
            msg = 'conflict'
            raise LiwanAccessRule(msg, self.env._('An approval process is already selected.'), status=409)
        name = self.env._('Finance approval')
        process = self._liwan_finance_scope(kind).create({'execution_kind': PREFIX + kind, 'name': name})
        process.action_configure(0, name, '', PREFIX + kind, [{'name': self.env._('Finance review'), 'resolver': RESOLVER}])
        process.action_publish(process.revision)
        self.env['liwan.finance.settings']._liwan_current()._liwan_apply(revision, policy={kind: {'process_id': process.id}})

    @api.model
    def _liwan_edit_process(self, kind, process_id, revision, name, steps, description='', stage_approval_mode=None):
        settings = self._liwan_finance_settings(kind, manage=True)
        lock(settings)
        process = self._liwan_finance_process(kind, process_id)
        lock(process)
        process.action_configure(revision, name, description, PREFIX + kind, steps, purpose='work', stage_approval_mode=stage_approval_mode)
        process.action_publish(process.revision)
        process._liwan_republish_finance(settings)
        return process

    @api.model
    def _liwan_archive_process(self, kind, process_id, revision):
        settings = self._liwan_finance_settings(kind, manage=True)
        lock(settings)
        process = self._liwan_finance_process(kind, process_id)
        lock(process)
        check_revision(process, revision)
        if process in settings.policy_ids.process_id:
            raise ValidationError(self.env._('Remove the process from the posting policy before archiving it.'))
        process.action_archive(revision)
