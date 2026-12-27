# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import re
import sys
import time
from contextlib import contextmanager

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .entitlement_service_seats import DEFER_BRANCH_REOPENING
from .read_only_guard import PROFILE_COUNTER_CONTEXT, PROFILE_COUNTER_TOKEN
from odoo.addons.liwan_platform.commercial_config import SOURCES, load_classification
from odoo.addons.liwan_platform.models.bigint import BigInteger
from odoo.addons.liwan_platform.models.entitlement_service import (
    OPERATOR_CONTEXT,
    POLICY_FIELDS,
    TRIAL_POLICY_FIELDS,
)

_logger = logging.getLogger(__name__)
# Set only by `_liwan_add_ai_paid`: the one writer of `ai_paid_total`.
AI_PAID_CONTEXT = 'liwan_platform.ai_paid_total'
# Set only by `_liwan_set_storage_used`: the one writer of `storage_used_bytes`.
STORAGE_USED_CONTEXT = 'liwan_platform.storage_used_bytes'
# Key in the cursor's postcommit data of the timed profile row lock the transaction holds.
LOCK_TIMING = 'liwan_platform.profile_lock_timing'

# LiwanOS's accounting baseline. The root company is Saudi before `account` installs, so stock
# loads the `sa` chart and its VAT taxes (`account/models/ir_module.py`, `IrModuleModule.write`)
# and every pricelist stock creates later takes the SAR company currency. This module's install
# hook runs first: Odoo installs modules by dependency depth and it depends on `liwan_core` only.
BASELINE_COUNTRY = 'base.sa'
BASELINE_CURRENCY = 'base.SAR'
# Stock builds absolute links (payment return and webhook URLs, mail links) from `web.base.url`
# and rewrites it from the request root at every administrator sign-in unless
# `web.base.url.freeze` is set; behind LiwanOS's edge that root is never the public host.
PUBLIC_HOST_PATTERN = re.compile(
    r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+',
)


def _time_lock(cr, line, started, acquired):
    """Log one line for a profile row lock: at once when it was not acquired, else when the transaction ends.

    A rollback to a savepoint releases the row earlier than this reports.
    """
    wait_ms = ((acquired or time.monotonic()) - started) * 1000

    def log():
        hold_ms = None if acquired is None else round((time.monotonic() - acquired) * 1000, 1)
        _logger.debug(
            'tenant profile lock: operation=%s mode=%s bytes=%s wait_ms=%.1f hold_ms=%s',
            line['operation'], line['mode'], line['bytes'], wait_ms, hold_ms,
        )

    if acquired is None:
        log()
        return
    cr.postcommit.data[LOCK_TIMING] = line
    cr.postcommit.add(log)
    cr.postrollback.add(log)


