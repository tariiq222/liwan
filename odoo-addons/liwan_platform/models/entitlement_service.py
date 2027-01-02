# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
import uuid
from datetime import datetime, timezone

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessDenied, AccessError, UserError, ValidationError
from odoo.http import request

from odoo.addons.liwan_core.models.access_service import (
    SUBSCRIPTION_PERMISSION,
    SYSTEM_PERMISSIONS,
    LiwanAccessRule,
)
from odoo.addons.liwan_platform.models.usage_window import BILLING_TIMEZONE

TRIAL_POLICY_FIELDS = frozenset({'trial_ends_at', 'post_trial_features', 'post_trial_modules', 'post_trial_digest'})
POLICY_FIELDS = TRIAL_POLICY_FIELDS | frozenset({
    'solution', 'tier', 'status', 'suspension_reason', 'valid_until', 'commercial_valid_until', 'commercial_valid_until_revision', 'features',
    'retained_read_features', 'terminology', 'policy_revision',
    'quota_revision', 'support_access_enabled', 'commercial_mode', 'entitlement_source',
    'commercial_revision_id', 'commercial_digest', 'commercial_applied_at', 'ai_trial_start', 'ai_trial_end',
    'is_demo', 'demo_expires_at',
})
# Effective states that sign in and read but never write.
READ_ONLY_STATES = frozenset({'expired', 'payment_suspended'})
NOTIFICATION_READ_PATH = re.compile(r'/api/v1/notifications/\d+/read')
OPERATOR_CONTEXT = 'liwan_platform.operator_policy'
# A customer's inbound file is stored and counted whatever the tenant's state and storage limit: the code that receives it
# sets this context key to the token below around that one attachment write. Staff uploads never carry it.
INBOUND_MEDIA_CONTEXT = 'liwan_platform.inbound_media'
INBOUND_MEDIA_TOKEN = object()
# The key of the ordinary role every member of the team holds.
EMPLOYEE_ROLE = 'employee'
PROFILE_CACHE_KEY = 'liwan_platform.tenant_profile_id'
TERMINOLOGY_LOCALES = ('ar', 'en')
TERMINOLOGY_MAX_KEYS = 64
TERMINOLOGY_MAX_CHARS = 120
FORBIDDEN_TERM_CHARS = frozenset('{}@|')
FORBIDDEN_TERM_SEGMENTS = frozenset({'__proto__', 'constructor', 'prototype'})


class LiwanTenantSuspended(AccessDenied):
    """Login refused because the tenant is suspended.

    Raised only after the credentials were verified, so it reveals nothing to a caller
    without a valid password; the web login maps its class name to `tenant_suspended`.
    """


class LiwanDemoExpired(AccessDenied):
    """Login refused because the demo workspace passed its expiry.

    Raised only after the credentials were verified, like `LiwanTenantSuspended`. No vendor-support bypass exists
    for it.
    """


