# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import api, fields, models

# The one day key of a service whose numbers never reset.
NEVER_DAY = date(1970, 1, 1)


class LiwanQueueCounter(models.Model):
    """The last number a service issued on one branch day, or ever (``NEVER_DAY``)."""

    _name = 'liwan.queue.counter'
    _description = 'LiwanOS queue number counter'
    _liwan_scope = 'company'

    queue_id = fields.Many2one('liwan.queue.queue', required=True, ondelete='cascade')
    # Not stored: the row is inserted by SQL, which would leave a stored value empty.
    company_id = fields.Many2one(related='queue_id.company_id')
    day = fields.Date(required=True)
    last = fields.Integer(required=True)

    _queue_day_unique = models.Constraint('UNIQUE(queue_id, day)', 'a service has one counter per day')

    @api.model
    def _liwan_next(self, queue, day, count=1):
        """The next number of QUEUE for a ticket of branch day DAY; the counter advances by COUNT.

        One statement in the caller's transaction, because the ORM has no insert-or-increment: concurrent issuers wait
        on the row, and one whose snapshot is older than the other's commit fails serialization, which Odoo replays.
        The table is our own, so the caller needs no access to it.
        """
        mode = self.env['liwan.queue.settings']._liwan_numbering_mode(queue.company_id, day)
        self.env.cr.execute(
            """
            INSERT INTO liwan_queue_counter (queue_id, day, last) VALUES (%s, %s, %s)
            ON CONFLICT (queue_id, day) DO UPDATE SET last = liwan_queue_counter.last + EXCLUDED.last
            RETURNING last
            """,
            [queue.id, NEVER_DAY if mode == 'never' else day, count],
        )
        return self.env.cr.fetchone()[0]

    @api.model
    def _liwan_hold(self, queue, day):
        """Take the row an issuer of QUEUE takes, and no number.

        A change that must not miss a ticket on its way into QUEUE then takes turns with it: the later of the two fails
        serialization, and its replay sees what the first one did.
        """
        self._liwan_next(queue, day, count=0)
