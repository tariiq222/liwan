# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Source-owned durable authority. No expiry ever proves an escaped writer has stopped."""
from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError

from . import gate
from .errors import conflict, forbidden
from .founding_execution_wire import BINDING_FIELDS, STATES, parse_request, transition
from .subscription import MACHINE_GROUP
from .subscription_integration import DELIVERY_REFUND_HOURS
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    OK,
    IntegrationAuth,
)
from odoo.addons.liwan_platform.models.bigint import BigInteger

SCOPE = 'subscriptions.founding.execute'
MODEL = 'liwan.subscription.founding.execution'
IMMUTABLE = frozenset(BINDING_FIELDS) | {'execution_id', 'generation', 'deadline_at', 'failure_started_at', 'company_id'}


def _iso(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ') if moment else None


class LiwanSubscriptionFoundingExecution(models.Model):
    _name = MODEL
    _description = 'LiwanOS subscription founding execution'
    _liwan_scope = 'company'
    _rec_name = 'execution_id'
    _check_company_auto = True

    subscription_id = fields.Many2one('liwan.subscription', required=True, ondelete='restrict', check_company=True, index=True)
    company_id = fields.Many2one(related='subscription_id.company_id', store=True, index=True)
    execution_id = fields.Char(required=True, readonly=True, copy=False)
    generation = fields.Integer(required=True, default=1, readonly=True, copy=False)
    source_revision = BigInteger(required=True, readonly=True, copy=False)
    job_id = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    request_id = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    control_tenant_id = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    attempt_id = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    fence = BigInteger(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    payload_digest = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    founding_digest = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    database = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    filestore = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    host = fields.Char(required=True, readonly=True, copy=False, groups=MACHINE_GROUP)
    # Kept even when an accepted early delivery stops the subscription's failure clock.
    failure_started_at = fields.Datetime(readonly=True, copy=False)
    deadline_at = fields.Datetime(readonly=True, copy=False)
    state = fields.Selection([(state, state) for state in STATES], required=True, default='issued', readonly=True, copy=False)
    closed_receipt_id = fields.Char(readonly=True, copy=False, groups=MACHINE_GROUP)

    _subscription_once = models.Constraint('UNIQUE(subscription_id)', 'a subscription has one founding execution')
    _execution_once = models.Constraint('UNIQUE(execution_id)', 'an execution identity is unique')
    _safe_integers = models.Constraint(
        'CHECK(generation = 1 AND source_revision BETWEEN 1 AND 9007199254740991 AND fence BETWEEN 1 AND 9007199254740991)',
        'execution numbers are positive safe integers',
    )
    _closed_has_receipt = models.Constraint("CHECK((state = 'closed') = (closed_receipt_id IS NOT NULL))", 'closed execution has its receipt')
    _deadline_matches_failure = models.Constraint(
        "CHECK((failure_started_at IS NULL AND deadline_at IS NULL) OR (failure_started_at IS NOT NULL AND deadline_at IS NOT NULL AND deadline_at = failure_started_at + interval '72 hours'))",
        'execution deadline is the original failure plus 72 hours',
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not gate.is_open_for_create(MODEL):
            forbidden('founding execution is issued by the machine operation only')
        return super().create(vals_list)

    def write(self, vals):
        if not gate.is_open(self) or set(vals) & IMMUTABLE or set(vals) - {'state', 'closed_receipt_id'}:
            forbidden('founding execution binding is immutable and transitions use the machine operation only')
        allowed = {
            'issued': {'issued', 'consumed', 'closing'}, 'consumed': {'consumed', 'publishing', 'closing'},
            'publishing': {'publishing', 'delivered', 'closing'}, 'delivered': {'delivered', 'confirmed', 'closing'}, 'confirmed': {'confirmed'},
            'closing': {'closing', 'closed'}, 'closed': {'closed'},
        }
        for execution in self:
            if vals.get('state', execution.state) not in allowed[execution.state]:
                forbidden('founding execution transitions are monotonic')
            if 'closed_receipt_id' in vals and execution.closed_receipt_id and vals['closed_receipt_id'] != execution.closed_receipt_id:
                forbidden('founding execution closure receipt is immutable')
        return super().write(vals)

    def unlink(self):
        forbidden('founding execution is never deleted')

    def copy_data(self, default=None):
        forbidden('founding execution is never copied')

    def _liwan_binding(self):
        self.ensure_one()
        return {key: self.subscription_id.id if key == 'subscription_id' else self[key] for key in BINDING_FIELDS}

    def _liwan_grant(self):
        self.ensure_one()
        return {'execution_id': self.execution_id, 'generation': self.generation, 'deadline_at': _iso(self.deadline_at)}

    def _liwan_answer(self):
        return {'ok': True, 'binding': self._liwan_binding(), 'grant': self._liwan_grant(), 'state': self.state}

    def _liwan_move(self, state, receipt_id=None):
        values = {'state': state}
        if receipt_id:
            values['closed_receipt_id'] = receipt_id
        with gate.opened(MODEL, self.ids):
            self.write(values)


class LiwanSubscriptionFoundingAuthority(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_founding_execution_record(self):
        self.ensure_one()
        return self.env[MODEL].search([('subscription_id', '=', self.id)], limit=1)

    def _liwan_founding_financial_permission(self):
        """Bridge hook for actual refund/end permission, independent of whether money is due.

        Caller must take the subscription lock before acting on this decision. An issued grant remains held after its
        deadline or a lost response. A successful early confirmation is ordinary service; a stopped receipt releases a hold.
        """
        self.ensure_one()
        self.check_access('read')
        execution = self._liwan_founding_execution_record()
        held = execution and execution.state not in ('confirmed', 'closed')
        return {'allowed': not held, 'reason': 'founding_execution_held' if held else None}

    def _liwan_require_founding_financial_permission(self):
        self._liwan_lock()
        if not self._liwan_founding_financial_permission()['allowed']:
            conflict('founding_execution_held', 'founding execution must be proved stopped before refund or termination')

    def _liwan_founding_financial_fact(self):
        """A refund already happened outside this permission gate: keep the fact, require stopped evidence before end.

        Called only by the trusted billing report, under the subscription lock; no employee/browser may fabricate it.
        """
        execution = self._liwan_founding_execution_record()
        if execution and execution.state not in ('confirmed', 'closed'):
            self._liwan_abort_founding_delivery()
            execution._liwan_move('closing')
            return False
        return True

    def _liwan_founding_service_held(self):
        """Financial settlement is recorded while terminal founding intent/cutoff prevents service activation."""
        execution = self._liwan_founding_execution_record()
        return bool(execution and execution.state != 'confirmed' and (
            execution.state in ('delivered', 'closing', 'closed') or self.refund_due_at or self._liwan_founding_expired(execution)
        ))

    def _liwan_founding_clock_invalid(self, execution=None):
        started = self.delivery_failed_at
        original = execution.failure_started_at if execution else None
        now = self._liwan_now()
        return bool((started and started > now) or (original and original > now) or (self.delivery_state == 'failed' and not started))

    def _liwan_founding_expired(self, execution=None):
        now = self._liwan_now()
        deadline = self.delivery_failed_at + timedelta(hours=DELIVERY_REFUND_HOURS) if self.delivery_failed_at else None
        original = execution.deadline_at if execution else None
        return bool((deadline and now >= deadline) or (original and now >= original))

    def _liwan_delivery_refusal(self, state):
        """One guard shared by machine reports and direct ORM writes, including the private action gate."""
        execution = self._liwan_founding_execution_record()
        if execution and (execution.state in ('closing', 'closed') or (state == 'delivered' and execution.state != 'confirmed')):
            return 'founding_execution_required'
        if state == 'delivered' and (self.refund_due_at or self._liwan_founding_clock_invalid() or self._liwan_founding_expired(execution if execution and execution.state != 'confirmed' else None)):
            return 'delivery_deadline_reached'
        return None

    def _liwan_founding_execution(self, payload):
        """The scoped machine RPC, under the same row lock as billing/termination; never a caller timestamp."""
        self.ensure_one()
        auth = self.env.context.get(AUTH_CONTEXT)
        if not (
            self.env.user.has_group(MACHINE_GROUP) and isinstance(auth, IntegrationAuth) and auth.outcome == OK
            and auth.scope == SCOPE and auth.company_id == self.company_id.id
        ):
            message = 'founding execution requires its authenticated machine scope'
            raise AccessError(message)
        self.check_access('write')
        parse_request(payload, self.id)
        self._liwan_lock()
        action, binding = payload['action'], payload['binding']
        execution = self._liwan_founding_execution_record()
        if execution:
            if binding != execution._liwan_binding() or (action != 'issue' and payload['grant'] != execution._liwan_grant()):
                return {'ok': False, 'reason': 'conflict'}
        elif action != 'issue':
            return {'ok': False, 'reason': 'refused'}
        else:
            if self.status not in ('founding', 'active') or self.refund_due_at or self.delivery_state == 'delivered':
                return {'ok': False, 'reason': 'terminal'}
            if self._liwan_founding_expired():
                return {'ok': False, 'reason': 'expired'}
            if self.delivery_failed_at and self.delivery_failed_at > self._liwan_now():
                return {'ok': False, 'reason': 'refused'}
            if self.delivery_state == 'failed' and not self.delivery_failed_at:
                return {'ok': False, 'reason': 'refused'}
            if binding['source_revision'] != self.revision:
                return {'ok': False, 'reason': 'conflict'}
            started = self.delivery_failed_at
            with gate.opened(MODEL):
                execution = self.env[MODEL].create({
                    **binding, 'execution_id': str(uuid4()), 'generation': 1, 'state': 'issued', 'closed_receipt_id': False,
                    'failure_started_at': started, 'deadline_at': started + timedelta(hours=DELIVERY_REFUND_HOURS) if started else False,
                })
        terminal = bool(self.status not in ('founding', 'active') or self.refund_due_at)
        if action in ('consume', 'publish', 'deliver', 'confirm', 'status') and execution.state not in ('confirmed', 'closing', 'closed') and self._liwan_founding_clock_invalid(execution):
            return {'ok': False, 'reason': 'refused'}
        state, reason = transition(execution.state, action, expired=self._liwan_founding_expired(execution), terminal=terminal)
        if reason:
            return {'ok': False, 'reason': reason}
        receipt_id = payload.get('closure', {}).get('receipt_id')
        if action == 'close' and execution.closed_receipt_id and execution.closed_receipt_id != receipt_id:
            return {'ok': False, 'reason': 'conflict'}
        if state != execution.state:
            # Keep completion atomic even for a trusted internal caller that catches a cutoff/access exception.
            with self.env.cr.savepoint():
                if action == 'abort':
                    self._liwan_abort_founding_delivery()
                execution._liwan_move(state, receipt_id)
                if action == 'confirm':
                    self._liwan_accept_founding_delivery(f'https://{execution.host}')
        return execution._liwan_answer()