class LiwanEntitlementService(models.AbstractModel):
    _name = 'liwan.entitlement.service'
    _description = 'LiwanOS entitlement service'
    _liwan_scope = 'global'

    @api.model
    def _liwan_utc_today(self):
        return datetime.now(timezone.utc).date()

    @api.model
    def _liwan_company_today(self, company):
        """The current calendar day of ``company``: in the timezone of its contact, else the platform default.

        Not the day of the user (``fields.Date.context_today``): a date the company answers for must not depend on who
        acts, and a user without a timezone gets the UTC day, which is yesterday during the first hours of a Riyadh day.
        """
        return fields.Date.context_today(self.with_context(tz=company.partner_id.tz or BILLING_TIMEZONE))

    @api.model
    def _liwan_profile(self):
        Profile = self.env['liwan.tenant.profile'].sudo()
        cache = self.env.cr.cache
        if PROFILE_CACHE_KEY in cache:
            return Profile.browse(cache[PROFILE_CACHE_KEY])
        profiles = Profile.search([], limit=2)
        if len(profiles) != 1:
            raise UserError(self.env._(
                'liwan_platform: tenant profile is missing or not a singleton.',
            ))
        # The singleton cannot be deleted. Cache its identity only, never its policy or clock.
        if self.env.registry.ready:
            cache[PROFILE_CACHE_KEY] = profiles.id
        return profiles

    @api.model
    def _liwan_registry(self):
        return self.env['liwan.feature.registry']

    @api.model
    def _liwan_effective_state(self, profile=None):
        profile = profile or self._liwan_profile()
        if profile.status == 'suspended' and profile.suspension_reason != 'non_payment':
            return 'suspended'
        if profile.is_demo and profile.demo_expires_at and profile.demo_expires_at <= fields.Datetime.now():
            return 'demo_expired'
        if profile.status == 'suspended':
            # Unpaid: sign-in, reads and exports stay open and every write is refused. Anything else is the full lockout.
            return 'payment_suspended'
        valid_until = profile.valid_until
        if valid_until and valid_until < self._liwan_utc_today():
            return 'expired'
        commercial_until = profile.commercial_valid_until
        if not profile.trial_ends_at and commercial_until and commercial_until < self._liwan_utc_today():
            return 'expired'
        return 'active'

    @api.model
    def _liwan_external_comms_allowed(self, profile=None):
        """False only in a demo workspace, which sends nothing outward whatever its state.

        A paid tenant in `payment_suspended` or `expired` keeps it True, so its sign-in codes and password resets still
        go out. It tolerates a registry that is not ready, where no profile can be read yet.
        """
        if profile is None:
            if not self.env.registry.ready:
                return True
            try:
                profile = self._liwan_profile()
            except UserError:
                # No tenant profile yet (a fresh install): there is no demo to fence.
                return True
        return not profile.is_demo

    @api.model
    def _liwan_require_external_comms(self):
        """403 ``demo_external_disabled`` where ``_liwan_external_comms_allowed`` is False."""
        if not self._liwan_external_comms_allowed():
            code = 'demo_external_disabled'
            raise LiwanAccessRule(code, 'a demo workspace sends nothing outward', status=403)

    @api.model
    def _liwan_restore_hold_active(self):
        """Private gate for authenticated prior-outcome handlers; ordinary suspension is separate."""
        return bool(self._liwan_profile().restore_hold)

    @api.model
    def _liwan_may_act_outward(self):
        """False while the tenant is not paid up or is a demo: nothing may be sent to an end customer, and no job may spend the vendor's money.

        Every cron that sends outward or buys a paid call checks this first and leaves its queue untouched; the work
        goes out after payment. It is true only for an active tenant that may send outward, so a vendor suspension,
        an expired tenant and a demo workspace stop too.
        """
        return (not self._liwan_restore_hold_active()
                and self._liwan_external_comms_allowed() and self._liwan_effective_state() == 'active')

    @api.model
    def _liwan_is_support_user(self, user=None):
        user = user or self.env.user
        if not user or not user.id:
            return False
        group = self.env.ref('liwan_core.group_vendor_support')
        self.env.cr.execute(
            'SELECT 1 FROM res_groups_users_rel WHERE uid = %s AND gid = %s',
            [user.id, group.id],
        )
        return bool(self.env.cr.fetchone())

    @api.model
    def _liwan_support_login_allowed(self, user=None):
        user = user or self.env.user
        if not self._liwan_is_support_user(user) or not user.active:
            return False
        return bool(self._liwan_profile().support_access_enabled)

    @api.model
    def _liwan_assert_login_allowed(self, user):
        if self._liwan_is_support_user(user) and not self._liwan_support_login_allowed(user):
            raise AccessDenied()
        state = self._liwan_effective_state()
        if state == 'demo_expired':
            raise LiwanDemoExpired()
        if state == 'suspended' and not self._liwan_support_login_allowed(user):
            raise LiwanTenantSuspended()
        return True

    @api.model
    def _liwan_session_forbidden(self, user=None):
        user = user or self.env.user
        if not user or user._is_public():
            return False
        if self._liwan_is_support_user(user) and not self._liwan_support_login_allowed(user):
            return True
        state = self._liwan_effective_state()
        if state == 'demo_expired':
            return True
        return state == 'suspended' and not self._liwan_support_login_allowed(user)

    @api.model
    def _liwan_api_write_allowed(self, path):
        # Clearing the notification bell is the recipient's own read state, not a business write. Choosing the
        # working company changes only the session: a read-only account or an expired tenant may still read and
        # export every company's data, so it must be able to move between them.
        return path in {
            '/api/v1/me/password', '/api/v1/me/mobile/code', '/api/v1/me/mobile/verify', '/api/v1/me/company',
            '/api/v1/auth/totp',
            '/api/v1/notifications/read-all',
        } \
            or bool(NOTIFICATION_READ_PATH.fullmatch(path))

    @api.model
    def _liwan_api_receipt_path(self, path):
        """PATH is a machine route that records what the tenant already did (a call it already made and owes for).

        It is served whatever the tenant's state became since, a full suspension included, and decides itself which rows
        it takes. No session reaches such a route: the application that owns it registers its one path through ``super()``.
        """
        return False

    @api.model
    def _liwan_guard_api(self):
        user = self.env.user
        if not user or user._is_public():
            return True
        path = request.httprequest.path
        method = (request.httprequest.method or 'GET').upper()
        write = method not in {'GET', 'HEAD', 'OPTIONS'} and not self._liwan_api_write_allowed(path)
        if path == '/api/v1/auth/totp' or self._liwan_api_receipt_path(path):
            return True
        if self._liwan_session_forbidden(user):
            if request and request.session:
                request.session.logout(keep_db=True)
            if self._liwan_effective_state() == 'demo_expired':
                self._liwan_refuse_demo_expired()
            code = 'tenant_suspended'
            raise LiwanAccessRule(code, 'this tenant is suspended', status=403)
        self._liwan_assert_lifecycle(write=write)
        return True

    @api.model
    def _liwan_installed_modules(self):
        return self._liwan_registry()._liwan_installed_module_ids()

    @api.model
    def _liwan_trial_now(self):
        return fields.Datetime.now()

    @api.model
    def _liwan_post_trial_due(self, profile=None):
        if profile is None and not self.env.registry.ready:
            return False
        profile = profile or self._liwan_profile()
        return bool(profile.trial_ends_at and self._liwan_trial_now() >= profile.trial_ends_at)

    @api.model
    def _liwan_post_trial_payload(self, profile):
        live = profile.features or {}
        balance = {
            key: value for key, value in live.items()
            if key.startswith(('ai.balance.', 'ai.allowance.'))
        }
        return {**profile.post_trial_features, **balance}

    @api.model
    def _liwan_features_payload(self, profile=None):
        profile = profile or self._liwan_profile()
        payload = self._liwan_post_trial_payload(profile) if self._liwan_post_trial_due(profile) else profile.features or {}
        if not isinstance(payload, dict):
            code = 'tenant_configuration_invalid'
            raise LiwanAccessRule(code, 'tenant features payload is invalid', status=503)
        return payload

    @api.model
    def _liwan_retained(self, profile=None):
        profile = profile or self._liwan_profile()
        retained = profile.retained_read_features or []
        if not isinstance(retained, list):
            code = 'tenant_configuration_invalid'
            raise LiwanAccessRule(code, 'tenant retained-read payload is invalid', status=503)
        return tuple(retained)

    @api.model
    def _liwan_owner_installed(self, key):
        definition = self._liwan_registry()._liwan_feature_map().get(key)
        if not definition:
            return False
        module_id = definition['module']
        if module_id == 'liwan_platform':
            return True
        return module_id in self._liwan_installed_modules()

    @api.model
    def get(self, key, default=None):
        definition = self._liwan_registry()._liwan_feature_map().get(key)
        if not definition:
            return default
        payload = self._liwan_features_payload()
        if key not in payload:
            return default
        return payload[key]

    @api.model
    def _liwan_limit_value(self, key):
        """Stored limit for KEY (None means unlimited).

        A registered limit of an installed application that the policy omits
        counts as 0, so an application whose keys were never registered fails
        closed. Platform limits are required keys and an absent one keeps its
        legacy meaning (unlimited), as does an unregistered key or a tenant
        without a policy yet.
        """
        profile = self._liwan_profile()
        payload = self._liwan_features_payload(profile)
        if key in payload:
            return payload[key]
        definition = self._liwan_registry()._liwan_feature_map().get(key)
        if (
            definition
            and definition['type'] == 'limit'
            and definition['module'] != 'liwan_platform'
            and self._liwan_owner_installed(key)
            and self.env['liwan.tenant.profile']._liwan_policy_initialized(profile)
        ):
            return 0
        return None

    @api.model
    def _liwan_feature_registered(self, key):
        """KEY is a boolean feature of an application installed on this database."""
        definition = self._liwan_registry()._liwan_feature_map().get(key)
        return bool(definition and definition['type'] == 'boolean' and self._liwan_owner_installed(key))

    @api.model
    def _liwan_feature_read(self, key):
        """KEY is enabled by the policy now or was left in the retained-read list by an earlier write."""
        if not self._liwan_feature_registered(key):
            return False
        return self._liwan_feature_included(key) or key in self._liwan_retained()

    @api.model
    def _liwan_feature_included(self, key):
        """The tenant's own policy enables KEY, whatever its lifecycle state.

        Unlike `_liwan_feature_read`, a feature the policy turned off is not included just because an earlier write left it
        in the retained-read list. This is the check of a route that a read-only tenant still runs (its own trail, its own
        consent), where `_liwan_feature_write` cannot be used because it requires an active tenant.
        """
        return self._liwan_feature_registered(key) and self._liwan_features_payload().get(key) is True

    @api.model
    def _liwan_feature_write(self, key):
        if self._liwan_effective_state() != 'active':
            return False
        return self._liwan_feature_included(key)

    @api.model
    def _liwan_refuse_demo_expired(self):
        """The one refusal of an expired demo, for every user and every method: no support bypass exists."""
        code = 'demo_expired'
        raise LiwanAccessRule(code, 'this demo workspace has expired', status=403)

    @api.model
    def _liwan_assert_lifecycle(self, write=False):
        state = self._liwan_effective_state()
        if state == 'demo_expired':
            self._liwan_refuse_demo_expired()
        if state == 'suspended':
            if self._liwan_support_login_allowed():
                if write:
                    code = 'tenant_read_only'
                    raise LiwanAccessRule(code, 'this tenant is read-only', status=403)
                return state
            code = 'tenant_suspended'
            raise LiwanAccessRule(code, 'this tenant is suspended', status=403)
        if write and state in READ_ONLY_STATES:
            code = 'tenant_read_only'
            raise LiwanAccessRule(code, 'this tenant is read-only', status=403)
        return state

    @api.model
    def require(self, key):
        self._liwan_assert_lifecycle(write=True)
        if not self._liwan_feature_write(key):
            code = 'feature_not_included'
            raise LiwanAccessRule(
                code, 'this feature is not included', status=403,
                details={'reason': 'feature', 'feature': key},
            )
        return True

    @api.model
    def require_read(self, key, *, retained=True):
        """KEY may be read and the tenant may at least read.

        ``retained=False`` drops the retained-read allowance: the gate of a route a read-only tenant keeps running
        (its own trail, its own consent) where a feature the current policy no longer includes must still refuse.
        """
        self._liwan_assert_lifecycle(write=False)
        if not (self._liwan_feature_read(key) if retained else self._liwan_feature_included(key)):
            code = 'feature_not_included'
            raise LiwanAccessRule(
                code, 'this feature is not included', status=403,
                details={'reason': 'feature', 'feature': key},
            )
        return True

    @api.model
    def require_within_limit(self, key, count, *, write=True):
        """The limit KEY allows COUNT more. ``write=False`` is the read-only allowance of a counter that a read-only tenant
        still spends (the free help agent runs while the tenant may read); it asserts the read lifecycle instead."""
        self._liwan_assert_lifecycle(write=write)
        definition = self._liwan_registry()._liwan_feature_map().get(key)
        if not definition or definition['type'] != 'limit':
            code = 'feature_not_included'
            raise LiwanAccessRule(
                code, 'this limit is not registered', status=403,
                details={'reason': 'limit', 'limit_key': key},
            )
        limit = self._liwan_limit_value(key)
        if limit is None:
            return True
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            code = 'tenant_configuration_invalid'
            raise LiwanAccessRule(code, 'tenant limit payload is invalid', status=503)
        if count > limit:
            code = 'feature_not_included'
            raise LiwanAccessRule(
                code, 'this limit has been reached', status=403,
                details={'reason': 'limit', 'limit_key': key},
            )
        return True

    @api.model
    def _liwan_excluded_user_ids(self):
        ids = [self.env.ref('base.user_root').id]
        support = self.env.ref('liwan_core.group_vendor_support', raise_if_not_found=False)
        if support:
            self.env.cr.execute(
                'SELECT uid FROM res_groups_users_rel WHERE gid = %s',
                [support.id],
            )
            ids.extend(row[0] for row in self.env.cr.fetchall())
        return tuple(set(ids))

    @api.model
    def _liwan_create_branch(self, name):
        """Create one branch company for a non-SaaS tenant administrator, within `branches.extra_limit`.

        The route has already checked `settings.company.manage`. Plain ORM creation of a
        child company is refused (`branch_requires_subscription`), and a LiwanOS system
        administrator holds no Odoo ACL on `res.company`, so the two writes are elevated.
        The profile row lock serializes concurrent creations against the limit.
        """
        name = name.strip() if isinstance(name, str) else ''
        if not 1 <= len(name) <= 200:
            msg = 'branch_name_invalid'
            raise ValidationError(msg)
        profile = self._liwan_profile()
        root = profile.root_company_id
        # A branch-scoped administrator must not spend the tenant-wide allowance or create siblings.
        if self.env.company != root or not self.env['liwan.access.service']._liwan_has_capability(
            self.env.user, 'settings.company.manage', company=root,
        ):
            code = 'forbidden'
            raise LiwanAccessRule(code, 'branch creation requires company administration of the root company', status=403)
        # In SaaS the control plane owns the branch count: a branch exists only after a paid order is fulfilled.
        if profile.commercial_mode == 'saas':
            code = 'branch_purchase_required'
            raise LiwanAccessRule(code, 'branches are added through the subscription purchase flow', status=409)
        # The quota fence writes the profile row, so a concurrent creation that read an older snapshot
        # fails serialization instead of passing the limit check on stale counts.
        profile._liwan_bump_quota_revision()
        Branch = self.env['liwan.tenant.branch'].sudo()
        self.require_within_limit(
            'branches.extra_limit', self._liwan_count_full_branches() + 1,
        )
        # Created as the superuser identity, not just an elevated environment: installed applications bootstrap a new
        # company's structural resources (for example the document library) only for the actual superuser.
        company = self.env['res.company'].with_user(SUPERUSER_ID).create({
            'name': name, 'parent_id': root.id,
        })
        Branch.create({
            'branch_uid': f'admin-{uuid.uuid4()}',
            'company_id': company.id,
            'operation_id': 'admin-create',
            'state': 'active',
        })
        return company

    @api.model
    def _liwan_count_users(self):
        """Full seats: active internal accounts that are not read-only (see ``_liwan_full_seat_ids``)."""
        return len(self._liwan_full_seat_ids())

    @api.model
    def _liwan_count_usage(self, limit_key):
        """Usage counted against LIMIT_KEY, in the limit's own unit.

        The addon that registers a limit extends this through super(); an
        unknown key counts 0. Storage is whole MiB rounded up, so usage above a
        limit in MiB means the bytes exceed it.
        """
        if limit_key == 'users.limit':
            return self._liwan_count_users()
        if limit_key == 'storage.limit_mb':
            return -(-self._liwan_storage_used() // 1048576)
        if limit_key == 'branches.extra_limit':
            return self._liwan_count_full_branches()
        return 0

    @api.model
    def _liwan_claim(self, key, current, delta):
        if delta <= 0:
            if delta < 0:
                self._liwan_profile()._liwan_bump_quota_revision()
            return True
        self._liwan_profile()._liwan_lock()
        self.require_within_limit(key, current + delta)
        self._liwan_profile()._liwan_bump_quota_revision()
        return True

    @api.model
    def _liwan_claim_users(self, delta):
        if delta > 0:
            # Lock before counting: concurrent claims must see each other's committed seat.
            self._liwan_profile()._liwan_lock()
        return self._liwan_claim('users.limit', self._liwan_count_held_seats(), delta)

    @api.model
    def _liwan_claim_storage(self, delta_bytes):
        """Record ``delta_bytes`` in this transaction, refusing a growth above the limit; no attachment is read.

        The limit is exact while uploads overlap and nobody waits for another upload's content: see ``storage_ledger``.
        An inbound file (``INBOUND_MEDIA_TOKEN``) is recorded in every state and above the limit, reserving nothing.
        """
        if delta_bytes == 0:
            return True
        used = limit_bytes = None
        if delta_bytes > 0:
            inbound = self.env.context.get(INBOUND_MEDIA_CONTEXT) is INBOUND_MEDIA_TOKEN
            if not inbound:
                self._liwan_assert_lifecycle(write=True)
            limit_mb = self._liwan_limit_value('storage.limit_mb')
            if limit_mb is not None:
                if not isinstance(limit_mb, int) or isinstance(limit_mb, bool) or limit_mb < 0:
                    code = 'tenant_configuration_invalid'
                    raise LiwanAccessRule(code, 'tenant limit payload is invalid', status=503)
                limit_bytes = limit_mb * 1048576
                used = self._liwan_storage_used() if inbound else self._liwan_reserve_storage(delta_bytes, limit_bytes)
                if used is None:
                    code = 'feature_not_included'
                    raise LiwanAccessRule(
                        code, 'this limit has been reached', status=403,
                        details={'reason': 'limit', 'limit_key': 'storage.limit_mb'},
                    )
                # The warning writes rows as its recipients, which a suspended tenant refuses: it must not lose the file.
                if inbound and self._liwan_effective_state() != 'active':
                    used = None
        self._liwan_record_storage(delta_bytes)
        if used is not None:
            self._liwan_storage_claimed(used, used + delta_bytes, limit_bytes)
        return True

    @api.model
    def _liwan_storage_claimed(self, used_before, used_after, limit_bytes):
        """Extension point called after a claim fits a storage limit, with the usage before and after the claim and the limit, all in bytes.

        The platform does nothing here; an addon that warns tenants near the limit extends it through super().
        """

    @api.model
    def _liwan_readable_features(self, profile=None):
        profile = profile or self._liwan_profile()
        keys = []
        for key, item in self._liwan_registry()._liwan_feature_map().items():
            if item['type'] != 'boolean':
                continue
            if self._liwan_feature_read(key):
                keys.append(key)
        return tuple(sorted(keys))

    @api.model
    def _liwan_writable_features(self, profile=None):
        profile = profile or self._liwan_profile()
        if self._liwan_effective_state(profile) != 'active':
            return ()
        keys = []
        for key, item in self._liwan_registry()._liwan_feature_map().items():
            if item['type'] != 'boolean':
                continue
            if self._liwan_feature_write(key):
                keys.append(key)
        return tuple(sorted(keys))

    @api.model
    def _liwan_dump_entitlements(self, profile=None):
        profile = profile or self._liwan_profile()
        return dict(self._liwan_features_payload(profile))

    @api.model
    def _liwan_assert_operator(self):
        if self.env.su and self.env.context.get(OPERATOR_CONTEXT):
            return True
        raise AccessError(self.env._(
            'liwan tenant policy can only be changed by a trusted operator.',
        ))

    @api.model
    def _liwan_assert_limit_value(self, key, value):
        if value is None:
            return
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValidationError(self.env._(
                'liwan_platform: limit %(key)s must be a non-negative integer or null',
                key=key,
            ))

    @api.model
    def _liwan_assert_boolean_value(self, key, value):
        if not isinstance(value, bool):
            raise ValidationError(self.env._(
                'liwan_platform: feature %(key)s must be a boolean',
                key=key,
            ))

    @api.model
    def _liwan_validate_features(self, features, installed_modules=None, commercial_mode=None):
        if features is None:
            return {}
        if not isinstance(features, dict):
            raise ValidationError(self.env._('liwan_platform: features must be a flat object'))
        registry = self._liwan_registry()._liwan_feature_map()
        installed = set(installed_modules or self._liwan_installed_modules())
        cleaned = {}
        required_boolean = []
        required_limit = []
        for key, item in registry.items():
            module_id = item['module']
            required = module_id == 'liwan_platform' or module_id in installed
            if item['type'] == 'boolean' and required:
                required_boolean.append(key)
            # A key marked `saas_only` is delivered by the control plane; an installation under a local policy omits it.
            saas_only_omitted = item.get('saas_only') and commercial_mode == 'non_saas'
            if (item['type'] == 'limit' and required and not saas_only_omitted
                    and (key != 'branches.extra_limit' or key in features)):
                # Legacy signed policies omit only this later platform limit.
                required_limit.append(key)
        for key, value in features.items():
            definition = registry.get(key)
            if not definition:
                raise ValidationError(self.env._(
                    'liwan_platform: unknown feature %(key)s',
                    key=key,
                ))
            if definition['type'] == 'boolean':
                self._liwan_assert_boolean_value(key, value)
            else:
                self._liwan_assert_limit_value(key, value)
            cleaned[key] = value
        missing = [
            key for key in required_boolean + required_limit
            if key not in cleaned
        ]
        if missing:
            raise ValidationError(self.env._(
                'liwan_platform: features payload is missing required keys: %(keys)s',
                keys=', '.join(missing),
            ))
        self._liwan_assert_modules_consistent(cleaned, registry)
        return cleaned

    @api.model
    def _liwan_assert_modules_consistent(self, features, registry):
        """A module that is on needs its application and every module it requires on; nothing is completed for the caller."""
        for key, value in features.items():
            if value is not True:
                continue
            definition = registry[key]
            needed = (definition.get('parent'), *definition.get('requires', ()))
            closed = [other for other in needed if other and features.get(other) is not True]
            if closed:
                raise ValidationError(self.env._(
                    'liwan_platform: feature %(key)s is on but needs these keys on: %(needed)s',
                    key=key, needed=', '.join(closed),
                ))

    @api.model
    def _liwan_validate_retained(self, retained, features):
        if retained is None:
            return []
        if not isinstance(retained, list):
            raise ValidationError(self.env._(
                'liwan_platform: retained_read_features must be a list',
            ))
        registry = self._liwan_registry()._liwan_feature_map()
        cleaned = []
        seen = set()
        for key in retained:
            if key in seen:
                continue
            definition = registry.get(key)
            if not definition or definition['type'] != 'boolean':
                raise ValidationError(self.env._(
                    'liwan_platform: retained_read_features contains invalid key %(key)s',
                    key=key,
                ))
            seen.add(key)
            cleaned.append(key)
        return cleaned

    @api.model
    def _liwan_terminology_keys(self):
        """Terminology keys applications allow; each application extends this."""
        return frozenset()

    @api.model
    def _liwan_validate_terminology(self, terminology):
        if not terminology:
            return {}
        if not isinstance(terminology, dict):
            raise ValidationError(self.env._('liwan_platform: terminology must be an object'))
        cleaned = {}
        allowed_keys = self._liwan_terminology_keys()
        for locale, mapping in terminology.items():
            if locale not in TERMINOLOGY_LOCALES:
                raise ValidationError(self.env._(
                    'liwan_platform: unknown terminology locale %(locale)s',
                    locale=locale,
                ))
            if not isinstance(mapping, dict):
                raise ValidationError(self.env._(
                    'liwan_platform: terminology.%(locale)s must be an object',
                    locale=locale,
                ))
            if len(mapping) > TERMINOLOGY_MAX_KEYS:
                raise ValidationError(self.env._(
                    'liwan_platform: terminology.%(locale)s exceeds %(limit)s keys',
                    locale=locale, limit=TERMINOLOGY_MAX_KEYS,
                ))
            locale_map = {}
            for key, value in mapping.items():
                if key not in allowed_keys:
                    raise ValidationError(self.env._(
                        'liwan_platform: unknown terminology key %(key)s',
                        key=key,
                    ))
                if any(segment in FORBIDDEN_TERM_SEGMENTS for segment in key.split('.')):
                    raise ValidationError(self.env._(
                        'liwan_platform: terminology key %(key)s is not allowed',
                        key=key,
                    ))
                if not isinstance(value, str):
                    raise ValidationError(self.env._(
                        'liwan_platform: terminology value for %(key)s must be text',
                        key=key,
                    ))
                if len(value) > TERMINOLOGY_MAX_CHARS:
                    raise ValidationError(self.env._(
                        'liwan_platform: terminology value for %(key)s is too long',
                        key=key,
                    ))
                if any(char in value for char in FORBIDDEN_TERM_CHARS) or '<' in value:
                    raise ValidationError(self.env._(
                        'liwan_platform: terminology value for %(key)s contains forbidden markup',
                        key=key,
                    ))
                locale_map[key] = value
            cleaned[locale] = locale_map
        return cleaned

    @api.model
    def _liwan_merge_retained(self, previous, features):
        retained = list(previous or [])
        for key, value in (features or {}).items():
            definition = self._liwan_registry()._liwan_feature_map().get(key)
            if not definition or definition['type'] != 'boolean':
                continue
            if value is True and key not in retained:
                retained.append(key)
        return retained

    @api.model
    def _liwan_close_unlisted_features(self, features):
        """Return FEATURES plus the closed value of every installed application key it omits.

        A target lists what it grants. Every other key whose application is
        installed closes: booleans ``False``, limits ``0`` (default-deny). Keys
        the target lists are never changed, and platform keys are never filled
        in, so ``_liwan_validate_features`` still refuses a target without them.
        Operator scripts call this before a policy write; it writes nothing.
        """
        result = dict(features or {})
        installed = set(self._liwan_installed_modules())
        for key, item in sorted(self._liwan_registry()._liwan_feature_map().items()):
            module_id = item['module']
            if key in result or module_id == 'liwan_platform' or module_id not in installed:
                continue
            result[key] = False if item['type'] == 'boolean' else 0
        return result

    @api.model
    def _liwan_domain_gates(self, permissions):
        """The registered ``<domain>.enabled`` booleans of PERMISSIONS; a base application or a shared service has none."""
        return {f'{domain}.enabled' for domain in permissions.mapped('domain')}.intersection(
            self._liwan_registry()._liwan_boolean_keys(),
        )

    @api.model
    def _liwan_permission_gates(self, permissions):
        """What each of PERMISSIONS follows, by record: its own gates and those of every permission it requires.

        Its own are the gate of its domain and its module's. The module is the ``feature`` its addon declares in
        ``_liwan_capability_definitions``. Without one it is the longest dotted prefix of the key that is a registered
        boolean: ``<app>.<module>.read`` follows ``<app>.<module>`` as well as ``<app>.enabled``.

        ``_liwan_permission_dependencies`` names what it requires, directly or through another permission: a role that
        holds it without them cannot be saved, so it is as closed as the first of them.
        """
        booleans = set(self._liwan_registry()._liwan_boolean_keys())
        access = self.env['liwan.access.service']
        definitions = access._liwan_capability_map()
        dependencies = access._liwan_permission_dependencies()

        def own_gates(key):
            parts = key.split('.')
            prefixes = ('.'.join(parts[:length]) for length in range(len(parts) - 1, 0, -1))
            module = definitions.get(key, {}).get('feature') or next((prefix for prefix in prefixes if prefix in booleans), None)
            return ({f'{parts[0]}.enabled'} & booleans) | ({module} - {None})

        def with_required(key):
            found, pending = set(), {key}
            while pending:
                found |= pending
                pending = {required for item in pending for required in dependencies.get(item, ())} - found
            return found

        return {
            permission: {gate for key in with_required(permission.key) for gate in own_gates(key)}
            for permission in permissions
        }

    @api.model
    def _liwan_gates_granted(self, gates):
        """The policy grants every one of GATES now; a feature only retained for reading is not granted."""
        payload = self._liwan_features_payload()
        return all(payload.get(gate) is True for gate in gates)

    @api.model
    def _liwan_role_always_open(self, role):
        """The employee role, or one holding a liwan_core system permission (a ``SYSTEM_PERMISSIONS`` key), including a
        mixed role like ``system_admin`` that also holds meetings permissions: no policy closes it."""
        return role.key == EMPLOYEE_ROLE or not SYSTEM_PERMISSIONS.isdisjoint(role.permission_ids.mapped('key'))

    @api.model
    def _liwan_entitled_admin_roles(self):
        """Role keys the first administrator is GRANTED: ``employee`` and the administrator roles whose every domain gate is granted.

        What a picker offers is another question, answered by ``_liwan_unlisted_roles``. Installed modules never decide
        either: every application of the release is installed in every tenant.
        """
        roles = self.env['liwan.access.role']
        keys = []
        for key in (EMPLOYEE_ROLE, *self.env['liwan.access.service']._liwan_legacy_admin_roles()):
            role = roles.search([('key', '=', key)], limit=1)
            if role and (
                self._liwan_role_always_open(role) or self._liwan_gates_granted(self._liwan_domain_gates(role.permission_ids))
            ):
                keys.append(key)
        return keys

    @api.model
    def _liwan_unlisted_roles(self):
        """Built-in roles no list or picker OFFERS; what the first administrator is granted is ``_liwan_entitled_admin_roles``.

        A role follows the application whose addon owns it, whatever permissions a bridge adds. A role of an addon without
        an application gate (a bridge or a foundation) needs every application its permissions belong to. Either way one of
        its permissions must work now, its module included. A custom role is always listed.
        """
        roles = self.env['liwan.access.role'].with_context(active_test=False).search([('type', '=', 'built_in')])
        owners = {role_id: xmlid.split('.')[0] for role_id, xmlid in roles.get_external_id().items()}
        application_gates = {
            item['owner']: key for key, item in self._liwan_registry()._liwan_feature_map().items()
            if item['type'] == 'boolean' and key.endswith('.enabled')
        }
        gates = self._liwan_permission_gates(roles.permission_ids)

        def offered(role):
            if self._liwan_role_always_open(role):
                return True
            own = application_gates.get(owners[role.id])
            return self._liwan_gates_granted({own} if own else self._liwan_domain_gates(role.permission_ids)) and any(
                self._liwan_gates_granted(gates[permission]) for permission in role.permission_ids
            )

        return roles.filtered(lambda role: not offered(role))

    @api.model
    def _liwan_hidden_permission_keys(self):
        """Keys no client is told about in this commercial mode: the workspace subscription is commercial, so SaaS only."""
        return frozenset() if self._liwan_profile().commercial_mode == 'saas' else frozenset({SUBSCRIPTION_PERMISSION})

    @api.model
    def _liwan_listed_permissions(self):
        """The permissions that can still grant something: those whose gates are all readable.

        A key hidden in this commercial mode is not listed at all.

        A closed application kept for reading still serves its reads to whoever holds the permission, so an administrator
        must see it and be able to take it away.
        """
        readable = set(self._liwan_readable_features())
        permissions = self.env['liwan.access.permission'].search([], order='key')
        gates = self._liwan_permission_gates(permissions)
        hidden = self._liwan_hidden_permission_keys()
        return permissions.filtered(lambda permission: gates[permission] <= readable and permission.key not in hidden)

    @api.model
    def _liwan_legacy_features_for(self, selected_modules):
        """One-shot legacy grants, derived from the feature registry.

        Every feature an application registers is granted when the
        application is selected (booleans on, limits unlimited) and withheld
        when it is installed but not selected (booleans off, limits
        unlimited). Platform features are always present. Applications
        register their features, so the platform names none of them.
        """
        selected = set(selected_modules)
        installed = set(self._liwan_installed_modules())
        features = {}
        for key, item in sorted(self._liwan_registry()._liwan_feature_map().items()):
            module_id = item['module']
            boolean = item['type'] == 'boolean'
            if module_id == 'liwan_platform' or module_id in selected:
                features[key] = True if boolean else None
            elif module_id in installed:
                features[key] = False if boolean else None
        return features
