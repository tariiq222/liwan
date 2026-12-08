# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError
from odoo.tools import SQL


class LiwanMeetingOrganizerGuard(models.Model):
    """One row per organizer, written by every overlap check so that concurrent schedules of them serialize.

    The overlap rule counts the organizer's other meetings in a Python constraint. Under REPEATABLE READ two
    transactions that both started before either committed count nothing; the write on this row makes the later one
    fail serialization, and Odoo runs it again on what the first one committed.
    """
    _name = 'liwan.meeting.organizer.guard'
    _description = 'Meeting organizer guard'
    # A lock row per user, not company data: an organizer is checked in every company they hold meetings in.
    _liwan_scope = 'global'

    organizer_id = fields.Many2one('res.users', required=True, index=True, ondelete='cascade')

    _organizer_unique = models.Constraint('UNIQUE(organizer_id)', 'an organizer has one schedule guard')

    @api.model
    def _liwan_touch(self, organizers):
        """Write the guard row of each of ``organizers`` (created when missing), in organizer order so writes never
        deadlock. A transaction whose snapshot is older than another's committed write fails serialization here."""
        guards = self.search([('organizer_id', 'in', organizers.ids)])
        for organizer in organizers - guards.organizer_id:
            try:
                with self.env.cr.savepoint():
                    guards |= self.create({'organizer_id': organizer.id})
            except UniqueViolation as error:
                # Committed by a concurrent transaction after this snapshot: only a retry can see it.
                message = 'concurrent meeting organizer guard creation; retry transaction'
                raise ConcurrencyError(message) from error
        for guard in guards.sorted(lambda guard: guard.organizer_id.id):
            self.env.cr.execute(SQL(
                "UPDATE %s SET write_date = CURRENT_TIMESTAMP AT TIME ZONE 'UTC' WHERE id = %s",
                SQL.identifier(self._table), guard.id,
            ))
        guards.invalidate_recordset(['write_date'])
