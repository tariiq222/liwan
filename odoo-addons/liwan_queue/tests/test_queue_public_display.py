# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .device_case import LiwanQueueDeviceCase
from odoo.addons.liwan_queue.controllers.public_common import (
    DEVICE_COUNTER,
    DEVICE_LIMIT,
)
from odoo.addons.liwan_queue.serializers.queue_public import dump_display_board

BOARD_KEYS = {'branch_name', 'announcement_language', 'calls'}
CALL_KEYS = {'step_id', 'call_count', 'number', 'label', 'queue_public_label', 'destination', 'called_at'}


@tagged('post_install', '-at_install', 'liwan')
class TestQueuePublicDisplay(LiwanQueueDeviceCase):

    def setUp(self):
        super().setUp()
        self.device, self.token = self.paired('display')
        self.path = f'displays/{self.device.id}/board'
        self.service = self.env['liwan.queue.service']

    def _poll(self, status=200, **body):
        return self.answer(self.path, {'token': self.token, **body}, status)

    def _announce(self, ticket):
        """Call TICKET to a named place, which any number of tickets may be called to."""
        return self.service._liwan_mark_called(ticket.step_ids[-1:], destination_label='Lab')

    def _board(self):
        return self.env['liwan.queue.board']._liwan_display_board(self.device)

    def test_display_answers_exactly_the_shape(self):
        ticket = self.issue()
        step = self.call(ticket)
        self.issue()
        answer = self._poll()
        self.assertEqual(set(answer), {'cursor', 'board'})
        board = answer['board']
        self.assertEqual(set(board), BOARD_KEYS)
        self.assertEqual((board['branch_name'], board['announcement_language']), (self.env.company.name, 'ar'))
        self.assertEqual([call['step_id'] for call in board['calls']], step.ids)
        call = board['calls'][0]
        self.assertEqual(set(call), CALL_KEYS)
        self.assertEqual((call['number'], call['call_count']), (ticket.number, 1))
        self.assertEqual(call['queue_public_label'], self.queue_a.public_label)
        self.assertEqual(call['destination'], self.point_1._liwan_destination(self.queue_a))
        self.assertRegex(call['called_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')

    def test_display_lists_todays_last_ten_calls_newest_first(self):
        with self.at('2026-01-04 07:00:00'):
            self._announce(self.issue())
        with self.at('2026-01-05 07:00:00'):
            tickets = [self.issue() for _ in range(12)]
            self._announce(self.issue(self.queue_b))
        # In the opposite order of their numbers.
        for minute, ticket in enumerate(reversed(tickets)):
            with self.at(f'2026-01-05 08:{minute:02}:00'):
                self._announce(ticket)
        with self.at('2026-01-05 09:00:00'):
            self.assertEqual([step.ticket_id for step in self._board()['calls']], tickets[:10])

    def test_the_first_calls_of_today_exclude_those_of_yesterday(self):
        with self.at('2026-01-04 07:00:00'):
            # Still open: the day end has not run.
            self._announce(self.issue())
            waiting = self.issue()
        with self.at('2026-01-05 07:00:00'):
            self.assertFalse(self._board()['calls'])
            self.assertEqual(self._announce(waiting), self._board()['calls'])

    def test_a_recalled_ticket_is_shown_behind_ten_newer_calls_that_were_served(self):
        with self.at('2026-01-05 07:00:00'):
            waiting = self._announce(self.issue())
        served = []
        for minute in range(10):
            with self.at(f'2026-01-05 07:{minute + 10}:00'):
                step = self._announce(self.issue())
                served.append(self.service._liwan_finish(self.service._liwan_start(step)))
        with self.at('2026-01-05 07:30:00'):
            self.service._liwan_recall(waiting)
            calls = dump_display_board(self._board())['calls']
        # Newest first, and the oldest served call gave its place.
        self.assertEqual([call['step_id'] for call in calls], [step.id for step in [*reversed(served[1:]), waiting]])
        self.assertEqual(calls[-1]['call_count'], 2)

    def test_a_served_call_stays_on_the_list(self):
        step = self.call(self.issue())
        self.service._liwan_finish(self.service._liwan_start(step))
        self.assertEqual([call['step_id'] for call in self._poll()['board']['calls']], step.ids)

    def test_no_label_leaves_when_identity_is_number(self):
        self._announce(self.issue(display_label='Falcon'))
        self._announce(self.issue())
        response = self.ask(self.path, {'token': self.token})
        self.assertEqual([call['label'] for call in response.json()['board']['calls']], [None, None])
        self.assertNotIn('Falcon', response.text)

    def test_label_shows_when_identity_is_label(self):
        self.env['liwan.queue.settings'].create({'display_identity': 'label'})
        named, unnamed = self.issue(display_label='Falcon'), self.issue()
        for ticket in (named, unnamed):
            self._announce(ticket)
        labels = {call['number']: call['label'] for call in self._poll()['board']['calls']}
        self.assertEqual(labels, {named.number: 'Falcon', unnamed.number: None})

    def test_a_current_cursor_answers_no_board(self):
        cursor = self._poll()['cursor']
        self.assertEqual(self._poll(cursor=cursor), {'cursor': cursor, 'board': None})
        for stale in ('stale', '', None, [cursor]):
            answer = self._poll(cursor=stale)
            self.assertEqual((answer['cursor'], set(answer['board'])), (cursor, BOARD_KEYS))

    def test_recall_changes_the_cursor_and_the_call_count(self):
        step = self.call(self.issue())
        before = self._poll()
        self.service._liwan_recall(step)
        after = self._poll(cursor=before['cursor'])
        self.assertNotEqual(after['cursor'], before['cursor'])
        self.assertEqual([call['call_count'] for call in after['board']['calls']], [2])
        self.assertEqual(after['board']['calls'][0]['called_at'], before['board']['calls'][0]['called_at'])

    def test_a_postponed_ticket_called_again_differs_by_its_time(self):
        with self.at('2026-01-05 07:00:00'):
            step = self._announce(self.issue())
            first = dump_display_board(self._board())['calls']
        with self.at('2026-01-05 07:01:00'):
            self.service._liwan_postpone(step)
            self.assertFalse(self._board()['calls'])
        with self.at('2026-01-05 07:02:00'):
            self._announce(step.ticket_id)
            second = dump_display_board(self._board())['calls']
        self.assertEqual([(call['step_id'], call['call_count']) for call in first + second], [(step.id, 1)] * 2)
        self.assertEqual(
            [call['called_at'] for call in first + second], ['2026-01-05T07:00:00Z', '2026-01-05T07:02:00Z'],
        )

    def test_a_ticket_of_a_service_outside_the_device_leaves_its_cursor_alone(self):
        cursor = self._poll()['cursor']
        self.issue(self.queue_b)
        self.assertEqual(self._poll()['cursor'], cursor)
        self.issue()
        self.assertNotEqual(self._poll()['cursor'], cursor)

    def test_changing_the_devices_services_or_a_display_setting_changes_its_cursor(self):
        seen = [self._poll()['cursor']]
        for path, values in (
            (f'devices/{self.device.id}', {'queue_ids': (self.queue_a | self.queue_b).ids}),
            ('settings', {'revision': 0, 'announcement_language': 'en'}),
            ('settings', {'revision': 1, 'display_identity': 'label'}),
        ):
            self.sign_in(self.manager)
            self.send('PATCH', path, values)
            cursor = self._poll()['cursor']
            self.assertNotIn(cursor, seen, values)
            seen.append(cursor)
        self.assertEqual(self._poll()['board']['announcement_language'], 'en')

    def test_a_display_with_no_active_service_shows_no_call(self):
        self.call(self.issue())
        self.queue_a.active = False
        self.assertEqual(self._poll()['board']['calls'], [])

    def test_display_stores_voice_and_last_seen_at_most_once_a_minute(self):
        before = fields.Datetime.now()
        self._poll(voice_available=True)
        self.assertGreaterEqual(self.device.last_seen_at, before)
        self.assertEqual(self.device.voice_available, 'yes')
        recent = fields.Datetime.now() - timedelta(seconds=20)
        self.device.last_seen_at = recent
        self._poll(voice_available=False)
        self.assertEqual((self.device.last_seen_at, self.device.voice_available), (recent, 'yes'))
        self.device.last_seen_at = recent - timedelta(minutes=1)
        self._poll(voice_available=False)
        self.assertGreaterEqual(self.device.last_seen_at, before)
        self.assertEqual(self.device.voice_available, 'no')

    def test_a_read_only_branch_keeps_its_display(self):
        self.make_branch_read_only()
        self._assert_board_and_seen()

    def test_an_unpaid_tenant_keeps_its_display(self):
        self.suspend_for_payment()
        self._assert_board_and_seen()

    def _assert_board_and_seen(self):
        self.assertTrue(self._poll(voice_available=True)['board'])
        self.assertTrue(self.device.last_seen_at)
        self.assertEqual(self.device.voice_available, 'yes')

    def test_a_poll_that_does_not_report_voice_leaves_it_as_it_is(self):
        self._poll()
        self.assertTrue(self.device.last_seen_at)
        self.assertFalse(self.device.voice_available)
        self.sign_in(self.manager)
        self.assertIsNone(self.send('GET', 'devices')['items'][0]['voice_available'])
        self.device.write({'voice_available': 'yes', 'last_seen_at': False})
        self._poll()
        self.assertTrue(self.device.last_seen_at)
        self.assertEqual(self.device.voice_available, 'yes')

    def test_polling_leaves_the_cursor_alone(self):
        cursor = self._poll(voice_available=True)['cursor']
        self.device.last_seen_at = False
        self.assertEqual(self._poll(voice_available=False)['cursor'], cursor)

    def test_a_voice_that_is_no_flag_and_an_unknown_field_are_422(self):
        self.assertEqual(self._poll(422, voice_available='yes')['field'], 'voice_available')
        self.assertEqual(self._poll(422, queue_id=self.queue_a.id)['field'], 'queue_id')

    def test_wrong_token_deleted_device_and_closed_feature_answer_the_same_404(self):
        other, other_token = self.paired('display')
        deleted, deleted_token = self.paired('display')
        foreign, foreign_token = self.paired('display', self.other_queue, self.other_company)
        deleted_path = f'displays/{deleted.id}/board'
        deleted.unlink()
        self.assert_refused_alike({
            'wrong token': (self.path, {'token': 'x' * len(self.token)}),
            'token of another display': (self.path, {'token': other_token}),
            'token that is no text': (self.path, {'token': [self.token]}),
            'no token': (self.path, {}),
            'deleted device': (deleted_path, {'token': deleted_token}),
            'outside the tenant': (f'displays/{foreign.id}/board', {'token': foreign_token}),
            'unknown device': (f'displays/{other.id + 1000}/board', {'token': self.token}),
            'id beyond the column': (f'displays/{2 ** 40}/board', {'token': self.token}),
        }, [(self.path, {'token': self.token})], 'queue.display')

    def test_a_kiosk_token_does_not_open_the_display_route(self):
        kiosk, token = self.paired('kiosk')
        self.answer(f'displays/{kiosk.id}/board', {'token': token}, status=404)

    def test_a_token_in_the_query_string_is_not_read(self):
        self.answer(f'{self.path}?token={self.token}', status=404)

    def test_over_budget_is_429(self):
        self.answer(self.path, {'token': 'wrong'}, status=404)
        self.assert_spent(DEVICE_COUNTER, self.device, 0)
        self.assert_capped(self.path, {'token': self.token}, DEVICE_COUNTER, self.device, DEVICE_LIMIT)

    def test_a_refused_request_still_spends_the_budget(self):
        self._poll(422, voice_available='yes')
        self.assert_spent(DEVICE_COUNTER, self.device, 1)
