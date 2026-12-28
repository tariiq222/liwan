# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import LockError

from .access_service import TICKETS_CALL, TICKETS_ISSUE
from odoo.addons.liwan_api.controllers.common import ApiError

OPEN_STATES = ('waiting', 'called', 'serving')
# The step states each staff action starts from.
ACTION_STATES = {
    'recall': ('called',),
    'postpone': ('called',),
    'start': ('called',),
    'finish': ('serving',),
    'no_show': ('called',),
    'transfer': OPEN_STATES,
    'cancel': ('waiting', 'called'),
}
# Actions that time the service, so they belong to whoever owns the step.
SERVICE_ACTIONS = frozenset({'start', 'finish'})
CLOSE_OUTCOMES = ('served', 'cancelled')
BUS_CHANNEL = 'liwan/queue'


class LiwanQueueService(models.AbstractModel):
    """The ticket state machine: every move of a step after it was issued.

    Each move locks the step, checks its state and its owner, writes, and only then emits its events.
    """

    _inherit = 'liwan.queue.service'

    # Staff actions

    @api.model
    def _liwan_mark_called(self, step, *, point=None, destination_label=None):
        """Call the waiting STEP to POINT, or to the place a consumer names in DESTINATION_LABEL."""
        if bool(point) == bool(destination_label):
            message = 'a called step needs either a service point or a destination label'
            raise ValueError(message)
        step = self._liwan_locked_step(step, ('waiting',))
        with self._liwan_writing():
            step.write({
                'state': 'called',
                'called_at': fields.Datetime.now(),
                'call_count': 1,
                'called_by_id': self.env.uid,
                'point_id': point.id if point else False,
                'destination_label': destination_label,
            })
        self._liwan_emit(step, 'called')
        self._liwan_notify_operators(step.queue_id)
        return step

    @api.model
    def _liwan_recall(self, step):
        step = self._liwan_locked_step(step, ACTION_STATES['recall'])
        if self._liwan_recall_limit_reached(step):
            raise ApiError(409, 'conflict', self.env._('This ticket was already called the allowed number of times.'))
        with self._liwan_writing():
            step.write({'call_count': step.call_count + 1})
        self._liwan_notify_operators(step.queue_id)
        return step

    @api.model
    def _liwan_postpone(self, step):
        """Put the called STEP back at the end of its class and free its service point."""
        step = self._liwan_locked_step(step, ACTION_STATES['postpone'])
        with self._liwan_writing():
            step.write({
                'state': 'waiting',
                'queued_at': fields.Datetime.now(),
                'sent_back': True,
                'called_at': False,
                'call_count': 0,
                'called_by_id': False,
                'point_id': False,
                'destination_label': False,
            })
        self._liwan_notify_operators(step.queue_id)
        return step

    @api.model
    def _liwan_start(self, step):
        step = self._liwan_service_step(step, ACTION_STATES['start'])
        return self._liwan_serve(step, started_at=fields.Datetime.now())

    @api.model
    def _liwan_finish(self, step):
        step = self._liwan_service_step(step, ACTION_STATES['finish'])
        return self._liwan_leave(step, 'served')

    @api.model
    def _liwan_no_show(self, step):
        """Leave the called STEP; its service decides whether the ticket closes or waits again at the end."""
        step = self._liwan_locked_step(step, ACTION_STATES['no_show'])
        if step.queue_id.no_show_action == 'close':
            return self._liwan_leave(step, 'no_show')
        return self._liwan_leave(step, 'no_show', reopen={
            'queue_id': step.queue_id.id, 'queued_at': fields.Datetime.now(), 'sent_back': True,
        })

    @api.model
    def _liwan_transfer(self, step, queue):
        """Move the ticket of STEP to QUEUE under the same number."""
        step = self._liwan_locked_step(step, ACTION_STATES['transfer'])
        queue = self._liwan_active_record(queue)
        if not queue or queue == step.queue_id:
            raise ApiError(422, 'invalid', self.env._('Choose another active service of this branch.'), field='queue_id')
        Settings = self.env['liwan.queue.settings']
        # As an issuer does: QUEUE is not archived while this ticket moves into it.
        self.env['liwan.queue.counter']._liwan_hold(queue, Settings._liwan_today(queue.company_id))
        position = Settings._liwan_value(step.ticket_id.company_id, 'transfer_position')
        return self._liwan_leave(step, 'transferred', reopen={
            'queue_id': queue.id,
            'queued_at': step.queued_at if position == 'keep_time' else fields.Datetime.now(),
        })

    @api.model
    def _liwan_cancel(self, ticket):
        step = self._liwan_locked_step(ticket.step_ids[-1:], ACTION_STATES['cancel'])
        return self._liwan_leave(step, 'cancelled').ticket_id

    @api.model
    def _liwan_cancel_waiting(self, ticket):
        """Cancel TICKET for its holder, who may do it only while it waits: a called ticket is the staff's to cancel."""
        self._liwan_locked_step(ticket.step_ids[-1:], ('waiting',))
        return self._liwan_cancel(ticket)

    @api.model
    def _liwan_allowed_actions(self, step):
        """The staff actions STEP accepts now, whatever the caller's capabilities are."""
        actions = {action for action, states in ACTION_STATES.items() if step.state in states}
        if 'recall' in actions and self._liwan_recall_limit_reached(step):
            actions.remove('recall')
        if actions & SERVICE_ACTIONS and self.env['liwan.queue.links']._liwan_service_owner(step):
            actions -= SERVICE_ACTIONS
        return frozenset(actions)

    @api.model
    def _liwan_action_capabilities(self, step, action):
        """The capabilities, any one of which lets a user do ACTION on STEP."""
        if action == 'cancel':
            return frozenset({TICKETS_ISSUE})
        # A step that left is refused as 409, not for want of a capability.
        if action == 'transfer' and step.state in ('waiting', 'left'):
            return frozenset({TICKETS_ISSUE, TICKETS_CALL})
        return frozenset({TICKETS_CALL})

    # Consumer moves, through a ``(kind, ref)`` link

    @api.model
    def _liwan_answer(self, link):
        """The consumer that owns the step of LINK began its service. The queue did not time it: no ``started_at``."""
        step = self._liwan_service_step(self._liwan_linked_step(link), ('waiting', 'called'), link[0])
        return self._liwan_serve(step)

    @api.model
    def _liwan_close(self, link, outcome):
        """Leave the step of LINK as OUTCOME, ``served`` or ``cancelled``, and close its ticket.

        The owner of the step may cancel it at any time; another consumer may only cancel a step the queue owns, and
        only before its service begins.
        """
        if outcome not in CLOSE_OUTCOMES:
            message = f'a consumer closes a ticket as one of {CLOSE_OUTCOMES}, not {outcome!r}'
            raise ValueError(message)
        step = self._liwan_linked_step(link)
        if outcome == 'served':
            step = self._liwan_service_step(step, ('serving',), link[0])
        else:
            step = self._liwan_locked_step(step, OPEN_STATES)
            owner = self.env['liwan.queue.links']._liwan_service_owner(step)
            if owner or step.state == 'serving':
                self._liwan_check_service_owner(step, link[0])
        return self._liwan_leave(step, outcome).ticket_id

    @api.model
    def _liwan_linked_step(self, link):
        """The current step of the open ticket of LINK, or an empty recordset."""
        return self._liwan_ticket_for(link).step_ids[-1:]

    # Shared parts of the moves

    @api.model
    def _liwan_locked_step(self, step, states):
        """STEP locked for the rest of the transaction and read again, when its state is one of STATES.

        A step another transaction is moving, a step in another state and an empty STEP are the same 409 ``conflict``.
        """
        try:
            step.lock_for_update()
        except LockError as error:
            raise self._liwan_moved_on_error() from error
        step.invalidate_recordset()
        self._liwan_check_state(step, states)
        return step

    @api.model
    def _liwan_service_step(self, step, states, kind=None):
        """STEP locked and in one of STATES, when KIND owns its service (None: the queue does)."""
        step = self._liwan_locked_step(step, OPEN_STATES)
        self._liwan_check_service_owner(step, kind)
        self._liwan_check_state(step, states)
        return step

    @api.model
    def _liwan_check_state(self, step, states):
        if step.state not in states:
            raise self._liwan_moved_on_error()

    @api.model
    def _liwan_moved_on_error(self):
        return ApiError(409, 'conflict', self.env._('This ticket has changed. Refresh the page and try again.'))

    @api.model
    def _liwan_check_service_owner(self, step, kind):
        if self.env['liwan.queue.links']._liwan_service_owner(step) != kind:
            raise ApiError(
                409, 'service_owner_mismatch', self.env._('The service of this ticket is run from another application.'),
            )

    @api.model
    def _liwan_recall_limit_reached(self, step):
        limit = self.env['liwan.queue.settings']._liwan_value(step.ticket_id.company_id, 'recall_limit')
        return step.call_count >= limit

    @api.model
    def _liwan_serve(self, step, started_at=False):
        """The one way into ``serving``. STARTED_AT is the queue's own measurement and stays empty for a consumer."""
        with self._liwan_writing():
            step.write({'state': 'serving', 'started_at': started_at})
        self._liwan_emit(step, 'service_started')
        self._liwan_notify_operators(step.queue_id)
        return step

    @api.model
    def _liwan_leave(self, step, outcome, reopen=None):
        """Leave STEP with OUTCOME and answer the ticket's current step.

        REOPEN holds the values of the next waiting step; without it the ticket closes and its label is erased.
        """
        now = fields.Datetime.now()
        ticket, current = step.ticket_id, step
        with self._liwan_writing():
            step.write({'state': 'left', 'outcome': outcome, 'left_at': now})
            if reopen:
                current = self.env['liwan.queue.ticket.step'].create({'ticket_id': ticket.id, 'entered_at': now, **reopen})
            else:
                ticket.write({'state': 'closed', 'display_label': False})
        self._liwan_emit(step, 'step_left')
        if not reopen:
            self._liwan_emit(step, 'ticket_closed')
        self._liwan_notify_operators(step.queue_id | current.queue_id)
        return current

    @api.model
    def _liwan_notify_operators(self, queues):
        """Tell the operators of the open service points of QUEUES that their tickets changed."""
        points = self.env['liwan.queue.point'].search([('queue_ids', 'in', queues.ids), ('operator_id', '!=', False)])
        payload = {'company_id': queues.company_id.id, 'queue_ids': queues.ids}
        bus = self.env['bus.bus']
        for partner in points.operator_partner_id:
            bus._sendone(partner, BUS_CHANNEL, payload)
