# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Offline restore quarantine. No switch, release, authority remap or cleanup is provided here.

Owner facts are process-local typed objects, never operator-report output. Owning
addons extend both hooks cooperatively and validate their facts themselves.
"""
from dataclasses import dataclass
from uuid import UUID

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.http import request

from .entitlement_service import POLICY_FIELDS

TENANT_MARKER = 'liwan.control.tenant_id'
RESTORE_FIELDS = frozenset({
    'restore_hold', 'restore_tenant_id', 'restore_database_uuid',
    'restore_operation_id', 'restore_candidate_id',
})
REQUIRED_CHECKS = frozenset({'financial', 'ai', 'account_authority', 'bound_candidate', 'session_lineage'})


@dataclass(frozen=True)
class RestoreBinding:
    tenant_id: str
    database_uuid: str
    operation_id: str
    candidate_id: str


@dataclass(frozen=True)
class PlatformRestoreFacts:
    binding: RestoreBinding
    policy_revision: int
    quota_revision: int
    commercial_revision: int
    ai_paid_total: int
    policy: tuple
    owner_facts: tuple


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _freeze(value):
    if isinstance(value, dict):
        return tuple((key, _freeze(item)) for key, item in sorted(value.items()))
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


class LiwanRestoreProfile(models.Model):
    _inherit = 'liwan.tenant.profile'

    restore_hold = fields.Boolean(default=False, required=True, copy=False, readonly=True)
    restore_tenant_id = fields.Char(copy=False, readonly=True)
    restore_database_uuid = fields.Char(copy=False, readonly=True)
    restore_operation_id = fields.Char(copy=False, readonly=True)
    restore_candidate_id = fields.Char(copy=False, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if (any(RESTORE_FIELDS.intersection(vals) for vals in vals_list)
                or any(self.env.context.get(f'default_{name}') for name in RESTORE_FIELDS)):
            raise AccessError(self.env._('Restore state is written only by a trusted offline restore.'))
        # Stock expands persisted ir.default values after this override. Supply
        # every protected field explicitly so no default can create a hold.
        empty_restore = dict.fromkeys(RESTORE_FIELDS, False)
        return super().create([{**vals, **empty_restore} for vals in vals_list])

    def write(self, vals):
        if RESTORE_FIELDS.intersection(vals):
            raise AccessError(self.env._('Restore state is written only by a trusted offline restore.'))
        return super().write(vals)

    def _liwan_restore_require_operator(self):
        self.ensure_one()
        # sudo retains the request's uid. Neither a context flag nor an HTTP
        # session, including a root session, grants this offline operation.
        if not self.env.user._is_superuser() or request:
            raise AccessError(self.env._('A trusted offline restore operator is required.'))

    def _liwan_restore_validate_binding(self, binding):
        self._liwan_restore_require_operator()
        if type(binding) is not RestoreBinding or not all(_uuid(value) for value in (
            binding.tenant_id, binding.database_uuid, binding.operation_id, binding.candidate_id,
        )):
            raise ValidationError(self.env._('Restore binding must contain canonical tenant, database, operation and candidate UUIDs.'))
        parameters = self.env['ir.config_parameter']
        if (parameters.get_param(TENANT_MARKER) != binding.tenant_id
                or parameters.get_param('database.uuid') != binding.database_uuid):
            raise ValidationError(self.env._('Restore tenant or database identity is missing or differs from the operator binding.'))
        if self.restore_hold and self._liwan_restore_stored_binding() != binding:
            raise ValidationError(self.env._('The held restore belongs to another binding.'))

    def _liwan_restore_stored_binding(self):
        self.ensure_one()
        return RestoreBinding(self.restore_tenant_id, self.restore_database_uuid, self.restore_operation_id, self.restore_candidate_id)

    def _liwan_restore_begin_hold(self, binding):
        """Quarantine a validated copy and revoke its restored sessions, atomically.

        This does not prove cross-copy session lineage: the owner hook must also
        prove sessions cannot match the current copy before any future release.
        """
        self._liwan_restore_require_operator()
        with self.env.cr.savepoint():
            locked = self._liwan_lock()
            locked._liwan_restore_validate_binding(binding)
            if locked.restore_hold:
                return False
            super(LiwanRestoreProfile, locked).write({
                'restore_hold': True,
                'restore_tenant_id': binding.tenant_id,
                'restore_database_uuid': binding.database_uuid,
                'restore_operation_id': binding.operation_id,
                'restore_candidate_id': binding.candidate_id,
            })
            users = self.env['res.users'].with_context(active_test=False).search([])
            for user in users:
                user._liwan_access_write({'liwan_session_version': user.liwan_session_version + 1}, 'access.users.disable')
            users.flush_recordset(['liwan_session_version'])
            locked.flush_recordset(list(RESTORE_FIELDS))
        return True

    def _liwan_restore_policy_facts(self):
        self.ensure_one()
        # Includes lifecycle, trial, limits, support permission and writer
        # revisions. Exporting never applies policy or settles/reset counters.
        return tuple((key, _freeze(self[key])) for key in sorted(POLICY_FIELDS))

    def _liwan_restore_export_facts(self, binding):
        """Process-local platform snapshot plus independent typed owner facts."""
        self._liwan_restore_validate_binding(binding)
        owners = self._liwan_restore_owner_facts(binding)
        if not isinstance(owners, dict) or not all(isinstance(key, str) for key in owners):
            raise ValidationError(self.env._('Restore owner facts must be named by their owning subsystem.'))
        return PlatformRestoreFacts(
            binding=binding, policy_revision=self.policy_revision, quota_revision=self.quota_revision,
            commercial_revision=self.commercial_valid_until_revision, ai_paid_total=self.ai_paid_total,
            policy=self._liwan_restore_policy_facts(), owner_facts=tuple(sorted(owners.items())),
        )

    def _liwan_restore_validate_facts(self, binding, facts):
        """Fail closed unless every owner proves its independent current facts.

        Successful validation alone has no effect and cannot clear the hold.
        Account authority requires stable tenant-scoped subjects, never reused
        numeric ids. Missing/ambiguous identity and newer adjustments refuse.
        """
        self._liwan_restore_require_operator()
        locked = self._liwan_lock()
        locked._liwan_restore_validate_binding(binding)
        if not locked.restore_hold or type(facts) is not PlatformRestoreFacts or facts.binding != binding:
            raise ValidationError(self.env._('A held, identically bound restore snapshot is required.'))
        if (facts.policy_revision != locked.policy_revision or facts.quota_revision != locked.quota_revision
                or facts.commercial_revision != locked.commercial_valid_until_revision
                or facts.ai_paid_total != locked.ai_paid_total or facts.policy != locked._liwan_restore_policy_facts()):
            raise ValidationError(self.env._('Platform restore facts changed or require authoritative reconciliation.'))
        if (type(facts.owner_facts) is not tuple
                or any(type(row) is not tuple or len(row) != 2 or not isinstance(row[0], str) for row in facts.owner_facts)
                or len({row[0] for row in facts.owner_facts}) != len(facts.owner_facts)):
            raise ValidationError(self.env._('Restore owner facts are missing or ambiguous.'))
        checks = locked._liwan_restore_validate_owner_facts(binding, facts.owner_facts)
        if not isinstance(checks, frozenset) or not REQUIRED_CHECKS.issubset(checks):
            raise ValidationError(self.env._('Restore is missing mandatory financial, AI, authority, candidate or session proof.'))
        return True

    def _liwan_restore_owner_facts(self, binding):
        """Cooperative extension: {subsystem: its own frozen typed facts}."""
        return {}

    def _liwan_restore_validate_owner_facts(self, binding, facts):
        """Cooperative extension: verified check names, derived by owners.

        Returning a check is a trusted code responsibility, never a caller flag.
        No owner has a default proof. Financial settlement and AI preservation
        cannot be skipped, and neither can account/candidate/session identity.
        """
        return frozenset()
