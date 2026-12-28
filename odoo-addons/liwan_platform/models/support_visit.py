# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Private, durable support visits. No configured authority adapter means no access."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .bigint import BigInteger
from odoo.addons.liwan_platform.support_entry import CheckedSupportEntry

_SWITCH_END = object()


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
        """A real adapter must read the immutable local audience; never the request."""
        return

    @api.model
    def _liwan_live_authority(self, entry_id):
        """A real adapter must fetch fresh proof of both original grants, or return None.

        The entry lookup must resolve its issuance-time issuer, subject and original
        immutable grant, never a replacement grant of the same employee.
        Adapter exceptions also fail closed. No cached success or browser/context
        authority is supported. This intentionally unconfigured default denies.
        """
        return

    @api.model
    def _liwan_require_operator(self):
        if not self.env.user._is_superuser():
            _refuse()
        self.env['liwan.entitlement.service']._liwan_profile()._liwan_require_operator()

    @api.model
    def _liwan_locked_profile(self):
        self._liwan_require_operator()
        profile = self.env['liwan.entitlement.service']._liwan_profile()
        self.env['liwan.access.service']._liwan_lock_company(profile.root_company_id)
        profile = profile._liwan_lock()
        # Flush a shared write dependency: unchanged row locks do not refresh an
        # Odoo REPEATABLE READ snapshot. Concurrent policy writes must serialize.
        profile._liwan_serialize_support_visits()
        return profile

    @api.model
    def _liwan_authority(self, entry_id):
        try:
            proof = self._liwan_live_authority(entry_id)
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
        proof = self._liwan_authority(claims.entry_id)
        profile = self._liwan_locked_profile()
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

    def _liwan_check_request(self, worker_user_id):
        """True grants this request only; False persists a terminal end.

        Caller MUST commit the denial and must not raise an exception rolling it
        back. No session adapter is installed by this module.
        """
        self.ensure_one()
        self._liwan_require_operator()
        proof = self._liwan_authority(self.entry_id)
        profile = self._liwan_locked_profile()
        self.lock_for_update()
        self.invalidate_recordset()
        now = _now()
        if self.ended_at:
            return False
        reason = None
        if not profile.support_access_enabled:
            reason = 'support_disabled'
        elif now < self.started_at:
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
        return True

    def _liwan_close(self):
        self._liwan_locked_profile()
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
