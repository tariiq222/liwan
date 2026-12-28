# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import SerializationFailure

from odoo.exceptions import MissingError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .race_case import LiwanQueueRaceCase
from odoo.addons.liwan_queue.controllers.public_pairing import PAIRING_COUNTER
from odoo.addons.liwan_queue.models.queue_device import MAX_PENDING


@tagged('post_install', '-at_install', 'liwan')
class TestQueuePairingRace(LiwanQueueRaceCase):
    """Real overlapping transactions pair devices. The later one fails, and Odoo's request retry runs it again."""

    def _create_fixtures(self, env):
        """A bound device that has not claimed its token, and one pending device less than there may be."""
        queue = self._create_queues(env, 'A')
        guest = env['liwan.queue.guest']
        _device, code, self.secret = guest._liwan_new_pairing()
        self.bound_id = env['liwan.queue.device']._liwan_bind(code, 'kiosk', 'Entrance', queue).id
        self.pending = [
            (device.id, code) for device, code, _secret in (guest._liwan_new_pairing() for _ in range(MAX_PENDING - 1))
        ]
        return queue, env['liwan.queue.point']

    def _remove_fixtures(self):
        with self.db.cursor() as cr:
            env = self._env(cr)
            env['liwan.queue.device'].search([]).unlink()
            env['liwan.api.public.limit'].search([('scope', '=', PAIRING_COUNTER)]).unlink()
        super()._remove_fixtures()

    def _claim(self, env):
        guest = env['liwan.queue.guest']
        return guest._liwan_claim_token(guest._liwan_pending(self.bound_id, self.secret))

    def _pair(self, env):
        """The id of a new pending device, charged first as the route does."""
        profile = env['liwan.entitlement.service']._liwan_profile()
        env['liwan.api.public.limit']._liwan_count_read(PAIRING_COUNTER, profile.id)
        return env['liwan.queue.guest']._liwan_new_pairing()[0].id

    def _bind_oldest(self, env):
        queue = env['liwan.queue.queue'].browse(self.queue_ids)
        return env['liwan.queue.device']._liwan_bind(self.pending[0][1], 'display', 'Hall', queue).id

    def _run(self, operation):
        """The answer of OPERATION in a transaction of its own."""
        with self.db.cursor() as cr:
            return operation(self._env(cr))

    def _pending_ids(self):
        return self._run(lambda env: env['liwan.queue.device'].search([('company_id', '=', False)], order='id').ids)

    @mute_logger('odoo.sql_db')
    def test_two_claims_on_one_bound_device_answer_one_token(self):
        token, _none, error = self._overlap(self._claim, self._claim)
        self.assertIsInstance(error, SerializationFailure)
        with self.assertRaises(MissingError):
            self._run(self._claim)
        opened = self._run(lambda env: env['liwan.queue.guest']._liwan_device(self.bound_id, token, 'kiosk').id)
        self.assertEqual(opened, self.bound_id)

    @mute_logger('odoo.sql_db')
    def test_two_pairings_at_the_last_place_keep_the_cap(self):
        first, _none, error = self._overlap(self._pair, self._pair)
        self.assertIsInstance(error, SerializationFailure)
        second = self._run(self._pair)
        self.assertEqual(self._pending_ids(), [*(device_id for device_id, _code in self.pending[1:]), first, second])

    @mute_logger('odoo.sql_db')
    def test_a_device_bound_meanwhile_is_not_pushed_out(self):
        self._run(self._pair)
        bound, _none, error = self._overlap(self._bind_oldest, self._pair)
        self.assertIsInstance(error, SerializationFailure)
        self._run(self._pair)
        self.assertEqual(bound, self.pending[0][0])
        kept = self._run(lambda env: env['liwan.queue.device'].search([('company_id', '!=', False)], order='id').ids)
        self.assertEqual(kept, [self.bound_id, bound])
        self.assertEqual(len(self._pending_ids()), MAX_PENDING)
