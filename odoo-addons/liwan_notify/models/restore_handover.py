# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Private local mail quarantine; local equality never proves a complete handover."""
import hashlib
import json
from dataclasses import dataclass

from odoo import models
from odoo.exceptions import ValidationError

from .mail_mail import (
    BLOCKED_REASON,
    DAILY_CEILING,
    DAILY_CEILING_PARAM,
    MINUTE_CEILING,
    MINUTE_CEILING_PARAM,
    RESTORE_QUARANTINE,
    LiwanMailMail,
)
from odoo.addons.liwan_platform.models.restore_handover import RestoreBinding

# No bodies, recipients, subjects, attachments, credentials or business records
# enter these private comparison facts. Numeric ids detect local changes only.
MAIL_METADATA = (
    'id', 'state', 'failure_type', 'failure_reason', 'liwan_attempts',
    'liwan_kind', 'liwan_weight', 'scheduled_date', 'liwan_sensitive',
)


@dataclass(frozen=True)
class NotifyMailRestoreFacts:
    binding: RestoreBinding
    version: int
    ceilings: tuple
    timezone: str
    row_count: int
    pending_count: int
    digest: str


class LiwanNotifyRestoreProfile(models.Model):
    _inherit = 'liwan.tenant.profile'

    def _liwan_notify_restore_facts(self, binding):
        self._liwan_restore_validate_binding(binding)
        send = self.env['liwan.mail.send']
        rows = self.env['mail.mail'].search([], order='id')
        digest = hashlib.sha256()
        for row in rows:
            # failure_reason participates only as a change fingerprint. It may
            # contain provider error text and is never exposed or authoritative.
            digest.update(json.dumps([row[name] for name in MAIL_METADATA], default=str, separators=(',', ':')).encode())
            digest.update(b'\n')
        return NotifyMailRestoreFacts(
            binding=binding, version=1,
            ceilings=(send._liwan_ceiling(DAILY_CEILING_PARAM, DAILY_CEILING),
                      send._liwan_ceiling(MINUTE_CEILING_PARAM, MINUTE_CEILING)),
            timezone=str(send._liwan_zone()), row_count=len(rows),
            pending_count=len(rows.filtered_domain(send._liwan_may_leave_domain())), digest=digest.hexdigest(),
        )

    def _liwan_notify_restore_validate_local(self, binding, facts):
        self._liwan_restore_validate_binding(binding)
        if (not self.restore_hold or type(facts) is not NotifyMailRestoreFacts
                or facts.binding != binding or facts.version != 1):
            raise ValidationError(self.env._('Held, bound and typed mail restore facts are required.'))
        if facts != self._liwan_notify_restore_facts(binding):
            raise ValidationError(self.env._('Mail queue or ceiling policy changed since the restore inspection.'))

    def _liwan_notify_restore_quarantine(self, binding, facts):
        """Quarantine only existing local work, retaining every billed weight.

        This is not provider drain or authoritative current-copy consumption
        proof. No release follows from this method. All queues/cron workers must
        already be stopped by the operator's outer exclusive restore protocol.
        """
        self._liwan_restore_require_operator()
        with self.env.cr.savepoint():
            locked = self._liwan_lock()
            locked._liwan_notify_restore_validate_local(binding, facts)
            send = self.env['liwan.mail.send']
            send._liwan_lock_slots()
            pending = self.env['mail.mail'].search(send._liwan_may_leave_domain(), order='id')
            if pending and len(pending.try_lock_for_update()) != len(pending):
                raise ValidationError(self.env._('Mail work changed concurrently; restore quarantine was refused.'))
            pending.invalidate_recordset()
            locked._liwan_notify_restore_validate_local(binding, facts)
            contract = pending.filtered('liwan_kind')
            if any(not row.scheduled_date or row.liwan_weight <= 0 for row in contract):
                raise ValidationError(self.env._('Pending mail lacks a valid accounting weight or ceiling window.'))
            if pending:
                self.env['mail.notification'].search([
                    ('notification_type', '=', 'email'), ('mail_mail_id', 'in', pending.ids),
                ]).write({'notification_status': 'canceled'})
            if contract:
                # The only writer of the typed quarantine marker. Retaining
                # state=exception keeps the real row in the existing load sum.
                super(LiwanMailMail, contract).write({
                    'state': 'exception', 'failure_type': RESTORE_QUARANTINE,
                    'failure_reason': False,
                })
                contract._liwan_wipe_unsendable()
            stock = pending - contract
            if stock:
                stock.write({'state': 'cancel', 'failure_reason': BLOCKED_REASON})
        return True

    def _liwan_restore_owner_facts(self, binding):
        self._liwan_restore_validate_binding(binding)
        owners = super()._liwan_restore_owner_facts(binding)
        if 'notify_mail' in owners:
            raise ValidationError(self.env._('Mail restore facts have more than one owner.'))
        return {**owners, 'notify_mail': self._liwan_notify_restore_facts(binding)}

    def _liwan_restore_validate_owner_facts(self, binding, facts):
        self._liwan_restore_validate_binding(binding)
        if (type(facts) is not tuple
                or any(type(row) is not tuple or len(row) != 2 or type(row[0]) is not str for row in facts)
                or len({row[0] for row in facts}) != len(facts)):
            raise ValidationError(self.env._('Unambiguous mail restore facts are required.'))
        self._liwan_notify_restore_validate_local(binding, dict(facts).get('notify_mail'))
        # A restored ledger omits later accepted provider submissions and mail
        # consumed on the current copy. Neither equal snapshots nor an empty
        # local queue prove those facts, and no caller assertion can replace it.
        raise ValidationError(self.env._(
            'Mail restore requires authoritative current-copy consumption and pending provider outcome reconciliation.',
        ))
