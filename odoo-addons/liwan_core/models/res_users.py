# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools.mail import email_split

from .account_fence import ALL_FIELDS
from .res_partner import PARTNER_GRANT_MARKER

USER_CREATE_MARKER = 'liwan_core.access_user_create_depth'
USER_WRITE_MARKER = 'liwan_core.access_user_write'
# The accounts ``res.company.create`` itself makes members of the company it creates: its caller and the superuser.
COMPANY_CREATION_MARKER = 'liwan_core.company_creation_user_ids'
# The account service's two writes of the holder's own number: saving it (unverified) and stamping it verified.
SELF_MOBILE_MARKER = 'liwan_core.self_mobile_write'
SELF_MOBILE_FIELDS = frozenset({'liwan_mobile', 'liwan_mobile_verified_at'})
# E.164: a plus sign, a country code that does not start with 0, 8 to 15 digits in all.
MOBILE_PATTERN = re.compile(r'\+[1-9][0-9]{7,14}')


class LiwanResUsers(models.Model):
    _inherit = 'res.users'
    _liwan_account_fields = ALL_FIELDS

    liwan_access_assignment_ids = fields.One2many(
        'liwan.access.assignment', 'user_id', string='LiwanOS access assignments',
    )
    liwan_access_version = fields.Integer(default=0, required=True, readonly=True)
    liwan_access_managed = fields.Boolean(default=False, required=True, readonly=True)
    # Part of the session token: bumping it ends every live session of the user. No default, so it stays NULL (which
    # the token ignores) until the first reset and installing it ends no session.
    liwan_session_version = fields.Integer(copy=False, readonly=True)
    # E.164, saved by the account holder through the account service and verified by an SMS code before
    # it may carry a sign-in code; only administrator shapes and /api/v1/me read it.
    liwan_mobile = fields.Char(copy=False)
    # When the code of ``liwan_mobile`` was consumed; any later write of the number clears it.
    liwan_mobile_verified_at = fields.Datetime(copy=False, readonly=True)

    _liwan_mobile_unique = models.UniqueIndex(
        '(liwan_mobile) WHERE active AND liwan_mobile IS NOT NULL',
        'This mobile number is already used by another user.',
    )

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ['liwan_mobile', 'liwan_mobile_verified_at']

    @property
    def SELF_WRITEABLE_FIELDS(self):
        # Stock elevates a write of these fields on the holder's own record past the res.users ACLs; the
        # account service's marked write relies on that elevation. ``write`` refuses them for anyone else.
        return super().SELF_WRITEABLE_FIELDS + ['liwan_mobile', 'liwan_mobile_verified_at']

    @api.constrains('liwan_mobile')
    def _check_liwan_mobile_format(self):
        for user in self.filtered('liwan_mobile'):
            if not MOBILE_PATTERN.fullmatch(user.liwan_mobile):
                msg = 'liwan_mobile must be an E.164 number such as +966500000001'
                raise ValidationError(msg)

    def _liwan_mark_access_managed(self):
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        if not self.ids:
            return self
        # Raw SQL, out of the account fence's reach: managing an account takes away its legacy group capabilities.
        self.env['liwan.access.service']._liwan_require_account_administrator()
        self.env.cr.execute(
            'UPDATE res_users SET liwan_access_managed = TRUE '
            'WHERE id = ANY(%s) AND NOT liwan_access_managed',
            [self.ids],
        )
        self.invalidate_recordset(['liwan_access_managed'])
        self.modified(['liwan_access_managed'])
        return self

    @api.constrains('group_ids')
    def _check_at_least_one_administrator(self):
        if self.env.cr.precommit.data.get(USER_WRITE_MARKER):
            return None
        return super()._check_at_least_one_administrator()

    def _liwan_is_customer_actor(self):
        self.ensure_one()
        service = self.env['liwan.access.service']
        return not self.has_group('base.group_system') and bool(
            service._liwan_capability_keys(self) & service._liwan_customer_actor_keys(),
        )

    def _liwan_is_machine_account(self):
        """Whether the account is no person: it has no user type (neither internal nor portal)."""
        self.ensure_one()
        return not (self._is_internal() or self._is_portal())

    def _liwan_account_address(self):
        """The one address of the account's own mail (invitation, reset link, sign-in code, security notices), or ``''``.

        It is the login when that is an email address: whoever edits the contact, an HR editor of the work email
        included, moves no code or link. Another login leaves the single address of the contact's email.
        """
        self.ensure_one()
        login = self.login.strip()
        if email_split(login) == [login]:
            return login
        recipients = email_split(self.email)
        return recipients[0] if len(recipients) == 1 else ''

    def _liwan_concerns_other_account(self, changes):
        """Everything counts on another account, and on the caller's own all but what its holder may write.

        Three system side effects pass: a new company makes its creator, the superuser and the machine accounts its
        members; stock gives and takes groups that open nothing (several companies, display options) on these same
        accounts; and an application names the groups a change support may make gives to or takes from this account.
        """
        names = set(changes)
        own = self == self.env.user
        if names == {'company_ids'} and (
            self._liwan_is_machine_account() or self.id in self.env.cr.precommit.data.get(COMPANY_CREATION_MARKER, ())
        ):
            return False
        if names == {'group_ids'}:
            groups = changes['group_ids'] - changes['group_ids']._liwan_support_managed_groups(self)
            if not groups:
                return False
            if (own or self._is_superuser() or self._liwan_is_machine_account()) and not groups._liwan_bearing_access():
                return False
        return not own or bool(names - self._self_accessible_fields()[1] - {'password'})

    @api.model_create_multi
    def create(self, vals_list):
        if (
            not self.env.is_superuser()
            and not self.env.user.has_group('base.group_system')
            and not self.env.cr.precommit.data.get(USER_CREATE_MARKER)
        ):
            msg = 'use_protected_liwan_access_operation:res_users_create'
            raise AccessError(msg)
        return super().create(vals_list)

    def write(self, vals):
        allowed = self.env.cr.precommit.data.get(USER_WRITE_MARKER, {})
        own_mobile = self.env.cr.precommit.data.get(SELF_MOBILE_MARKER)
        protected_write = (
            bool(self.ids)
            and all(set(vals) <= allowed.get(user_id, set()) for user_id in self.ids)
        )
        own_mobile_write = (
            bool(self.ids) and own_mobile and set(vals) <= SELF_MOBILE_FIELDS
            and all(user_id in own_mobile for user_id in self.ids)
        )
        self_write = (
            self == self.env.user
            and set(vals) <= self._self_accessible_fields()[1]
            # Stock elevates a self write of these fields past the res.users ACLs, so they stay listed in
            # SELF_WRITEABLE_FIELDS for the account service's marked write. The guard refuses them here for
            # every caller that did not mark the operation.
            and not (set(vals) & SELF_MOBILE_FIELDS)
        )
        if (
            not self.env.is_superuser()
            and not self.env.user.has_group('base.group_system')
            and not self.env.cr.precommit.data.get(USER_CREATE_MARKER)
            and not protected_write
            and not self_write
            and not own_mobile_write
        ):
            fields = ','.join(sorted(vals))
            msg = f'use_protected_liwan_access_operation:res_users_write:{fields}'
            raise AccessError(msg)
        # A number re-saved is a number to verify again, unless the same write stamps the verification itself.
        if 'liwan_mobile' in vals and 'liwan_mobile_verified_at' not in vals:
            vals = {**vals, 'liwan_mobile_verified_at': False}
        result = super().write(vals)
        if set(vals) - self._liwan_unversioned_fields():
            self._liwan_bump_record_versions()
        return result

    def _liwan_unversioned_fields(self):
        """Fields a write may change without bumping the access version."""
        return set()

    def _get_session_token_fields(self):
        return super()._get_session_token_fields() | {'liwan_session_version'}

    def _mfa_type(self):
        """Every interactive password sign-in has a second step: LiwanOS's own 6-digit code.

        Stock Odoo finalizes the session immediately when this answers None, which is exactly the
        behaviour this product replaces. A later MFA engine's own type still wins, so this stays
        one hook among the stock ones.
        """
        return super()._mfa_type() or 'code'

    def _mfa_url(self):
        """A truthy answer is what keeps the session pre-authenticated; the web app owns the screen."""
        return super()._mfa_url() or '/login'

    def _rpc_api_keys_only(self):
        """Password credentials stay usable for the interactive sign-in; RPC is closed by ``ir.http``.

        Returning True here (as a TOTP-enabled user would) would refuse the password step itself,
        because that step *is* a password credential.
        """
        return False

    def unlink(self):
        if (
            not self.env.is_superuser()
            and not self.env.user.has_group('base.group_system')
        ):
            msg = 'use_protected_liwan_access_operation:res_users_unlink'
            raise AccessError(msg)
        return super().unlink()

    @api.model
    def _liwan_access_create(self, vals, capability='access.users.grant'):
        if not self.env.is_superuser():
            self.env['liwan.access.service']._liwan_require_capability(capability)
        partner_id = vals.get('partner_id')
        marker = self.env.cr.precommit.data
        previous = marker.get(PARTNER_GRANT_MARKER)
        previous_depth = marker.get(USER_CREATE_MARKER)
        marker[USER_CREATE_MARKER] = (previous_depth or 0) + 1
        marker[PARTNER_GRANT_MARKER] = {partner_id} if partner_id else set()
        try:
            return super().create(vals)
        finally:
            if previous_depth is None:
                marker.pop(USER_CREATE_MARKER, None)
            else:
                marker[USER_CREATE_MARKER] = previous_depth
            if previous is None:
                marker.pop(PARTNER_GRANT_MARKER, None)
            else:
                marker[PARTNER_GRANT_MARKER] = previous

    def _liwan_access_write(self, vals, capability):
        if not self.env.is_superuser():
            self.env['liwan.access.service']._liwan_require_capability(capability)
            self.env['liwan.access.service']._liwan_assert_user_scope(self)
        marker = self.env.cr.precommit.data
        previous = marker.get(USER_WRITE_MARKER)
        allowed = dict(previous or {})
        internal_fields = set(vals) | {'group_ids'}
        for user_id in self.ids:
            allowed[user_id] = allowed.get(user_id, set()) | internal_fields
        marker[USER_WRITE_MARKER] = allowed
        try:
            # Same rule as write(): a number re-saved is a number to verify again.
            if 'liwan_mobile' in vals and 'liwan_mobile_verified_at' not in vals:
                vals = {**vals, 'liwan_mobile_verified_at': False}
            result = super().write(vals)
        finally:
            if previous is None:
                marker.pop(USER_WRITE_MARKER, None)
            else:
                marker[USER_WRITE_MARKER] = previous
        self._liwan_bump_record_versions()
        return result

    def _liwan_bump_record_versions(self):
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        if self.ids:
            self.env.cr.execute(
                'UPDATE res_users SET liwan_access_version = COALESCE(liwan_access_version, 0) + 1 WHERE id = ANY(%s)',
                [self.ids],
            )
            self.invalidate_recordset(['liwan_access_version'])
            self.modified(['liwan_access_version'])

    def _liwan_sync_capability_groups(self):
        # Groups are not company-scoped in Odoo. Union across the user's
        # companies is intentional; isolation is ir.rule + _liwan_scope=company
        # (see test_record_rule_coverage).
        Permission = self.env['liwan.access.permission']
        service = self.env['liwan.access.service']
        all_permission_groups = self.env['res.groups']
        by_key = {}
        for permission in Permission.search([]):
            group = self.env.ref(permission.group_xmlid, raise_if_not_found=False)
            if group:
                all_permission_groups |= group
                by_key[permission.key] = group
        for user in self:
            desired = self.env['res.groups']
            capability_keys = set()
            # Stored memberships, including archived companies, through the native field.
            company_ids = user.with_context(active_test=False).company_ids.ids
            for company in self.env['res.company'].browse(company_ids):
                capability_keys |= service._liwan_capability_keys(
                    user, company=company,
                )
            for key in capability_keys:
                desired |= by_key.get(key, self.env['res.groups'])
            explicit = user.group_ids - all_permission_groups
            user._liwan_access_write(
                {'group_ids': [(6, 0, (explicit | desired).ids)]},
                'access.users.assign_roles',
            )
        return True


class LiwanResUsersApikeys(models.Model):
    _inherit = 'res.users.apikeys'
    _liwan_account_fields = ALL_FIELDS
    _liwan_account_owner = 'user_id'


class LiwanResUsersDeletion(models.Model):
    _inherit = 'res.users.deletion'
    # A queued request makes the stock cron delete the account as the system, so every row is fenced.
    _liwan_account_fields = ALL_FIELDS
