# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Private, durable support visits. No configured authority adapter means no access."""
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import monotonic, sleep

from psycopg2.errors import (
    DeadlockDetected,
    LockNotAvailable,
    SerializationFailure,
    UniqueViolation,
)

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, LockError

from . import support_broker_client
from .bigint import BigInteger
from .entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.support_entry import CheckedSupportEntry

_SWITCH_END = object()
TERMINAL_RESERVE = 0.3
LOCK_UNITS_MS = {'': 1, 'ms': 1, 's': 1000, 'min': 60000, 'h': 3600000, 'd': 86400000}


@dataclass(frozen=True, slots=True)
class SupportVisitAuthority:
    """Fresh server proof from the private adapter, never request/context metadata."""
    issuer: str
    subject: str
    grant_id: str
    employee_id: int
    employee_name: str
    reason: str
    workspace_id: str
    entry_id: str
    worker_user_id: int
    platform_granted: bool
    workspace_granted: bool


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _refuse():
    message = 'support_entry_refused'
    raise AccessError(message)


def _remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        _refuse()
    return seconds


@contextmanager
def _lock_budget(cursor, deadline):
    # Session configuration only; the savepoint restores SET LOCAL on errors.
    with cursor.savepoint(flush=False):
        cursor.execute('SHOW lock_timeout')
        previous = cursor.fetchone()[0]
        value = re.fullmatch(r'([0-9]+)(ms|s|min|h|d)?', previous)
        if not value:
            _refuse()
        configured_ms = int(value[1]) * LOCK_UNITS_MS[value[2] or '']

        def refresh():
            milliseconds = max(1, int(_remaining(deadline) * 1000))
            if configured_ms > 0:
                milliseconds = min(milliseconds, configured_ms)
            cursor.execute("SELECT set_config('lock_timeout', %s, true)", [f'{milliseconds}ms'])

        refresh()
        yield refresh
        cursor.execute("SELECT set_config('lock_timeout', %s, true)", [previous])