class LiwanTenantProfile(models.Model):
    _name = 'liwan.tenant.profile'
    _description = 'LiwanOS tenant profile'
    _liwan_scope = 'tenant'

    singleton_key = fields.Char(default='tenant', required=True)
    root_company_id = fields.Many2one(
        'res.company', required=True, ondelete='restrict', index=True,
    )
    commercial_mode = fields.Selection(
        [('saas', 'SaaS'), ('non_saas', 'Independent')], required=True,
    )
    entitlement_source = fields.Selection(
        [('control_plane', 'Control plane'), ('local_policy', 'Local policy')], required=True,
    )
    _commercial_pair = models.Constraint(
        "CHECK ((commercial_mode = 'saas' AND entitlement_source = 'control_plane') "
        "OR (commercial_mode = 'non_saas' AND entitlement_source = 'local_policy'))",
        'liwan commercial mode and entitlement source must match',
    )
    _independent_cutoff = models.Constraint(
        "CHECK (commercial_mode != 'non_saas' OR valid_until IS NULL)",
        'independent installations cannot have a subscription expiry',
    )
    _independent_commercial_cutoff = models.Constraint(
        "CHECK (commercial_mode != 'non_saas' OR commercial_valid_until IS NULL)",
        'independent installations cannot have a commercial subscription expiry',
    )

    solution = fields.Char()
    tier = fields.Char()
    status = fields.Selection(
        [('active', 'Active'), ('suspended', 'Suspended')],
        default='active', required=True,
    )
    # Why a suspended tenant is stopped: `non_payment` keeps sign-in and reads open (read-only until the invoice is
    # paid), `vendor` (or empty, the safe default) is the full lockout. Empty whenever the status is active.
    suspension_reason = fields.Selection(
        [('non_payment', 'Non-payment'), ('vendor', 'Vendor')], copy=False,
    )
    # A disposable 24-hour demo workspace: it sends nothing outward (`_liwan_external_comms_allowed`) and locks at
    # `demo_expires_at` (naive UTC, empty in the sealed golden template, so the state stays active while it is seeded).
    is_demo = fields.Boolean(default=False, required=True, copy=False)
    demo_expires_at = fields.Datetime(copy=False)
    _demo_expiry_needs_demo = models.Constraint(
        'CHECK(is_demo OR demo_expires_at IS NULL)',
        'only a demo workspace has a demo expiry',
    )
    _demo_is_saas = models.Constraint(
        "CHECK(NOT is_demo OR commercial_mode = 'saas')",
        'a demo workspace is a SaaS tenant',
    )
    valid_until = fields.Date()
    # Commercial subscription expiry, written by the control plane; separate from the
    # classification cutoff `valid_until`, which stays the operator/migration record.
    commercial_valid_until = fields.Date()
    # Monotonic writer revision: a late job may not overwrite a newer expiry.
    commercial_valid_until_revision = fields.Integer(default=0, required=True)
    trial_ends_at = fields.Datetime()
    post_trial_features = fields.Json()
    post_trial_modules = fields.Json()
    post_trial_digest = fields.Char()
    features = fields.Json()
    retained_read_features = fields.Json()
    terminology = fields.Json()
    policy_revision = fields.Integer(default=0, required=True)
    quota_revision = fields.Integer(default=0, required=True)
    support_access_enabled = fields.Boolean(default=True, required=True)
    commercial_revision_id = fields.Char()
    commercial_digest = fields.Char()
    commercial_applied_at = fields.Datetime()
    # The tenant's trial period for the AI assistant's free allowance (naive UTC); both null means no trial. Written by
    # the policy delivery, read by liwan_ai through `models/usage_window.py`.
    ai_trial_start = fields.Datetime()
    ai_trial_end = fields.Datetime()
    # Running total of the AI charges taken from the prepaid balance (cost units, never decreasing): the sum of every
    # `liwan.ai.usage.charge_paid`, kept by `_liwan_add_ai_paid` under the profile row lock so no check sums the ledger.
    ai_paid_total = BigInteger(required=True, default=0)
    _ai_paid_total_positive = models.Constraint('CHECK(ai_paid_total >= 0)', 'the AI paid total cannot be negative')
    # Bytes of every `type = 'binary'` attachment, the single source for storage claims and usage. It is an int8 because bytes
    # pass the 2^31 limit of `fields.Integer` at 2 GiB. Claims move it under the row lock; `_liwan_recount_storage` rewrites it
    # from the attachment table to repair drift (SQL deletes that bypass `unlink`, a changed limit, a daily cron).
    storage_used_bytes = BigInteger(required=True, default=0)
    _storage_used_bytes_positive = models.Constraint(
        'CHECK(storage_used_bytes >= 0)', 'the storage total cannot be negative',
    )
    _ai_trial_period = models.Constraint(
        'CHECK ((ai_trial_start IS NULL AND ai_trial_end IS NULL) '
        'OR (ai_trial_start IS NOT NULL AND ai_trial_end > ai_trial_start))',
        'the AI trial needs a start and a later end, or neither',
    )

    _singleton = models.Constraint(
        'UNIQUE(singleton_key)',
        'liwan tenant profile is a singleton',
    )
    _singleton_key = models.Constraint(
        "CHECK(singleton_key = 'tenant')",
        "liwan tenant profile only accepts the 'tenant' key",
    )
    _policy_revision_positive = models.Constraint(
        'CHECK(policy_revision >= 0)',
        'liwan tenant policy revision cannot be negative',
    )
    _commercial_expiry_revision_positive = models.Constraint(
        'CHECK(commercial_valid_until_revision >= 0)',
        'commercial expiry revision cannot be negative',
    )
    _quota_revision_positive = models.Constraint(
        'CHECK(quota_revision >= 0)',
        'liwan tenant quota revision cannot be negative',
    )

    @api.model
    def _liwan_xmlid_vals(self, profile):
        return {
            'module': 'liwan_platform',
            'name': 'tenant_profile',
            'model': 'liwan.tenant.profile',
            'res_id': profile.id,
            'noupdate': True,
        }

    @api.model
    def _liwan_ensure_xmlid(self, profile):
        existing = self.env.ref('liwan_platform.tenant_profile', raise_if_not_found=False)
        if existing:
            if existing != profile:
                raise ValidationError(self.env._(
                    'liwan_platform: tenant_profile xmlid points at a different record.',
                ))
            return existing
        self.env['ir.model.data'].create(self._liwan_xmlid_vals(profile))
        return profile

    @api.model
    def _liwan_ensure_root_company(self):
        existing = self.search([], limit=2)
        if existing:
            if len(existing) != 1:
                raise ValidationError(self.env._(
                    'liwan_platform: multiple tenant profiles exist; refuse to guess.',
                ))
            self._liwan_ensure_xmlid(existing)
            return existing
        self.env.cr.execute(
            'SELECT id, name FROM res_company WHERE parent_id IS NULL ORDER BY id',
        )
        roots = self.env.cr.fetchall()
        if len(roots) != 1:
            names = ', '.join(f'{row[0]}:{row[1]}' for row in roots) or '(none)'
            raise ValidationError(self.env._(
                'liwan_platform: cannot guess root company; found %(count)s roots (%(names)s). '
                'Set liwan.tenant.profile.root_company_id explicitly.',
                count=len(roots),
                names=names,
            ))
        profile = self.create({
            'singleton_key': 'tenant',
            'root_company_id': roots[0][0],
        })
        self._liwan_ensure_xmlid(profile)
        return profile

    def _liwan_apply_accounting_baseline(self):
        """Make the root company Saudi (country and currency) before accounting installs."""
        self.ensure_one()
        self.root_company_id.write({
            'country_id': self.env.ref(BASELINE_COUNTRY).id,
            'currency_id': self.env.ref(BASELINE_CURRENCY).id,
        })

    def _liwan_set_public_origin(self, host):
        """Pin `web.base.url` to the tenant's https host and freeze it (trusted operator only).

        Caller: the shared provision effect (`tools/shared_saas_lifecycle/odoo_effect.py`) with the tenant's routed host.
        """
        self._liwan_require_operator()
        if not isinstance(host, str) or not PUBLIC_HOST_PATTERN.fullmatch(host):
            raise ValidationError(self.env._('The public host must be a lowercase DNS name.'))
        params = self.env['ir.config_parameter']
        params.set_param('web.base.url', f'https://{host}')
        params.set_param('web.base.url.freeze', True)

    @api.model
    def _liwan_policy_initialized(self, profile=None):
        profile = profile or self.search([], limit=1)
        return bool(profile and profile.policy_revision >= 1 and profile.features)

    @api.model
    def _liwan_initialize_legacy_policy(self, selected_modules):
        """One-shot grants for a freshly installed product. Never rewrites a configured tenant."""
        profile = self._liwan_ensure_root_company()
        if self._liwan_policy_initialized(profile):
            return profile
        unknown = set(selected_modules) - set(self.env['liwan.feature.registry']._liwan_module_map())
        if unknown:
            raise ValidationError(self.env._(
                'liwan_platform: unknown selected modules %(modules)s',
                modules=', '.join(sorted(unknown)),
            ))
        service = self.env['liwan.entitlement.service']
        features = service._liwan_legacy_features_for(selected_modules)
        retained = [
            key for key, value in features.items()
            if value is True
        ]
        profile.with_context(**{OPERATOR_CONTEXT: True}).write({
            'status': 'active',
            'valid_until': False,
            'features': features,
            'retained_read_features': retained,
            'terminology': {},
            'support_access_enabled': True,
            'policy_revision': 1,
            'quota_revision': profile.quota_revision or 0,
        })
        return profile

    def _register_hook(self):
        super()._register_hook()
        self._liwan_register_missing_features()

    @api.model
    def _liwan_register_missing_features(self):
        """Close, in the stored policy, every installed application key it lacks.

        Runs once per registry load, so an application installed (or a key an
        application adds in an upgrade) after the tenant's one-shot policy gets
        its default-closed value once, and the next full policy write is not
        refused for omitting it. It never grants and never changes a stored
        value. An uninitialized tenant is left to its first policy write; a
        policy that cannot be completed (a new platform key needs a migration)
        is logged and left unchanged rather than stopping the server.
        """
        try:
            return self._liwan_register_missing_features_unguarded()
        except ValidationError as error:
            _logger.warning('liwan_platform: the stored policy cannot take its closed keys: %s', error)
        except Exception:
            _logger.warning('liwan_platform: closed application keys were not registered', exc_info=True)
        return False

    @api.model
    def _liwan_register_missing_features_unguarded(self):
        profiles = self.search([], limit=2)
        if len(profiles) != 1 or not self._liwan_policy_initialized(profiles):
            return False
        service = self.env['liwan.entitlement.service']
        with self.env.cr.savepoint():
            # Unlocked fast path: nothing missing means no lock and no write. It
            # reads inside the savepoint so a failing read cannot poison the
            # registry-load transaction.
            if not self._liwan_missing_features(profiles, service):
                return False
            profile = profiles._liwan_lock()
            completed = self._liwan_missing_features(profile, service)
            if not completed:
                return False
            profile.with_context(**{OPERATOR_CONTEXT: True}).write({
                'features': completed,
                'retained_read_features': list(profile.retained_read_features or []),
            })
        return True

    @api.model
    def _liwan_missing_features(self, profile, service):
        """The completed feature map when the stored one lacks a key, else an empty dict."""
        current = profile.features
        if not isinstance(current, dict):
            return {}
        completed = service._liwan_close_unlisted_features(current)
        return completed if completed != current else {}

    def _liwan_lock(self, *, shared=False):
        self.ensure_one()
        line = None
        if _logger.isEnabledFor(logging.DEBUG):
            held = self.env.cr.postcommit.data.get(LOCK_TIMING)
            mode = 'share' if shared else 'update'
            # Time the first acquisition and a share-to-update upgrade; taking a held lock again never waits.
            if held is None or (held['mode'] == 'share' and not shared):
                line = {'operation': sys._getframe(1).f_code.co_name, 'mode': mode, 'bytes': None}
        started = time.monotonic()
        acquired = None
        try:
            self.env.cr.execute(
                ('SELECT id FROM liwan_tenant_profile WHERE id = %s FOR SHARE'
                 if shared else 'SELECT id FROM liwan_tenant_profile WHERE id = %s FOR UPDATE'),
                [self.id],
            )
            acquired = time.monotonic()
        finally:
            if line:
                _time_lock(self.env.cr, line, started, acquired)
        self.invalidate_recordset()
        return self.browse(self.id)

    def _liwan_add_ai_paid(self, amount):
        """Add ``amount`` cost units to the running total of AI charges paid from the balance, under the row lock.

        The only writer of ``ai_paid_total``: ``write`` refuses the field unless this method's context is set, and refuses a
        decrease. It needs the profile as `_liwan_profile()` returns it (an elevated record), which is how the deduction path
        already holds it; no caller elevates anything for this.
        """
        self.ensure_one()
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise ValidationError(self.env._('The AI paid total only increases by a positive amount.'))
        locked = self._liwan_lock()
        # The read-only fence lets this one field through: the charge belongs to a call already made, so its receipt is
        # recorded whatever the tenant's state became since, and a new paid call is refused where it starts.
        locked.with_context(**{
            AI_PAID_CONTEXT: True, PROFILE_COUNTER_CONTEXT: PROFILE_COUNTER_TOKEN,
        }).write({'ai_paid_total': locked.ai_paid_total + amount})

    def _liwan_set_storage_used(self, total):
        """Write the storage total under the row lock. The only writer of ``storage_used_bytes``; returns the previous total."""
        self.ensure_one()
        locked = self._liwan_lock()
        previous = locked.storage_used_bytes
        locked.with_context(**{STORAGE_USED_CONTEXT: True}).write({'storage_used_bytes': total})
        if held := self.env.cr.postcommit.data.get(LOCK_TIMING):
            held['bytes'] = (held['bytes'] or 0) + total - previous
        return previous

    def _liwan_bump_quota_revision(self):
        self.ensure_one()
        locked = self._liwan_lock()
        # The read-only fence lets this one field through: a run a read-only tenant keeps (the free help agent) claims the
        # same budget, and the counter is the platform's bookkeeping, not a change to what the tenant may do.
        locked.with_context(**{
            OPERATOR_CONTEXT: True, PROFILE_COUNTER_CONTEXT: PROFILE_COUNTER_TOKEN,
        }).write({'quota_revision': locked.quota_revision + 1})
        return locked.quota_revision

    def _liwan_require_policy_source(self, source):
        """Internal service boundary, never an RPC or caller-supplied context grant."""
        self.ensure_one()
        if not self.env.su:
            raise AccessError(self.env._('A trusted local operator is required.'))
        if source not in SOURCES.values() or self.entitlement_source != source:
            raise AccessError(self.env._('Policy source is not permitted for this installation.'))
        return True

    @api.constrains('commercial_mode', 'entitlement_source', 'valid_until', 'commercial_valid_until')
    def _liwan_check_commercial_mode(self):
        for record in self:
            if SOURCES.get(record.commercial_mode) != record.entitlement_source:
                raise ValidationError(self.env._('Commercial mode and policy source must match.'))
            if record.commercial_mode == 'non_saas' and (record.valid_until or record.commercial_valid_until):
                raise ValidationError(self.env._('Independent installations cannot have a subscription expiry.'))

    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get('ai_paid_total') for vals in vals_list):
            # A new tenant has spent nothing: the total moves only through `_liwan_add_ai_paid` (the write guard is below),
            # and a start above zero would block the assistant for a tenant that never used it.
            raise ValidationError(self.env._('The AI paid total starts at zero and moves only through the AI deduction.'))
        if any(vals.get('storage_used_bytes') for vals in vals_list):
            raise ValidationError(self.env._('The storage total starts at zero and moves only through the storage service.'))
        if self.search([], limit=1) or len(vals_list) != 1:
            raise ValidationError(self.env._('liwan tenant profile is a singleton.'))
        if not self.env.su:
            raise AccessError(self.env._('A trusted local operator is required.'))
        vals = dict(vals_list[0])
        if TRIAL_POLICY_FIELDS.intersection(vals):
            raise ValidationError(self.env._('Apply the trial policy after the tenant has been initialized.'))
        classification = load_classification(self.env.cr.dbname, fields.Date.to_date(vals.get('valid_until')))
        for key in ('commercial_mode', 'entitlement_source'):
            if key in vals and vals[key] != classification[key]:
                raise ValidationError(self.env._('Classification differs from the local operator input.'))
            vals[key] = classification[key]
        if classification['clear_valid_until']:
            vals['valid_until'] = False
        vals.setdefault('status', 'active')
        vals.setdefault('support_access_enabled', True)
        vals.setdefault('policy_revision', 0)
        vals.setdefault('quota_revision', 0)
        vals.setdefault('features', {})
        vals.setdefault('retained_read_features', [])
        vals.setdefault('terminology', {})
        return super().create([vals])

    def write(self, vals):
        if {'commercial_mode', 'entitlement_source'}.intersection(vals):
            raise AccessError(self.env._('Commercial classification is immutable; conversion requires a separate procedure.'))
        if (vals.get('valid_until') or vals.get('commercial_valid_until')) and any(record.commercial_mode == 'non_saas' for record in self):
            raise ValidationError(self.env._('Independent installations cannot have a subscription expiry.'))
        if 'storage_used_bytes' in vals and not (self.env.su and self.env.context.get(STORAGE_USED_CONTEXT)):
            raise AccessError(self.env._('The storage total is kept by the storage service only.'))
        if 'ai_paid_total' in vals:
            self._liwan_check_ai_paid(vals['ai_paid_total'])
        policy_keys = POLICY_FIELDS.intersection(vals)
        trusted = self.env.su and self.env.context.get(OPERATOR_CONTEXT)
        if policy_keys and not trusted:
            raise AccessError(self.env._(
                'liwan tenant policy can only be changed by a trusted operator.',
            ))
        if not policy_keys:
            return super().write(vals)
        if len(self) != 1:
            raise ValidationError(self.env._('liwan tenant profile is a singleton.'))
        service = self.env['liwan.entitlement.service']
        next_vals = dict(vals)
        if TRIAL_POLICY_FIELDS.intersection(vals):
            self._liwan_validate_trial_policy(next_vals, service)
        if 'status' in next_vals and next_vals['status'] not in ('active', 'suspended'):
            raise ValidationError(self.env._('liwan_platform: status must be active or suspended'))
        if {'status', 'suspension_reason'}.intersection(next_vals):
            self._liwan_validate_suspension(next_vals)
        if 'features' in next_vals:
            next_vals['features'] = service._liwan_validate_features(next_vals['features'], commercial_mode=self.commercial_mode)
        if 'retained_read_features' in next_vals:
            next_vals['retained_read_features'] = service._liwan_validate_retained(
                next_vals['retained_read_features'], next_vals.get('features', self.features or {}),
            )
        elif next_vals.get('trial_ends_at', self.trial_ends_at):
            # Owner decision 2026-11-18: while a trial deadline is set (before or after it passes, until
            # the cron applies the fallback) a trial grant never becomes readable after closing; only
            # what the customer keeps after the trial (plan base and paid lines) does.
            if {'features', 'post_trial_features'}.intersection(next_vals):
                next_vals['retained_read_features'] = service._liwan_merge_retained(
                    self.retained_read_features, next_vals.get('post_trial_features', self.post_trial_features),
                )
        elif 'features' in next_vals:
            next_vals['retained_read_features'] = service._liwan_merge_retained(
                self.retained_read_features, next_vals['features'],
            )
        if 'terminology' in next_vals:
            next_vals['terminology'] = service._liwan_validate_terminology(next_vals['terminology'])
        policy_touch = set(next_vals) & (
            POLICY_FIELDS - {
                'quota_revision', 'policy_revision', 'commercial_revision_id',
                'commercial_digest', 'commercial_applied_at',
            }
        )
        if policy_touch and 'policy_revision' not in next_vals:
            next_vals['policy_revision'] = (self.policy_revision or 0) + 1
        if 'policy_revision' in next_vals and next_vals['policy_revision'] < 0:
            raise ValidationError(self.env._('liwan_platform: revisions cannot be negative'))
        if 'quota_revision' in next_vals and next_vals['quota_revision'] < 0:
            raise ValidationError(self.env._('liwan_platform: revisions cannot be negative'))
        storage_policy_changed = 'features' in next_vals or bool(TRIAL_POLICY_FIELDS.intersection(next_vals))
        if storage_policy_changed:
            service._liwan_invalidate_storage_plan()
        result = super().write(next_vals)
        if storage_policy_changed:
            # A new limit always starts from an exact total.
            service._liwan_recount_storage()
            service._liwan_invalidate_storage_plan()
        if 'features' in next_vals:
            service._liwan_settle_excess()
        if 'support_access_enabled' in next_vals:
            self._liwan_drop_access_caches()
        return result

    def _liwan_drop_access_caches(self):
        """Forget the capability sets, record rule domains and computed fields that predate a move of the support switch.

        A field computed from the capabilities and not stored (the companies a record rule reads on the user, for
        example) sits in the environment cache, so that one goes first. The registry cache is dropped now for this
        transaction and again after the commit, when the other workers are told too: an operator command commits
        without the final signaling step of an HTTP request.
        """
        self.env.invalidate_all()
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        registry = self.env.registry
        registry.clear_cache()

        def publish():
            registry.clear_cache()
            if registry.ready:
                registry.signal_changes()

        self.env.cr.postcommit.add(publish)

    def _liwan_validate_suspension(self, vals):
        """A reason belongs to a suspended status only; an active status clears it."""
        self.ensure_one()
        reason = vals.get('suspension_reason', self.suspension_reason) or False
        if reason not in (False, 'non_payment', 'vendor'):
            raise ValidationError(self.env._('liwan_platform: suspension reason must be non_payment or vendor'))
        if vals.get('status', self.status) == 'active':
            if reason and 'suspension_reason' in vals:
                raise ValidationError(self.env._('liwan_platform: an active tenant has no suspension reason'))
            reason = False
        vals['suspension_reason'] = reason

    def _liwan_validate_trial_policy(self, vals, service):
        self.ensure_one()
        try:
            deadline = fields.Datetime.to_datetime(vals.get('trial_ends_at', self.trial_ends_at))
        except (TypeError, ValueError) as error:
            raise ValidationError(self.env._('The trial deadline must be a UTC date and time.')) from error
        revision = vals.get('commercial_valid_until_revision', self.commercial_valid_until_revision)
        if type(revision) is not int or revision < self.commercial_valid_until_revision:
            raise ValidationError(self.env._('The trial policy writer revision is stale.'))
        keys = ('post_trial_features', 'post_trial_modules', 'post_trial_digest')
        features = vals.get('post_trial_features', self.post_trial_features)
        modules = vals.get('post_trial_modules', self.post_trial_modules or [])
        digest = vals.get('post_trial_digest', self.post_trial_digest)
        if not deadline:
            if any(vals.get(key) for key in keys):
                raise ValidationError(self.env._('A trial fallback requires a deadline.'))
            if 'trial_ends_at' in vals:
                vals.update(dict.fromkeys(keys, False))
            return

        if self.commercial_mode != 'saas':
            raise ValidationError(self.env._('Only a SaaS tenant can have a trial policy.'))
        if deadline != self.trial_ends_at and deadline > service._liwan_trial_now() and self.commercial_revision_id:
            target = vals.get('commercial_revision_id', self.commercial_revision_id)
            active_trial = self.trial_ends_at and not service._liwan_post_trial_due(self)
            if target == self.commercial_revision_id and (not active_trial or revision <= self.commercial_valid_until_revision):
                raise ValidationError(self.env._('Reopening an expired trial requires a new commercial revision.'))
            if not active_trial and (not target or 'features' not in vals or 'commercial_digest' not in vals):
                raise ValidationError(self.env._('Reopening an expired trial requires a complete commercial target.'))

        if (
            not isinstance(features, dict) or 'branches.extra_limit' not in features
            or not isinstance(modules, list) or len(modules) > 256
            or not all(isinstance(module, str) and re.fullmatch(r'(?:liwan|customer)_[a-z0-9_]+', module) for module in modules)
            or len(set(modules)) != len(modules)
            or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
        ):
            raise ValidationError(self.env._('A trial requires a complete fallback entitlement and digest.'))
        vals['post_trial_features'] = service._liwan_validate_features(
            service._liwan_close_unlisted_features(features),
        )
        vals['commercial_valid_until'] = False

    def _liwan_apply_post_trial(self):
        self._liwan_require_operator()
        service = self.env['liwan.entitlement.service']
        self._liwan_lock()
        if not service._liwan_post_trial_due(self):
            return False
        kept = service._liwan_close_unlisted_features(service._liwan_features_payload(self))
        self.write({
            'features': kept,
            'retained_read_features': service._liwan_merge_retained(service._liwan_retained(self), kept),
            'commercial_digest': self.post_trial_digest,
            'commercial_valid_until': False,
            'trial_ends_at': False,
        })
        return True

    @api.model
    def _liwan_cron_apply_post_trial(self):
        service = self.env['liwan.entitlement.service']
        due = self.search([('trial_ends_at', '<=', service._liwan_trial_now())], limit=1)
        if due:
            due.with_context(**{OPERATOR_CONTEXT: True})._liwan_apply_post_trial()

    @api.model
    def _liwan_cron_recount_storage(self):
        self.env['liwan.entitlement.service']._liwan_recount_and_settle_storage()

    def _liwan_check_ai_paid(self, value):
        """The running total of paid AI charges moves only up and only through ``_liwan_add_ai_paid``.

        Not a policy field (the control plane never delivers it and a charge must not bump the policy revision), so it has its own
        flag with the same shape as the operator guard: an elevated environment carrying the context set by that method. A
        database CHECK cannot compare old and new values, so the decrease is refused here.
        """
        if not (self.env.su and self.env.context.get(AI_PAID_CONTEXT)):
            raise AccessError(self.env._('The AI paid total is kept by the AI deduction only.'))
        if any(value < record.ai_paid_total for record in self):
            raise ValidationError(self.env._('The AI paid total cannot decrease.'))

    def _liwan_require_operator(self):
        self.ensure_one()
        if not (self.env.su and self.env.context.get(OPERATOR_CONTEXT)):
            raise AccessError(self.env._('A trusted local operator is required.'))

    @contextmanager
    def _liwan_defer_branch_reopening(self):
        """Reserve full seats for ordered branches before reopening automatic excess."""
        self._liwan_require_operator()
        cr = self.env.cr
        if DEFER_BRANCH_REOPENING in cr.cache:
            yield
            return
        with cr.savepoint():
            self._liwan_lock()
            # Mid-operation flushes can run and clear precommit callbacks.
            cr.cache[DEFER_BRANCH_REOPENING] = True
            try:
                yield
            finally:
                cr.cache.pop(DEFER_BRANCH_REOPENING)
            self.env['liwan.entitlement.service']._liwan_settle_branches()

    def _liwan_grant_opened_admin_roles(self, login, roles_before):
        """Give the enrolment administrator the roles a policy change newly opened.

        ROLES_BEFORE are the administrator roles the previous policy opened. Only
        the roles open now and not before are assigned, to the active internal
        user whose login the control plane recorded at enrolment, in the root
        company. Nothing is ever revoked; without a login or a matching user
        nothing is granted. Returns the granted role keys.
        """
        self._liwan_require_operator()
        previous = set(roles_before or ())
        opened = [
            key for key in self.env['liwan.entitlement.service']._liwan_entitled_admin_roles()
            if key not in previous
        ]
        if not opened:
            return []
        if not login or not isinstance(login, str):
            _logger.info('liwan_platform: no enrolment administrator login; opened roles %s not granted', opened)
            return []
        user = self.env['res.users'].search(
            [('login', '=', login), ('active', '=', True), ('share', '=', False)], limit=1,
        )
        if not user:
            _logger.info('liwan_platform: enrolment administrator is not an active internal user; roles not granted')
            return []
        company = self.root_company_id
        granted = []
        for key in opened:
            role = self.env['liwan.access.role'].search([('key', '=', key)], limit=1)
            if not role:
                continue
            assignment = self.env['liwan.access.assignment'].search([
                ('user_id', '=', user.id), ('role_id', '=', role.id), ('company_id', '=', company.id),
            ])
            if not assignment:
                self.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'role_id': role.id, 'company_id': company.id,
                })
            granted.append(key)
        return granted

    def _liwan_apply_branches(self, operation_id, target_revision_id, branches):
        """Bind control-plane branches to child companies of the root company.

        Operator-only and idempotent per branch uid; returns the Odoo company id
        for each requested branch.
        """
        self._liwan_require_operator()
        if not operation_id or not isinstance(branches, (list, tuple)):
            msg = 'branch_binding_invalid'
            raise ValidationError(msg)
        requested = {}
        for item in branches:
            uid = item.get('branch_id') if isinstance(item, dict) else None
            name = item.get('name') if isinstance(item, dict) else None
            if not uid or not isinstance(uid, str) or not name or not isinstance(name, str):
                msg = 'branch_binding_invalid'
                raise ValidationError(msg)
            if uid in requested and requested[uid] != name:
                msg = 'branch_binding_conflict'
                raise ValidationError(msg)
            requested[uid] = name
        profile = self._liwan_lock()
        Branch = self.env['liwan.tenant.branch']
        existing = Branch.search([('branch_uid', 'in', list(requested))])
        by_uid = {branch.branch_uid: branch for branch in existing}
        for branch in existing:
            if (
                branch.state != 'active'
                or branch.company_id.parent_id != profile.root_company_id
            ):
                msg = 'branch_binding_conflict'
                raise ValidationError(msg)
        new_uids = [uid for uid in requested if uid not in by_uid]
        if new_uids:
            active_count = self.env['liwan.entitlement.service']._liwan_count_full_branches()
            self.env['liwan.entitlement.service'].require_within_limit(
                'branches.extra_limit', active_count + len(new_uids),
            )
        result = []
        for uid, name in requested.items():
            branch = by_uid.get(uid)
            if not branch:
                company = self.env['res.company'].create({
                    'name': name,
                    'parent_id': profile.root_company_id.id,
                })
                branch = Branch.create({
                    'branch_uid': uid,
                    'company_id': company.id,
                    'operation_id': operation_id,
                    'target_revision_id': target_revision_id,
                    'state': 'active',
                })
            result.append({'branch_id': uid, 'odoo_company_id': branch.company_id.id})
        return result

    def _liwan_archive_branch(self, operation_id, branch_uid):
        self._liwan_require_operator()
        self._liwan_lock()
        branch = self.env['liwan.tenant.branch'].search([('branch_uid', '=', branch_uid)])
        if not branch:
            msg = 'branch_not_found'
            raise ValidationError(msg)
        branch.write({'state': 'archived', 'operation_id': operation_id})
        branch.company_id.write({'active': False})
        return branch.company_id

    def _liwan_restore_branch(self, operation_id, branch_uid):
        """Bring an archived branch back: same company and data, active again.

        Operator-only and idempotent; an active branch is left as it is, and the
        extra-branch limit is checked before the company is reactivated. A branch
        the settle made read-only is made full again; a customer's choice is kept.
        """
        self._liwan_require_operator()
        self._liwan_lock()
        branch = self.env['liwan.tenant.branch'].search([('branch_uid', '=', branch_uid)])
        if not branch:
            msg = 'branch_not_found'
            raise ValidationError(msg)
        if branch.state == 'active':
            return branch.company_id
        active_count = self.env['liwan.entitlement.service']._liwan_count_full_branches()
        self.env['liwan.entitlement.service'].require_within_limit(
            'branches.extra_limit', active_count + 1,
        )
        branch.company_id.write({'active': True})
        branch.write({'state': 'active', 'operation_id': operation_id})
        if branch.read_only:
            # The purchased seat is the restored branch's own, so an older read-only choice does not outlive the restore.
            self.env['liwan.entitlement.service']._liwan_apply_flags(
                branch, {'read_only': False, 'seat_choice': 'auto'},
            )
        return branch.company_id

    def _liwan_bind_user_to_branch(self, user, branch_uid):
        self._liwan_require_operator()
        branch = self.env['liwan.tenant.branch'].search([
            ('branch_uid', '=', branch_uid), ('state', '=', 'active'),
        ])
        if not branch or branch.company_id.root_id != self.root_company_id:
            msg = 'branch_binding_conflict'
            raise ValidationError(msg)
        user.write({
            'company_ids': [(6, 0, branch.company_id.ids)],
            'company_id': branch.company_id.id,
        })
        return user

    def unlink(self):
        raise ValidationError(self.env._('liwan tenant profile cannot be deleted.'))
