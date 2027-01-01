# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import contextmanager
from dataclasses import dataclass, field

from odoo import api, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, LockError, ValidationError
from odoo.fields import Command, Domain
from odoo.tools import SQL, ormcache

from .access_service import LiwanAccessRule
from .account_fence import ALL_FIELDS
from .protected_write import marked

BRANCH_POLICY_MARKER = 'liwan_core.branch_policy'
BRANCH_METADATA_MARKER = 'liwan_core.branch_metadata_company'
BRANCH_MODES = ('isolated', 'delegated', 'inherited')
# Layer 1 of the branch policy: one sentence a tenant picks, mapped onto the mode and the
# per-branch inheritance rules. The stored policy stays the only source of truth; the preset
# is derived from it and reads 'custom' as soon as the details no longer match any of them.
BRANCH_PRESET_MODES = {
    'single_company': 'delegated',
    'central_branches': 'inherited',
    'independent_branches': 'delegated',
    'group_of_companies': 'isolated',
}
UNPRESET_ROLE_KEYS = ('employee',)


@dataclass(frozen=True)
class BranchStrictCapabilities:
    """The capability keys a scope's owning application requires in the company whose policy it changes."""
    read: str
    write: str


@dataclass(frozen=True)
class _BranchPolicyProjection:
    actor_id: int
    company_id: int
    mode: str
    rules: dict
    strict_scopes: frozenset[str]
    memo: dict = field(default_factory=dict)


def _require_branch_policy_marker(env):
    if not env.is_superuser() and env.company.id not in env.cr.precommit.data.get(BRANCH_POLICY_MARKER, set()):
        msg = 'use_protected_liwan_access_operation'
        raise AccessError(msg)


class LiwanAccessBranchRule(models.Model):
    _name = 'liwan.access.branch.rule'
    _description = 'LiwanOS Branch Inheritance Rule'
    _liwan_scope = 'company'
    _check_company_auto = True
    _liwan_account_fields = ALL_FIELDS

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    branch_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    inherit = fields.Boolean(default=False)
    role_ids = fields.Many2many('liwan.access.role', 'liwan_access_branch_role_rel', 'rule_id', 'role_id', check_company=True)
    _branch_unique = models.Constraint('UNIQUE(company_id, branch_id)', 'branch rule must be unique')

    @api.constrains('branch_id', 'company_id', 'role_ids')
    def _check_rule(self):
        for rule in self:
            if rule.branch_id == rule.company_id or not rule.branch_id.parent_path.startswith(rule.company_id.parent_path):
                msg = 'invalid_branch'
                raise ValidationError(msg)
            if any(role.type != 'built_in' or role.company_id or not role.assignable for role in rule.role_ids):
                msg = 'invalid_branch_role'
                raise ValidationError(msg)

    @api.model_create_multi
    def create(self, vals_list):
        _require_branch_policy_marker(self.env)
        result = super().create(vals_list)
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result

    def write(self, vals):
        _require_branch_policy_marker(self.env)
        result = super().write(vals)
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result

    def unlink(self):
        _require_branch_policy_marker(self.env)
        result = super().unlink()
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result


class LiwanAccessBranchStrict(models.Model):
    """The company's explicit choice for one application scope; without a row the scope keeps its declared default."""
    _name = 'liwan.access.branch.strict'
    _description = 'LiwanOS Stricter Branch Scope'
    _liwan_scope = 'company'
    _liwan_account_fields = ALL_FIELDS

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    scope = fields.Char(required=True)
    enabled = fields.Boolean(required=True, default=True)
    _scope_unique = models.Constraint('UNIQUE(company_id, scope)', 'strict scope must be unique')

    @api.model_create_multi
    def create(self, vals_list):
        _require_branch_policy_marker(self.env)
        result = super().create(vals_list)
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result

    def write(self, vals):
        _require_branch_policy_marker(self.env)
        result = super().write(vals)
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result

    def unlink(self):
        _require_branch_policy_marker(self.env)
        result = super().unlink()
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result


class LiwanBranchAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_membership_company_ids(self, user=None):
        """Stored, active memberships in the rollback-cleared transaction memo.

        Native _get_company_ids is process-cached and can retain a grant computed
        inside a rolled-back savepoint. Read native identity metadata separately
        from attachment targets; this environment never authorizes the target file.
        """
        user = user or self.env.user
        cache = self._liwan_branch_cache()
        key = ('membership', self.env.uid, self.env.su, user.id)
        if key not in cache:
            metadata = self.with_context(allowed_company_ids=[], active_test=False,
                                         liwan_attachment_target_check=False)
            try:
                target_ids = set(metadata.env['res.users'].browse(user.id).company_ids.ids)
                if not self.env.su:
                    target_ids &= set(metadata.env.user.company_ids.ids)
                # Searched, not read: the company record rule hides an archived company, so reading one
                # would fail the whole list instead of leaving that company out.
                companies = metadata.env['res.company'].with_context(active_test=True).search([('id', 'in', sorted(target_ids))])
                cache[key] = tuple(sorted(companies.ids))
            except AccessError:
                cache[key] = ()
        return list(cache[key])

    @api.model
    def _liwan_descendant_memberships(self, user=None):
        user = user or self.env.user
        root = self.env.company
        memberships = sorted(set(self._liwan_membership_company_ids(user))
                             & set(self._liwan_membership_company_ids()))
        companies = self.env['res.company'].with_context(allowed_company_ids=memberships).browse(memberships)
        return companies.filtered(
            lambda company: company != root and company.parent_path.startswith(root.parent_path),
        ).sorted('id')

    @api.model
    def _liwan_branch_policy_projection(self, user=None):
        frame = getattr(self.env.cr, '_liwan_branch_policy_projection', None)
        if (frame is not None and not self.env.su and frame.actor_id == self.env.uid
                and (user is None or user.id == frame.actor_id) and frame.company_id == self.env.company.id):
            return frame
        return None

    @contextmanager
    def _liwan_project_branch_policy(self, mode, changes, strict_scopes):
        # Server-only frame; never lend proposed grants to a live capability or scope memo.
        cr = self.env.cr
        previous = getattr(cr, '_liwan_branch_policy_projection', None)
        cr._liwan_branch_policy_projection = _BranchPolicyProjection(
            self.env.uid, self.env.company.id, mode, {item['id']: item for item in changes}, frozenset(strict_scopes),
        )
        try:
            yield
        finally:
            if previous is None:
                del cr._liwan_branch_policy_projection
            else:
                cr._liwan_branch_policy_projection = previous

    @api.model
    def _liwan_branch_company_allowed(self, user, company):
        root = self.env.company
        if company.id not in self._liwan_membership_company_ids(user):
            return False
        if company == root:
            return True
        frame = self._liwan_branch_policy_projection(user)
        mode = frame.mode if frame is not None else root.liwan_branch_access_mode
        return mode != 'isolated' and company in self._liwan_descendant_memberships(user)

    @api.model
    def _liwan_effective_capability_keys(self, user, company):
        """The capability keys USER effectively holds in COMPANY: a denied company contributes nothing.

        Keys can exist in dormant assignment rows even when the policy denies the company, so the composition is
        read only where the live policy allows it.
        """
        if not self._liwan_branch_company_allowed(user, company):
            return set()
        return self._liwan_capability_keys(user, company=company)

    @api.model
    def _liwan_holds_in_every_branch(self, holds, leave_out=None):
        """Whether the caller holds a right in the root of the working company and in every active branch below it.

        For an answer that covers them all. A company the caller is no member of refuses too. Each company is judged by the
        live branch policy, in a session of the company itself (a role held there, in every mode) or of one above it (an
        inherited role, which the company's own session does not know).

        :param holds: ``holds(access, company)`` answers for one company; ``access`` is this service in the session to ask.
        :param leave_out: active branches the answer does not cover: neither the right nor the membership is asked there.
        """
        root = self.env.company.root_id
        if root.id not in self._liwan_membership_company_ids():
            return False
        leave_out = self.env['res.company'] if leave_out is None else leave_out
        companies = (self.with_company(root)._liwan_descendant_memberships() | root) - leave_out
        return (companies | leave_out)._all_branches_selected() and all(
            any(
                holds(self.with_context(allowed_company_ids=(session | company).ids), company)
                for session in company.parent_ids & companies
            ) for company in companies
        )

    @api.model
    def _liwan_inherited_capability_keys(self, user, company):
        return {key for _, key in self._liwan_inherited_grants(user, company)}

    @api.model
    def _liwan_inherited_grants(self, user, company):
        root = self.env.company
        if company == root:
            return []
        frame = self._liwan_branch_policy_projection(user)
        mode = frame.mode if frame is not None else root.liwan_branch_access_mode
        if mode != 'inherited' or not self._liwan_branch_company_allowed(user, company):
            return []
        change = frame.rules.get(company.id) if frame is not None else None
        if change is not None:
            if not change['inherit'] or not change['role_ids']:
                return []
            selection = SQL('role.id = ANY(%s)', change['role_ids'])
        else:
            # An omitted row keeps its stored selection and opt-out.
            self.env['liwan.access.branch.rule'].flush_model(['company_id', 'branch_id', 'inherit', 'role_ids'])
            selection = SQL('''
                role.id IN (
                    SELECT selected.role_id
                      FROM liwan_access_branch_rule rule
                      JOIN liwan_access_branch_role_rel selected ON selected.rule_id = rule.id
                     WHERE rule.company_id = %s AND rule.branch_id = %s AND rule.inherit
                )
            ''', root.id, company.id)
        self.env['liwan.access.role'].flush_model(['active', 'assignable', 'type', 'company_id'])
        grants = self._liwan_assignment_grants(user, root, eligibility=SQL('''
            role.active AND role.assignable AND role.type = 'built_in' AND role.company_id IS NULL AND %s
        ''', selection))
        enabled = frame.strict_scopes if frame is not None else self._liwan_branch_strict_enabled()
        return self._liwan_branch_strict_narrow(grants, enabled)

    @api.model
    def _liwan_branch_strict_definitions(self):
        """Scope key to (covered key prefix, prefixes left to another scope); each application adds its own."""
        return {}

    @api.model
    def _liwan_branch_strict_capabilities(self):
        """Scope key to the capabilities its owning application requires; Core names no application capability.

        A scope no application declares here is core-owned and administered by the branch policy admin.
        """
        return {}

    @api.model
    def _liwan_branch_strict_default_scopes(self):
        """Scope keys that are strict while the company has made no choice; each application adds its own."""
        return set()

    @api.model
    def _liwan_branch_strict_enabled(self):
        """The scopes in effect: the company's explicit choice, else the default the owning application declares."""
        defaults = self._liwan_branch_strict_default_scopes()
        if not defaults <= set(self._liwan_branch_strict_definitions()):
            msg = 'strict_default_scope_invalid'
            raise ValidationError(msg)
        self.env['liwan.access.branch.strict'].flush_model(['company_id', 'scope', 'enabled'])
        self.env.cr.execute(
            'SELECT scope, enabled FROM liwan_access_branch_strict WHERE company_id = %s', [self.env.company.id])
        choices = dict(self.env.cr.fetchall())
        return {scope for scope in defaults | set(choices) if choices.get(scope, True)}

    @api.model
    def _liwan_branch_strict_narrow(self, grants, enabled):
        """Drop the inherited grants a stricter scope keeps out; it only ever narrows."""
        blocked = tuple(prefixes for scope, prefixes in self._liwan_branch_strict_definitions().items() if scope in enabled)
        return [(role, key) for role, key in grants
                if not any(key.startswith(covered) and not key.startswith(left) for covered, left in blocked)]

    @api.model
    def _liwan_require_branch_strict_access(self, scope, *, write):
        """Authorize one read or write of ``scope``'s switch in the working company, whose policy it is.

        The scope's owning application supplies the capability keys, so Core names no application
        capability; a scope no application declares is core-owned and administered by the branch policy
        admin. The working company is the policy company: a grant held only in a branch never authorizes
        its parent's switch.
        """
        if scope not in self._liwan_branch_strict_definitions():
            msg = 'invalid'
            raise LiwanAccessRule(msg, field='scope')
        capabilities = self._liwan_branch_strict_capabilities().get(scope)
        if capabilities is None:
            self._liwan_require_branch_admin()
        else:
            self._liwan_require_capability(capabilities.write if write else capabilities.read)

    @api.model
    def _liwan_branch_strict_switch(self, scope):
        """The switch of ``scope`` in effect; the caller has already authorized reading or writing it."""
        return {'scope': scope, 'enabled': scope in self._liwan_branch_strict_enabled()}

    @api.model
    def _liwan_branch_strict_state(self, scope):
        """The switch of ``scope``, readable only where its owner's read capability is held."""
        self._liwan_require_branch_strict_access(scope, write=False)
        return self._liwan_branch_strict_switch(scope)

    @api.model
    def _liwan_set_branch_strict(self, scope, enabled):
        """Switch one scope in the working company under the capability its owning addon names."""
        self._liwan_require_branch_strict_access(scope, write=True)
        if type(enabled) is not bool:
            msg = 'invalid'
            raise LiwanAccessRule(msg, field='enabled')
        root = self.env.company
        self._liwan_lock_branch_policy()
        before = sorted(self._liwan_branch_strict_enabled())
        if enabled == (scope in before):
            return self._liwan_branch_strict_switch(scope)
        if not enabled:
            self._liwan_assert_branch_policy_self_grant(
                self._liwan_descendant_memberships(), mode=root.liwan_branch_access_mode,
                strict_scopes=set(before) - {scope},
            )
        # Before the row: the lock leaves a request that waited for it with its older snapshot, so a first choice made
        # meanwhile must fail here, where the request is replayed, and not on the unique constraint of the row.
        self._liwan_bump_policy(root)
        Strict = self.env['liwan.access.branch.strict']
        with marked(self.env, {BRANCH_POLICY_MARKER: {root.id}}):
            row = Strict.search([('company_id', '=', root.id), ('scope', '=', scope)])
            if row:
                row.write({'enabled': enabled})
            else:
                Strict.create({'company_id': root.id, 'scope': scope, 'enabled': enabled})
        after = sorted(self._liwan_branch_strict_enabled())
        self.env['liwan.access.audit']._liwan_log(
            'branch.policy_changed', root, before={'strict_scopes': before}, after={'strict_scopes': after},
            actor=self.env.user)
        return self._liwan_branch_strict_switch(scope)

    @api.model
    def _liwan_assert_branch_policy_self_grant(self, branches, *, mode, strict_scopes, changes=()):
        """Compare the actor's effective keys in each descendant under the whole proposal."""
        if self.env.su or not branches:
            return
        company = self.env.company
        tenant_root = self._liwan_policy_company(company)
        if tenant_root != company:
            # The branch policy lock does not serialize writes to a distinct tenant root.
            # Take the row lock before using its policy; a stale snapshot must be retried.
            try:
                tenant_root.lock_for_update(allow_referencing=True)
            except LockError as error:
                msg = 'concurrent self-grant policy change; retry transaction'
                raise ConcurrencyError(msg) from error
            tenant_root.invalidate_recordset(['liwan_self_grant_policy', 'liwan_access_policy_version'])
        if self._liwan_policy_values(company).self_grant == 'allowed':
            return

        actor = self.env.user
        baseline = self._liwan_self_grant_baseline()

        before = {branch.id: self._liwan_effective_capability_keys(actor, branch) for branch in branches}
        with self._liwan_project_branch_policy(mode, changes, strict_scopes):
            for branch in branches:
                gained = self._liwan_effective_capability_keys(actor, branch) - before[branch.id]
                elevated = gained - baseline
                if elevated:
                    grants = self._liwan_assignment_grants(actor, branch) + self._liwan_inherited_grants(actor, branch)
                    roles = {role for role, key in grants if key in elevated}
                    self._liwan_raise_self_grant(elevated, roles, branch=branch)

    @api.model
    def _liwan_capability_company_ids(self, keys, match='all'):
        if not keys or match not in ('all', 'any'):
            return [self.env.company.id]
        user = self.env.user
        candidates = self.env.company | self._liwan_descendant_memberships()
        return [company.id for company in candidates if self._liwan_branch_company_allowed(user, company)
                and (all if match == 'all' else any)(
                    self._liwan_has_capability(user, key, company=company) for key in keys)]

    @api.model
    def _liwan_scoped_company_ids(self):
        scopes = self.env.context.get('liwan_capability_scope')
        cache = self._liwan_branch_cache()
        cache_key = ('scope', self.env.uid, self.env.su, self.env.company.id, scopes)
        if cache_key not in cache:
            cache[cache_key] = tuple(self._liwan_compute_scoped_company_ids(scopes))
        return list(cache[cache_key])

    @api.model
    def _liwan_compute_scoped_company_ids(self, scopes):
        # Cached environments must not preserve even the home baseline after an
        # inverse membership removal in this transaction.
        if not self.env.su and self.env.company.id not in self._liwan_membership_company_ids():
            return []
        if not scopes:
            return [self.env.company.id]
        companies = None
        for keys, match, *kind in scopes:
            granted = set(self._liwan_capability_company_ids(keys, match))
            if kind == ['contextual_read']:
                granted.add(self.env.company.id)
            companies = granted if companies is None else companies & granted
        return sorted(companies)

    @api.model
    def _liwan_operation_capability_company_ids(self, key, user=None):
        """Filter an existing operation scope; never declare or expand one.

        Recheck the exact key in each owning company, including contextual scopes whose
        current-company baseline carries no company-wide capability grant.
        """
        user = user or self.env.user
        return [company.id for company in self.env['res.company'].browse(self._liwan_scoped_company_ids())
                if self._liwan_has_capability(user, key, company=company)]

    @api.model
    def _liwan_has_operation_capability(self, user, key):
        return bool(self._liwan_operation_capability_company_ids(key, user=user))

    @api.model
    @ormcache()
    def _liwan_group_xmlid_generation(self):
        """Opaque invalidation token sharing the stock XMLID lookup cache's lifetime.

        The registry caches no authorization data here; projections stay in the transaction memo.
        """
        return object()

    @api.model
    def _liwan_model_company_ids(self, model_name, operation):
        """Project native ACLs onto fresh per-company capability groups, never the global union.

        The request capability gate selects candidate companies; native ACLs select the operation.
        Native grants for unmanaged identities are retained only in their current home company;
        managed identities retain the internal-user baseline in the current company. Descendants require
        an actual capability group whose native ACL (including native implications) grants the operation.
        """
        candidates = self._liwan_scoped_company_ids()
        if operation != 'read' and any(
            gate[2:] == ('contextual_read',) for gate in (self.env.context.get('liwan_capability_scope') or ())
        ):
            candidates = [company_id for company_id in candidates if company_id == self.env.company.id]
        if not candidates:
            return []
        access = self.env['ir.model.access']._get_access_groups(model_name, operation)
        definitions = self.env['res.groups']._get_group_definitions()
        xmlid_generation = self._liwan_group_xmlid_generation()
        cache = self._liwan_branch_cache()
        cache_key = ('model', self.env.uid, self.env.su, self.env.company.id,
                     tuple(candidates), model_name, operation, access, definitions, xmlid_generation)
        if cache_key in cache:
            return list(cache[cache_key])
        # XMLID writes clear the stock lookup cache even when group definitions stay unchanged.
        catalog_key = ('catalog', definitions, xmlid_generation)
        if catalog_key not in cache:
            # Permission catalog is our security metadata; no elevated ORM or stock SQL.
            self.env['liwan.access.permission'].flush_model(['key', 'group_xmlid'])
            metadata = self.env['ir.model.data']
            metadata.flush_model(['module', 'name', 'model', 'res_id'])
            self.env.cr.execute('SELECT key, group_xmlid FROM liwan_access_permission')
            group_by_key = {}
            for key, xmlid in self.env.cr.fetchall():
                model, group_id = metadata._xmlid_to_res_model_res_id(xmlid, raise_if_not_found=False)
                if model != 'res.groups' or not group_id:
                    msg = f'Invalid permission group XMLID: {xmlid}'
                    raise ValueError(msg)
                group_by_key[key] = group_id
            group_ids = set(group_by_key.values())
            if group_ids != set(self.env['res.groups'].browse(sorted(group_ids)).exists().ids):
                msg = 'Permission catalog references a missing group'
                raise ValueError(msg)
            cache[catalog_key] = group_by_key
        group_by_key = cache[catalog_key]
        internal = self.env.ref('base.group_user').id
        managed, main_company_id = self._liwan_identity_management_state(self.env.user)
        allowed = []
        for company in self.env['res.company'].browse(candidates):
            groups = [group_by_key[key] for key in self._liwan_capability_keys(company=company)
                      if group_by_key.get(key)]
            projected = set(definitions.get_superset_ids(groups)) | set(groups)
            if company == self.env.company:
                projected.add(internal)
                if not managed and company.id == main_company_id:
                    # Legacy applications can authorize native roles without making their
                    # permission groups imply those roles. Preserve that identity's native
                    # ACLs only in its home company, as legacy capability fallback does.
                    projected.update(self.env.user._get_group_ids())
            if access.matches(projected):
                allowed.append(company.id)
        cache[cache_key] = tuple(allowed)
        return allowed

    @api.model
    def _liwan_require_branch_admin(self):
        self._liwan_require_capability('access.users.assign_roles')
        self._liwan_require_capability('access.roles.read')

    @api.model
    def _liwan_selected_branch_role_ids(self, branches, user=None):
        selected = {branch.id: [] for branch in branches}
        if user:
            for branch in branches:
                with marked(self.env, {BRANCH_METADATA_MARKER: {branch.id}}):
                    selected[branch.id] = self.env['liwan.access.assignment'].with_context(active_test=False).search([
                        ('user_id', '=', user.id), ('company_id', '=', branch.id),
                    ]).role_id.ids
        else:
            rules = self.env['liwan.access.branch.rule'].search([
                ('company_id', '=', self.env.company.id), ('branch_id', 'in', branches.ids),
            ])
            selected.update({rule.branch_id.id: rule.with_context(active_test=False).role_ids.ids for rule in rules})
        return selected

    @api.model
    def _liwan_branch_role_catalog(self, branches=None, *, selected=None, offered=None):
        """The roles a branch may hold: of the built-in ones, those OFFERED (a domain, all by default) and the SELECTED."""
        selected = selected or {}

        def dump(role):
            return {'id': role.id, 'key': role.key, 'name': {'ar': role.name_ar, 'en': role.name_en or None},
                    'company_id': role.company_id.id or None, 'active': role.active}

        Role = self.env['liwan.access.role'].with_context(active_test=False)
        retained_ids = sorted({role_id for role_ids in selected.values() for role_id in role_ids})
        available = Domain('active', '=', True) & (offered or Domain.TRUE)
        builtins = Role.search(Domain([
            ('assignable', '=', True), ('type', '=', 'built_in'), ('company_id', '=', False),
        ]) & (available | Domain('id', 'in', retained_ids)))
        result = [dump(role) for role in builtins]
        for branch in branches or self.env['res.company']:
            with marked(self.env, {BRANCH_METADATA_MARKER: {branch.id}}):
                roles = Role.search([
                    ('assignable', '=', True), ('type', '=', 'custom'), ('company_id', '=', branch.id),
                    '|', ('active', '=', True), ('id', 'in', selected.get(branch.id, [])),
                ])
                result.extend(dump(role) for role in roles)
        return result

    @api.model
    def _liwan_branch_policy_version(self):
        return f'b{self.env.company.id}-v{self.env.company.liwan_access_policy_version}'

    @api.model
    def _liwan_branch_policy(self):
        self._liwan_require_branch_admin()
        rules = self.env['liwan.access.branch.rule'].search([('company_id', '=', self.env.company.id)])
        by_branch = {rule.branch_id.id: rule for rule in rules}
        branches = self._liwan_descendant_memberships()
        selected = self._liwan_selected_branch_role_ids(branches)
        items = [{'id': branch.id, 'name': branch.name,
                  'inherit': bool(by_branch.get(branch.id) and by_branch[branch.id].inherit),
                  'role_ids': selected[branch.id]}
                 for branch in branches]
        mode = self.env.company.liwan_branch_access_mode
        return {'version': self._liwan_branch_policy_version(), 'mode': mode,
                'preset': self._liwan_derive_branch_preset(mode, items),
                'strict_scopes': sorted(self._liwan_branch_strict_enabled()), 'branches': items,
                'roles': self._liwan_branch_role_catalog(selected=selected, offered=self._liwan_offered_role_domain())}

    @api.model
    def _liwan_preset_role_ids(self):
        """The parent's management roles: every assignable built-in role except the plain employee."""
        return self.env['liwan.access.role'].search([
            ('type', '=', 'built_in'), ('company_id', '=', False), ('assignable', '=', True),
            ('key', 'not in', UNPRESET_ROLE_KEYS),
        ]).ids

    @api.model
    def _liwan_derive_branch_preset(self, mode, branches):
        if mode == 'inherited':
            managed = set(self._liwan_preset_role_ids())
            matches = all(branch['inherit'] and set(branch['role_ids']) == managed for branch in branches)
            return 'central_branches' if matches else 'custom'
        if any(branch['inherit'] or branch['role_ids'] for branch in branches):
            return 'custom'
        if mode == 'isolated':
            return 'group_of_companies'
        return 'independent_branches' if branches else 'single_company'

    @api.model
    def _liwan_apply_branch_preset(self, expected, preset):
        """Write a preset through the one protected policy operation; it never bypasses it."""
        self._liwan_require_branch_admin()
        if not isinstance(preset, str) or preset not in BRANCH_PRESET_MODES:
            msg = 'invalid'
            raise LiwanAccessRule(msg, field='preset')
        self._liwan_check_branch_version(expected)
        branches = self._liwan_descendant_memberships()
        if preset == 'single_company' and branches:
            msg = 'invalid'
            raise LiwanAccessRule(msg, 'a company with branches cannot use the single company preset', field='preset')
        central = preset == 'central_branches'
        role_ids = self._liwan_preset_role_ids() if central else []
        changes = [{'id': branch.id, 'inherit': central, 'role_ids': role_ids} for branch in branches]
        return self._liwan_write_branch_policy(BRANCH_PRESET_MODES[preset], changes, branches)

    @api.model
    def _liwan_lock_branch_policy(self):
        self._liwan_lock_company(self.env.company)
        self.env.invalidate_all()
        self._liwan_clear_branch_cache()

    @api.model
    def _liwan_check_branch_version(self, expected, user=None):
        self._liwan_lock_branch_policy()
        self._liwan_require_branch_admin()
        current = self._liwan_user_branch_version(user) if user else self._liwan_branch_policy_version()
        if not isinstance(expected, str) or expected != current:
            msg = 'conflict'
            raise LiwanAccessRule(msg, 'branch access was changed', status=409,
                                   details={'current_version': current})

    @api.model
    def _liwan_parse_branch_changes(self, changes, branches, *, inheritance=False, user=None):
        if not isinstance(changes, list):
            msg = 'invalid'
            raise LiwanAccessRule(msg, field='branches')
        selected = self._liwan_selected_branch_role_ids(branches, user=user)
        catalog = self._liwan_branch_role_catalog(None if inheritance else branches, selected=selected)
        allowed_roles = {role['id']: role for role in catalog}
        seen = set()
        for item in changes:
            fields = {'id', 'role_ids', 'inherit'} if inheritance else {'id', 'role_ids'}
            if not isinstance(item, dict) or set(item) != fields:
                msg = 'invalid'
                raise LiwanAccessRule(msg, field='branches')
            branch_id = item['id']
            role_ids = item['role_ids']
            if (type(branch_id) is not int or branch_id not in branches.ids or branch_id in seen
                    or not isinstance(role_ids, list) or any(type(role_id) is not int for role_id in role_ids)
                    or len(set(role_ids)) != len(role_ids) or not set(role_ids) <= set(allowed_roles)
                    or any(allowed_roles[role_id]['company_id'] not in (None, branch_id)
                           or (not allowed_roles[role_id]['active'] and role_id not in selected.get(branch_id, []))
                           for role_id in role_ids if role_id in allowed_roles)
                    or (inheritance and type(item['inherit']) is not bool)):
                msg = 'invalid'
                raise LiwanAccessRule(msg, 'invalid branch or role', field='branches')
            seen.add(branch_id)
        return changes

    @api.model
    def _liwan_update_branch_policy(self, expected, mode, changes):
        self._liwan_require_branch_admin()
        self._liwan_check_branch_version(expected)
        return self._liwan_write_branch_policy(mode, changes, self._liwan_descendant_memberships())

    @api.model
    def _liwan_write_branch_policy(self, mode, changes, branches):
        """Validate, project and write under the checked policy lock."""
        if mode not in BRANCH_MODES:
            msg = 'invalid'
            raise LiwanAccessRule(msg, field='mode')
        changes = self._liwan_parse_branch_changes(changes, branches, inheritance=True)
        before = self._liwan_branch_policy()
        self._liwan_assert_branch_policy_self_grant(branches, mode=mode, changes=changes,
                                                  strict_scopes=before['strict_scopes'])
        root = self.env.company
        Rule = self.env['liwan.access.branch.rule']
        with marked(self.env, {BRANCH_POLICY_MARKER: {root.id}}):
            root.write({'liwan_branch_access_mode': mode})
            for item in changes:
                rule = Rule.search([('company_id', '=', root.id), ('branch_id', '=', item['id'])], limit=1)
                vals = {'inherit': item['inherit'], 'role_ids': [Command.set(item['role_ids'])]}
                if rule:
                    rule.write(vals)
                else:
                    Rule.create({'company_id': root.id, 'branch_id': item['id'], **vals})
        self._liwan_bump_policy(root)
        after = self._liwan_branch_policy()
        self.env['liwan.access.audit']._liwan_log('branch.policy_changed', root, before=before, after=after)
        return after

    @api.model
    def _liwan_user_branch_version(self, user):
        return f'{self._liwan_branch_policy_version()}-u{user.id}-r{user.liwan_access_version}'

    @api.model
    def _liwan_user_branch_access(self, user):
        self._liwan_require_branch_admin()
        self._liwan_assert_user_scope(user)
        branches = self._liwan_descendant_memberships() & user.company_ids
        selected = self._liwan_selected_branch_role_ids(branches, user=user)
        items = [{'id': branch.id, 'name': branch.name, 'role_ids': selected[branch.id]} for branch in branches]
        return {'version': self._liwan_user_branch_version(user), 'branches': items,
                'roles': self._liwan_branch_role_catalog(branches, selected=selected, offered=self._liwan_offered_role_domain())}

    @api.model
    def _liwan_update_user_branch_access(self, user, expected, changes):
        self._liwan_require_branch_admin()
        self._liwan_assert_user_scope(user)
        self._liwan_check_branch_version(expected, user=user)
        branches = self._liwan_descendant_memberships() & user.company_ids
        changes = self._liwan_parse_branch_changes(changes, branches, user=user)
        if user.has_group('liwan_core.group_vendor_support'):
            msg = 'protected_user'
            raise LiwanAccessRule(msg, status=403)
        before = self._liwan_user_branch_access(user)
        for item in sorted(changes, key=lambda change: change['id']):
            branch = branches.browse(item['id'])
            self._liwan_lock_company(branch)
            with marked(self.env, {BRANCH_METADATA_MARKER: {branch.id}}):
                Assignment = self.env['liwan.access.assignment']
                existing = Assignment.search([('user_id', '=', user.id), ('company_id', '=', branch.id)])
                role_ids = set(item['role_ids'])
                old_role_ids = set(existing.role_id.ids)
                removed = existing.filtered(lambda assignment: assignment.role_id.id not in role_ids)
                future_admin = any('access.users.assign_roles' in role.permission_ids.mapped('key')
                                   for role in self.env['liwan.access.role'].browse(list(role_ids)))
                removed_admin = any('access.users.assign_roles' in assignment.role_id.permission_ids.mapped('key')
                                    for assignment in removed)
                if removed_admin and not future_admin:
                    self._liwan_assert_admin_survives(branch, excluding_user=user)
                removed._liwan_access_unlink()
                for role_id in role_ids - old_role_ids:
                    Assignment._liwan_access_create({
                        'user_id': user.id, 'company_id': branch.id, 'role_id': role_id,
                    })
        self._liwan_bump_policy(self.env.company)
        after = self._liwan_user_branch_access(user)
        self.env['liwan.access.audit']._liwan_log('user.branch_roles_changed', user, before=before, after=after)
        return after