class LiwanSupportVisit(models.Model):
    _name = 'liwan.support.visit'
    _description = 'Private attributable support visit'
    _liwan_scope = 'tenant'
    _order = 'id desc'

    entry_id = fields.Char(required=True, index=True)
    workspace_id = fields.Char(required=True)
    issuer = fields.Char(required=True)
    subject = fields.Char(required=True)
    grant_id = fields.Char(required=True)
    employee_id = BigInteger(required=True)
    employee_name = fields.Char(required=True)
    reason = fields.Text(required=True)
    worker_user_id = fields.Many2one('res.users', required=True, ondelete='restrict')
    started_at = fields.Datetime(required=True)
    expires_at = fields.Datetime(required=True)
    entry_expires_at = fields.Datetime(required=True)
    ended_at = fields.Datetime()
    end_reason = fields.Selection([
        ('support_disabled', 'Support disabled'), ('authority_lost', 'Authority lost'),
        ('expired', 'Expired'), ('closed', 'Closed'),
    ])
    _entry_unique = models.Constraint('UNIQUE(entry_id)', 'Support entry already consumed.')
    _visit_duration = models.Constraint(
        "CHECK(expires_at = started_at + interval '30 minutes')", 'Support visits last at most thirty minutes.',
    )
    _end_pair = models.Constraint(
        'CHECK((ended_at IS NULL) = (end_reason IS NULL))', 'Support visit end needs a reason and time.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        _refuse()

    def write(self, vals):
        _refuse()

    def unlink(self):
        _refuse()

    @api.model
    def _liwan_local_workspace_id(self):
        """Bind the registry database to the immutable operator-mounted audience."""
        config = self._liwan_broker_config()
        return config.workspace_id if config else None

    @api.model
    def _liwan_live_authority(self, entry_id, deadline=None):
        """Fetch both original grants from the operator-mounted private Unix socket."""
        config = self._liwan_broker_config()
        worker = self.env.ref('liwan_platform.support_account', raise_if_not_found=False)
        if not config or not worker:
            return None
        body = support_broker_client.check_authority(config, entry_id, deadline)
        # The worker is local; a remote or browser-supplied user id is never accepted.
        return SupportVisitAuthority(**body, worker_user_id=worker.id, platform_granted=True, workspace_granted=True)

    @api.model
    def _liwan_broker_config(self):
        profile = self.env['liwan.entitlement.service']._liwan_profile()
        return support_broker_client.load_broker_config(os.environ, self.env.cr.dbname, profile.commercial_mode)

    @api.model
    def _liwan_operator_visits(self):
        """The HTTP adapter's narrow system identity for private support visits only."""
        return self.with_user(SUPERUSER_ID).with_context(**{OPERATOR_CONTEXT: True})

    @api.model
    def _liwan_session_visit(self, entry_id, worker_user_id, *, close=False, bind_audit=False, deadline=None):
        """Commit the terminal state independently of a refused request's rollback.

        A fresh write cursor is also mandatory for readonly HTTP routes. Never
        hold a business-request lock while contacting the broker.
        """
        deadline = monotonic() + support_broker_client.TIMEOUT if deadline is None else deadline
        if close:
            return self._liwan_terminal_session(entry_id, 'closed', deadline)
        # Reserve cleanup within the original budget, never after it. Every
        # retry rechecks grants with only the remaining authorization time.
        admission_deadline = deadline - TERMINAL_RESERVE
        for attempt in range(3):
            try:
                _remaining(admission_deadline)
                with self.env.registry.cursor() as cursor:
                    env = api.Environment(cursor, self.env.uid, {})
                    visits = env['liwan.support.visit']._liwan_operator_visits()
                    visit = visits.search([('entry_id', '=', entry_id)], limit=1)
                    if not visit:
                        return False
                    allowed = visit._liwan_check_request(worker_user_id, deadline=admission_deadline)
                    if allowed and bind_audit:
                        env['liwan.support.visit.audit']._liwan_bind_request(visit)
                    if allowed:
                        _remaining(admission_deadline)
                    cursor.commit()
                    return allowed
            except (SerializationFailure, DeadlockDetected):
                if attempt < 2:
                    continue
            except (AccessError, LockNotAvailable, LockError):
                pass  # Terminal cleanup below never attempts another authorization.
            break
        return self._liwan_terminal_session(entry_id, 'authority_lost', deadline)

    @api.model
    def _liwan_terminal_session(self, entry_id, reason, deadline):
        """End only this exact server-bound entry; no RPC or unrelated policy lock.

        The caller already selected terminal refusal. Row conflicts may refresh
        the snapshot, but can never resume authorization or change the deadline.
        """
        while True:
            _remaining(deadline)
            try:
                with self.env.registry.cursor() as cursor:
                    env = api.Environment(cursor, self.env.uid, {})
                    visits = env['liwan.support.visit']._liwan_operator_visits()
                    visits._liwan_require_operator()
                    visit = visits.search([('entry_id', '=', entry_id)], limit=1)
                    if visit:
                        with _lock_budget(cursor, deadline):
                            visit.lock_for_update()
                            visit.invalidate_recordset()
                            visit._liwan_end(reason)
                    cursor.commit()
                    return False
            except (SerializationFailure, DeadlockDetected, LockError):
                sleep(min(0.01, _remaining(deadline)))

    @api.model
    def _liwan_require_operator(self):
        if not self.env.user._is_superuser():
            _refuse()
        self.env['liwan.entitlement.service']._liwan_profile()._liwan_require_operator()

    @api.model
    def _liwan_locked_profile(self, *, shared=False, admission=False, deadline=None):
        self._liwan_require_operator()
        profile = self.env['liwan.entitlement.service']._liwan_profile()
        deadline = monotonic() + support_broker_client.TIMEOUT if deadline is None else deadline
        with _lock_budget(self.env.cr, deadline) as refresh:
            self.env['liwan.access.service']._liwan_lock_company(profile.root_company_id)
            # The company advisory lock serializes short visit checks as well as
            # policy changes. Stock visit.lock_for_update uses SKIP LOCKED, so two
            # checks must not compete for that row lock. No RPC runs in this scope.
            refresh()
            profile = profile._liwan_lock(shared=shared)
            if admission:
                # Only redemption needs the flushed dependency that serializes
                # duplicate INSERTs under REPEATABLE READ. Positive checks do not write.
                profile._liwan_serialize_support_visits()
        return profile

    @api.model
    def _liwan_authority(self, entry_id, deadline=None):
        try:
            proof = self._liwan_live_authority(entry_id, deadline)
        except Exception:  # noqa: BLE001 -- an unavailable authority must end access without revealing provider details.
            return None
        if not isinstance(proof, SupportVisitAuthority):
            return None
        if proof.platform_granted is not True or proof.workspace_granted is not True:
            return None
        if not all(isinstance(value, str) and value.strip() for value in (
            proof.issuer, proof.subject, proof.grant_id, proof.employee_name, proof.reason,
        )):
            return None
        return proof

    @api.model
    def _liwan_redeem(self, claims):
        """Consume authentic claims and create the visit atomically; caller commits.

        Only a trusted system operator can call this; token verification alone
        cannot provide the live authority or grant a support session.
        """
        self._liwan_require_operator()
        if type(claims) is not CheckedSupportEntry:
            _refuse()
        deadline = monotonic() + support_broker_client.TIMEOUT
        proof = self._liwan_authority(claims.entry_id, deadline)
        profile = self._liwan_locked_profile(admission=True, deadline=deadline)
        if monotonic() >= deadline:
            _refuse()
        now = _now()
        local_id = self._liwan_local_workspace_id()
        seconds = int(now.replace(tzinfo=timezone.utc).timestamp())
        if (not local_id or claims.workspace_id != local_id or not profile.support_access_enabled
                or profile.commercial_mode != 'saas' or self.env['liwan.entitlement.service']._liwan_effective_state(profile) != 'active'
                or not claims.iat - 30 <= seconds < claims.exp or not 0 < claims.exp - claims.iat <= 60):
            _refuse()
        worker = self.env.ref('liwan_platform.support_account', raise_if_not_found=False)
        if (not proof or proof.workspace_id != local_id or proof.entry_id != claims.entry_id
                or proof.employee_id != claims.employee.id or proof.employee_name != claims.employee.name
                or not worker or not worker.active or proof.worker_user_id != worker.id):
            _refuse()
        # The flushed profile revision above makes stale RR snapshots retry.
        # Refuse ordinary replay here instead of provoking a failed INSERT
        # that logs the employee name/reason. Keep the constraint as the final
        # race invariant, including callers with an unexpected isolation level.
        if self.search_count([('entry_id', '=', claims.entry_id)], limit=1):
            _refuse()
        try:
            with self.env.cr.savepoint():
                visit = super().create({
                    'entry_id': claims.entry_id, 'workspace_id': local_id,
                    'issuer': proof.issuer, 'subject': proof.subject, 'grant_id': proof.grant_id,
                    'employee_id': proof.employee_id, 'employee_name': proof.employee_name, 'reason': proof.reason,
                    'worker_user_id': worker.id, 'started_at': now, 'expires_at': now + timedelta(minutes=30),
                    'entry_expires_at': datetime.fromtimestamp(claims.exp, timezone.utc).replace(tzinfo=None),
                })
                visit.flush_recordset()
                return visit
        except UniqueViolation:
            _refuse()

    def _liwan_end(self, reason, now=None):
        for visit in self.filtered(lambda row: not row.ended_at):
            super(LiwanSupportVisit, visit).write({'ended_at': now or _now(), 'end_reason': reason})

    @api.model
    def _liwan_end_all(self, guard):
        """Called only inside the successful switch transaction, with its elevated profile env."""
        if guard is not _SWITCH_END or not self.env.su:
            _refuse()
        self.search([('ended_at', '=', False)])._liwan_end('support_disabled')

    def _liwan_check_request(self, worker_user_id, *, deadline=None):
        """True grants this request only; False persists a terminal end.

        Caller MUST commit the denial and must not raise an exception rolling it
        back. The HTTP adapter uses its own cursor for exactly this reason.
        """
        self.ensure_one()
        self._liwan_require_operator()
        deadline = monotonic() + support_broker_client.TIMEOUT if deadline is None else deadline
        proof = self._liwan_authority(self.entry_id, deadline)
        profile = self._liwan_locked_profile(shared=True, deadline=deadline)
        self.lock_for_update()
        self.invalidate_recordset()
        now = _now()
        if self.ended_at:
            return False
        reason = None
        if not profile.support_access_enabled:
            reason = 'support_disabled'
        elif now < self.started_at or monotonic() >= deadline:
            reason = 'authority_lost'
        elif now >= self.expires_at:
            reason = 'expired'
        else:
            worker = self.env.ref('liwan_platform.support_account', raise_if_not_found=False)
            if (not proof or not worker or not worker.active or worker.id != worker_user_id
                    or self.worker_user_id != worker or profile.commercial_mode != 'saas'
                    or self.env['liwan.entitlement.service']._liwan_effective_state(profile) != 'active'
                    or self.workspace_id != self._liwan_local_workspace_id()
                    or any(getattr(proof, key) != self[key] for key in (
                        'entry_id', 'workspace_id', 'issuer', 'subject', 'grant_id', 'employee_id', 'employee_name', 'reason',
                    )) or proof.worker_user_id != worker.id):
                reason = 'authority_lost'
        if reason:
            self._liwan_end(reason, now)
            return False
        _remaining(deadline)
        return True

    def _liwan_close(self, *, deadline=None):
        self._liwan_locked_profile(deadline=deadline)
        self.lock_for_update()
        self.invalidate_recordset()
        self._liwan_end('closed')


class LiwanSupportVisitTenantProfile(models.Model):
    _inherit = 'liwan.tenant.profile'

    support_visit_revision = BigInteger(default=0, required=True)

    def _liwan_serialize_support_visits(self):
        self.ensure_one()
        self._liwan_require_operator()
        super().write({'support_visit_revision': self.support_visit_revision + 1})
        self.flush_recordset(['support_visit_revision'])

    def write(self, vals):
        if 'support_visit_revision' in vals:
            _refuse()
        # Cover the customer switch AND trusted operator policy delivery. The
        # same transaction must end outstanding visits before support reopens.
        if vals.get('support_access_enabled') is False:
            for profile in self:
                self.env['liwan.access.service']._liwan_lock_company(profile.root_company_id)
            result = super().write(vals)
            self.env['liwan.support.visit']._liwan_end_all(_SWITCH_END)
            return result
        return super().write(vals)
