# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain

from .demo_policy import DEMO_VISITOR_XMLID, capability_allowed
from .entitlement_service import OPERATOR_CONTEXT
from .res_users import GRANT, INVITEE_CONTEXT, INVITEE_TOKEN
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


class LiwanPlatformAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_offered_role_domain(self):
        unlisted = self.env['liwan.entitlement.service']._liwan_unlisted_roles()
        return super()._liwan_offered_role_domain() & Domain('id', 'not in', unlisted.ids)

    @api.model
    def _liwan_support_access(self):
        state = super()._liwan_support_access()
        profile = self.env['liwan.entitlement.service']._liwan_profile()
        return {
            **state, 'support_access_enabled': profile.support_access_enabled,
            'version': f"{state['version']}-t{profile.id}-v{profile.policy_revision}",
        }

    @api.model
    def _liwan_set_support_access(self, expected_version, enabled, approval_settings):
        """The customer's tenant-wide switch; the vendor cannot grant itself access, even elevated.

        Lock both existing policy owners and compare their revisions before changing either. The profile's
        revision also detects an operator change between loading and saving the settings card.
        """
        self._liwan_require_account_administrator()
        for name, value in (('support_access_enabled', enabled), ('approval_settings', approval_settings)):
            if not isinstance(value, bool):
                code = 'invalid'
                raise LiwanAccessRule(code, field=name)
        profile = self.env['liwan.entitlement.service']._liwan_profile()
        root = profile.root_company_id.with_env(self.env)
        if self._liwan_policy_company() != root or any(
            not self._liwan_has_capability(self.env.user, capability, company=root)
            for capability in ('access.users.assign_roles', 'settings.company.manage')
        ):
            code = 'forbidden'
            raise AccessError(code)
        self._liwan_lock_company(root)
        profile = profile._liwan_lock()
        self.env.invalidate_all()
        current = self._liwan_support_access()['version']
        if not isinstance(expected_version, str) or expected_version != current:
            code = 'conflict'
            raise LiwanAccessRule(
                code, 'support access was changed', status=409, details={'current_version': current},
            )
        # Keep the approval policy's own authorization, audit and version writer in its owning layer.
        self._liwan_set_support_approval_settings(self._liwan_access_policy_version(), approval_settings)
        before = profile.support_access_enabled
        if before != enabled:
            profile.with_context(**{OPERATOR_CONTEXT: True}).write({'support_access_enabled': enabled})
            self.env['liwan.access.audit']._liwan_log(
                'access.policy_changed', root,
                before={'support_access_enabled': before}, after={'support_access_enabled': enabled},
            )
        return self._liwan_support_access()

    @api.model
    def _liwan_support_access_closed(self, user):
        """Whether USER is the vendor support account of a tenant that keeps support access switched off."""
        if user._is_superuser() or not self._liwan_is_vendor_support(user):
            return False
        try:
            profile = self.env['liwan.entitlement.service']._liwan_profile()
        except UserError:
            # No tenant profile yet (a fresh install): there is no switch to read and no tenant to sign in to.
            return False
        return not profile.support_access_enabled

    @api.model
    def _liwan_demo_visitor(self, user=None):
        user = user or self.env.user
        visitor = self.env.ref(DEMO_VISITOR_XMLID, raise_if_not_found=False)
        if visitor and visitor.id == user.id:
            return True
        return any(role == 'demo_visitor' for role, _key in self._liwan_assignment_grants(user, self.env.company))

    @api.model
    def _liwan_demo_capability_allowed(self, user, key):
        if user._is_superuser() or self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return True
        if key.split('.')[0] in {'access', 'settings'}:
            return False
        return not self._liwan_demo_visitor(user) or capability_allowed(key)

    @api.model
    def _liwan_compute_capability_keys(self, user, company):
        if self._liwan_support_access_closed(user):
            return set()
        keys = super()._liwan_compute_capability_keys(user, company)
        if user._is_superuser() or self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return keys
        visitor = self._liwan_demo_visitor(user)
        return {key for key in keys if key.split('.')[0] not in {'access', 'settings'}
                and (not visitor or capability_allowed(key))}

    @api.model
    def _liwan_has_capability(self, user, key, record=None, company=None):
        return self._liwan_demo_capability_allowed(user, key) \
            and super()._liwan_has_capability(user, key, record=record, company=company) \
            and not self._liwan_support_access_closed(user)

    @api.model
    def _liwan_require_account_administrator(self):
        if (not self.env.user._is_superuser()
                and not self.env['liwan.entitlement.service']._liwan_external_comms_allowed()):
            code = 'demo_operation_disabled'
            raise LiwanAccessRule(code, status=403)
        return super()._liwan_require_account_administrator()

    @api.model
    def _liwan_create_invitee(self, name, login, partner_id):
        """A pending invitation reserves capacity without counting as a full seat."""
        invite = self.with_context(**{INVITEE_CONTEXT: INVITEE_TOKEN})
        return super(LiwanPlatformAccessService, invite)._liwan_create_invitee(name, login, partner_id)

    @api.model
    def _liwan_mobile_required(self, user):
        """A demo workspace sends no code, so no user is held at the mobile gate."""
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return False
        return super()._liwan_mobile_required(user)

    @api.model
    def _liwan_use_link(self, link, vals, audit_action):
        if link.purpose == 'invite':
            vals = {**vals, **self._liwan_acceptance_seat_vals()}
        return super()._liwan_use_link(link, vals, audit_action)

    @api.model
    def _liwan_acceptance_seat_vals(self):
        """Read-only flags for an invitee who accepts while every full seat is taken.

        The accepting account takes its seat without a claim, so the profile row is updated here, before the
        count: a concurrent acceptance whose snapshot predates the winner's commit then fails to serialize
        (and is retried) instead of counting a stale free seat, as a seat claim does.
        """
        entitlement = self.env['liwan.entitlement.service']
        entitlement._liwan_profile()._liwan_bump_quota_revision()
        limit = entitlement._liwan_limit_value('users.limit')
        if limit is None or entitlement._liwan_count_users() < limit:
            return {}
        return {'liwan_read_only': True, 'liwan_seat_choice': 'auto'}

    @api.model
    def _liwan_assert_admin_survives(self, company, excluding_user=None):
        """A read-only account cannot administer, so it does not count as a surviving access administrator."""
        read_only = self.env['res.users'].search([('liwan_read_only', '=', True)])
        return super()._liwan_assert_admin_survives(company, excluding_user=read_only | (excluding_user or read_only.browse()))

    @api.model
    def _liwan_set_seat(self, user, expected_version, read_only=None, priority=None):
        """Make USER a full or a read-only seat holder, or set their reopening priority; the limit is enforced by the claim."""
        self._liwan_require_capability(GRANT)
        self._liwan_assert_user_scope(user)
        if user == self.env.user:
            msg = 'self_access_change'
            raise LiwanAccessRule(msg)
        user = self._liwan_locked_target(user, expected_version, GRANT)
        if user.id not in self.env['liwan.entitlement.service']._liwan_seat_users().ids:
            msg = 'seat_not_applicable'
            raise LiwanAccessRule(msg, 'this account does not hold a seat', status=409)
        before = {'read_only': user.liwan_read_only, 'priority': user.liwan_seat_priority}
        vals = {}
        if read_only is not None:
            vals.update({'liwan_read_only': read_only, 'liwan_seat_choice': 'customer'})
        if priority is not None:
            vals['liwan_seat_priority'] = priority
        user._liwan_access_write(vals, GRANT)
        self.env['liwan.access.audit']._liwan_log(
            'user.seat_changed', user, before=before,
            after={'read_only': user.liwan_read_only, 'priority': user.liwan_seat_priority},
        )
        self._liwan_bump_policy(user.company_id)
        return user
