# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import LockError

# This import also defines the model extended below, which must exist first: this file sorts before that one.
from .queue_service import INVALID, NOT_FOUND
from odoo.addons.liwan_api.controllers.common import ApiError

# The step states that occupy a service point, as in the unique index of the step.
OCCUPYING_STATES = ('called', 'serving')


class LiwanQueueService(models.AbstractModel):
    """Calling the next ticket, and opening and closing the service points it is called to."""

    _inherit = 'liwan.queue.service'

    @api.model
    def _liwan_call_next(self, queues, point=None, destination_label=None, pick=None):
        """Call the next ticket waiting for QUEUES, and answer its step: empty when nobody waits.

        It is called to POINT, by its operator, or to the place a consumer names in DESTINATION_LABEL. PICK is the
        class to take from the services called in separate lists.
        """
        if queues.company_id - self.env.company:
            raise ApiError(404, NOT_FOUND, self.env._('This service does not exist.'), field='queue_id')
        if point:
            point = self._liwan_ready_point(point, queues)
        ordered = self.env['liwan.queue.ordering']._liwan_ordered_waiting(queues, fields.Datetime.now(), pick)
        # Another agent may be calling the first ones: the lock keeps the order and skips the rows it cannot have.
        step = self.env['liwan.queue.ticket.step'].browse(ordered).try_lock_for_update(limit=1)
        if not step:
            return step
        if point:
            # A call changes nothing on the point, and a lock alone leaves no trace once it is released. Updating the
            # row makes a concurrent call or close that started before this one fail serialization and be replayed.
            point.write({'operator_id': self.env.uid})
        return self._liwan_mark_called(step, point=point, destination_label=destination_label)

    @api.model
    def _liwan_open_point(self, point):
        """Make the current user the operator of POINT. A user operates one point, and a point has one operator."""
        point = self._liwan_locked_point(self._liwan_existing_point(point))
        if point.operator_id == self.env.user:
            return point
        if point.operator_id:
            raise ApiError(409, 'conflict', self.env._('Another user is working at this service point.'))
        # Built before the write: after a refusal by the database, no query runs until the rollback.
        holds_another = ApiError(409, 'conflict', self.env._('Close your other service point first.'))
        Point = self.env['liwan.queue.point'].with_context(active_test=False)
        if Point.search_count([('operator_id', '=', self.env.uid)], limit=1):
            raise holds_another
        point.write({'operator_id': self.env.uid, 'opened_at': fields.Datetime.now()})
        try:
            # The search misses a point in a branch the user cannot read now, or opened by a concurrent transaction.
            point.flush_recordset()
        except UniqueViolation as error:
            if error.diag.constraint_name != Point._operator_unique.full_name(Point):
                raise
            raise holds_another from error
        return point

    @api.model
    def _liwan_close_point(self, point):
        """Release POINT, whoever operates it, once its ticket has left."""
        point = self._liwan_locked_point(point)
        self._liwan_check_point_free(point)
        point.write({'operator_id': False, 'opened_at': False})
        return point

    @api.model
    def _liwan_ready_point(self, point, queues):
        """POINT locked, when the current user operates it, it serves QUEUES and no ticket occupies it."""
        point = self._liwan_locked_point(self._liwan_existing_point(point))
        if point.operator_id != self.env.user:
            raise ApiError(403, 'forbidden', self.env._('Open this service point before you call a ticket to it.'))
        if queues - point.queue_ids:
            raise ApiError(
                422, INVALID, self.env._('This service point does not serve this service.'), field='queue_id',
            )
        self._liwan_check_point_free(point)
        return point

    @api.model
    def _liwan_existing_point(self, point):
        point = self._liwan_active_record(point)
        if not point:
            raise ApiError(404, NOT_FOUND, self.env._('This service point does not exist.'))
        return point

    @api.model
    def _liwan_locked_point(self, point):
        """POINT locked for the rest of the transaction and read again; 409 while another transaction holds it."""
        try:
            point.lock_for_update()
        except LockError as error:
            raise ApiError(
                409, 'conflict', self.env._('This service point is busy with another request. Try again.'),
            ) from error
        point.invalidate_recordset()
        return point

    @api.model
    def _liwan_check_point_free(self, point):
        """Refuse a POINT with a called or serving ticket.

        The search also stores the moves of this transaction, so a point they freed is free for the unique index too.
        """
        occupied = [('point_id', '=', point.id), ('state', 'in', OCCUPYING_STATES)]
        if self.env['liwan.queue.ticket.step'].search_count(occupied, limit=1):
            raise ApiError(409, 'conflict', self.env._('Finish the ticket at this service point first.'))
