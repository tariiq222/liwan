# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .device_case import LiwanQueueDeviceCase
from .fake_consumer import FakeConsumer
from odoo.addons.liwan_queue.controllers.public_common import (
    DEVICE_COUNTER,
    DEVICE_LIMIT,
)

CONFIG_KEYS = {'branch_name', 'walk_in', 'check_in', 'queues', 'priorities'}
SLIP_KEYS = {
    'number', 'branch_name', 'queue_public_label', 'issued_at', 'heading_ar', 'heading_en', 'footer_ar', 'footer_en',
    'paper', 'output', 'waiting_ahead', 'estimated_wait_minutes',
}
KEY = 'attempt-0123456789'


@tagged('post_install', '-at_install', 'liwan')
class TestQueuePublicKiosk(LiwanQueueDeviceCase):

    def setUp(self):
        super().setUp()
        self.device, self.token = self.paired('kiosk')
        self.path = f'kiosks/{self.device.id}'

    def _config(self, **body):
        return self.answer(f'{self.path}/config', {'token': self.token, **body})

    def _issue(self, status=200, **body):
        """The answer to an issue for service A under ``KEY``, unless BODY says otherwise."""
        body = {'token': self.token, 'queue_id': self.queue_a.id, 'request_key': KEY, **body}
        return self.answer(f'{self.path}/tickets', body, status)

    def _tickets(self):
        return self.env['liwan.queue.ticket'].search([])

    def _assert_refused(self, status, code, field=None, **body):
        """The issue is refused and leaves no ticket."""
        answer = self._issue(status, **body)
        self.assertEqual((answer['code'], answer.get('field')), (code, field), body)
        self.assertFalse(self._tickets(), body)

    def test_config_lists_only_the_devices_active_services(self):
        self.device.queue_ids = self.queue_a | self.queue_b
        self.issue(self.queue_b)
        self.queue_a.active = False
        answer = self._config()
        self.assertEqual(set(answer), {'cursor', 'config'})
        config = answer['config']
        self.assertEqual(set(config), CONFIG_KEYS)
        self.assertEqual((config['branch_name'], config['walk_in'], config['check_in']), (self.env.company.name, True, False))
        self.assertEqual(config['queues'], [{
            'id': self.queue_b.id, 'public_label': self.queue_b.public_label, 'issuing_open': True, 'waiting': 1,
            'estimated_wait_minutes': None,
        }])
        self.assertTrue(self.device.last_seen_at)

    def test_config_offers_only_the_kiosk_priorities(self):
        offered, archived, _reception_only, _foreign = self.env['liwan.queue.priority'].create([
            {'name_ar': 'كبار السن', 'name_en': 'Elderly', 'kiosk_selectable': True},
            {'name_ar': 'أ', 'name_en': 'A', 'kiosk_selectable': True},
            {'name_ar': 'ب', 'name_en': 'B'},
            {'name_ar': 'ج', 'name_en': 'C', 'kiosk_selectable': True, 'company_id': self.other_company.id},
        ])
        archived.active = False
        self.assertEqual(
            self._config()['config']['priorities'], [{'id': offered.id, 'name_ar': 'كبار السن', 'name_en': 'Elderly'}],
        )

    def test_a_device_with_no_active_service_gets_an_empty_list_and_issues_nothing(self):
        self.queue_a.active = False
        self.assertEqual(self._config()['config']['queues'], [])
        self._assert_refused(404, 'not_found', 'queue_id')

    def test_a_current_cursor_answers_no_config(self):
        cursor = self._config()['cursor']
        self.assertEqual(self._config(cursor=cursor), {'cursor': cursor, 'config': None})
        self._issue()
        answer = self._config(cursor=cursor)
        self.assertNotEqual(answer['cursor'], cursor)
        self.assertEqual(answer['config']['queues'][0]['waiting'], 1)

    def test_kiosk_cursor_changes_when_issuing_opens_or_closes_with_no_write(self):
        self.env['liwan.queue.settings'].create({'timezone': 'Asia/Riyadh'})
        # Mondays from 08:00 to 17:00; 2026-01-05 is one, and Riyadh is UTC+3.
        self.env['liwan.queue.hours'].create({'weekday': 0, 'from_minute': 480, 'to_minute': 1020})
        cursors = []
        for time in ('04:55', '06:00', '09:00', '14:05'):
            with self.at(f'2026-01-05 {time}:00'):
                cursors.append(self.env['liwan.queue.board']._liwan_device_cursor(self.device))
        before, opened, later, after = cursors
        self.assertEqual(opened, later)
        self.assertNotIn(opened, (before, after))

    def test_kiosk_issues_a_walk_in_ticket_with_access_and_slip(self):
        answer = self._issue()
        ticket = self._tickets()
        self.assertEqual(set(answer), {'access', 'slip'})
        self.assertEqual(answer['access'], {'ticket_id': ticket.id, 'token': ticket.access_token})
        self.assertEqual(set(answer['slip']), SLIP_KEYS)
        self.assertEqual((answer['slip']['number'], answer['slip']['waiting_ahead']), (ticket.number, 0))
        self.assertEqual(
            (ticket.company_id, ticket.source, ticket.priority_class, ticket.step_ids.queue_id),
            (self.env.company, 'kiosk', 'walk_in', self.queue_a),
        )

    def test_kiosk_retry_after_a_lost_reply_returns_the_same_number_and_access(self):
        first = self._issue()
        # The body of a repeat is not compared, and what closed since the first attempt does not hide its ticket.
        self.close_issuing()
        self.env['liwan.queue.settings'].create({'kiosk_walk_in': 'forbidden'})
        again = self._issue(queue_id=self.queue_b.id)
        self.assertEqual((again['access'], again['slip']['number']), (first['access'], first['slip']['number']))
        self.assertEqual(len(self._tickets()), 1)
        self.assert_spent(DEVICE_COUNTER, self.device, 2)

    def test_two_kiosks_with_the_same_key_get_two_tickets(self):
        first = self._issue()
        other, token = self.paired('kiosk')
        body = {'token': token, 'queue_id': self.queue_a.id, 'request_key': KEY}
        second = self.answer(f'kiosks/{other.id}/tickets', body)
        self.assertNotEqual(first['access']['ticket_id'], second['access']['ticket_id'])
        self.assertNotEqual(first['slip']['number'], second['slip']['number'])

    def test_issue_without_a_request_key_is_422_on_request_key(self):
        body = {'token': self.token, 'queue_id': self.queue_a.id}
        self.assertEqual(self.answer(f'{self.path}/tickets', body, status=422)['field'], 'request_key')
        for key in ('short', 'x' * 65, 'attempt 0123456789', KEY + '\n', '\ud800' * 16, None, 5):
            self._assert_refused(422, 'invalid', 'request_key', request_key=key)

    def test_a_malformed_id_is_422(self):
        for value in (None, '1', True, 0, -1, 2 ** 40):
            self._assert_refused(422, 'invalid', 'queue_id', queue_id=value)
            self._assert_refused(422, 'invalid', 'priority_id', priority_id=value)

    def test_special_needs_a_kiosk_selectable_priority(self):
        offered, reception_only, foreign = self.env['liwan.queue.priority'].create([
            {'name_ar': 'كبار السن', 'name_en': 'Elderly', 'kiosk_selectable': True},
            {'name_ar': 'أ', 'name_en': 'A'},
            {'name_ar': 'ب', 'name_en': 'B', 'kiosk_selectable': True, 'company_id': self.other_company.id},
        ])
        for priority_id in (reception_only.id, foreign.id, foreign.id + 1000):
            self._assert_refused(404, 'not_found', 'priority_id', priority_id=priority_id)
        self._issue(priority_id=offered.id)
        ticket = self._tickets()
        self.assertEqual((ticket.priority_class, ticket.priority_id), ('special', offered))

    def test_walk_in_forbidden_is_409(self):
        self.env['liwan.queue.settings'].create({'kiosk_walk_in': 'forbidden'})
        self.assertFalse(self._config()['config']['walk_in'])
        self._assert_refused(409, 'conflict')

    def test_closed_hours_are_409(self):
        self.close_issuing()
        self.assertFalse(self._config()['config']['queues'][0]['issuing_open'])
        self._assert_refused(409, 'conflict', 'queue_id')

    def test_a_read_only_branch_shows_the_kiosk_but_issues_nothing(self):
        self.make_branch_read_only()
        self.assertTrue(self._config()['config'])
        self.assertTrue(self.device.last_seen_at)
        self._assert_refused(403, 'branch_read_only')

    def test_an_unpaid_tenant_shows_the_kiosk_but_issues_nothing(self):
        self.suspend_for_payment()
        self.assertTrue(self._config()['config'])
        self.assertTrue(self.device.last_seen_at)
        # The route's feature is closed to writes, which answers as a wrong token does.
        self._assert_refused(404, 'not_found')

    def test_a_service_outside_the_device_is_404(self):
        for queue_id in (self.queue_b.id, self.other_queue.id, self.other_queue.id + 1000):
            self._assert_refused(404, 'not_found', 'queue_id', queue_id=queue_id)

    def test_check_in_follows_the_links_hook(self):
        answer = self._config()
        self.assertIs(answer['config']['check_in'], False)
        FakeConsumer(self, 'test.visit')
        # The consumer's switch writes nothing in the queue, and a polling kiosk still learns of it.
        self.assertIs(self._config(cursor=answer['cursor'])['config']['check_in'], True)

    def test_wrong_token_deleted_device_and_closed_feature_answer_the_same_404(self):
        deleted, deleted_token = self.paired('kiosk')
        foreign, foreign_token = self.paired('kiosk', self.other_queue, self.other_company)
        deleted_path = f'kiosks/{deleted.id}'
        deleted.unlink()
        refused, valid = {}, []
        for route, body in (('config', {}), ('tickets', {'queue_id': self.queue_a.id, 'request_key': KEY})):
            path = f'{self.path}/{route}'
            valid.append((path, {**body, 'token': self.token}))
            refused.update({
                f'wrong token on {route}': (path, {**body, 'token': 'x' * len(self.token)}),
                f'no token on {route}': (path, body),
                f'deleted device on {route}': (f'{deleted_path}/{route}', {**body, 'token': deleted_token}),
                f'outside the tenant on {route}': (f'kiosks/{foreign.id}/{route}', {**body, 'token': foreign_token}),
            })
        self.assert_refused_alike(refused, valid, 'queue.kiosk')

    def test_a_display_token_does_not_open_a_kiosk_route(self):
        display, token = self.paired('display')
        self.answer(f'kiosks/{display.id}/config', {'token': token}, status=404)
        body = {'token': token, 'queue_id': self.queue_a.id, 'request_key': KEY}
        self.answer(f'kiosks/{display.id}/tickets', body, status=404)
        self.assertFalse(self._tickets())

    def test_a_token_in_the_query_string_is_not_read(self):
        for route in ('config', 'tickets'):
            self.answer(f'{self.path}/{route}?token={self.token}', status=404)

    def test_over_budget_is_429(self):
        self.assert_capped(f'{self.path}/config', {'token': self.token}, DEVICE_COUNTER, self.device, DEVICE_LIMIT)
        # Both routes of the device spend the same budget.
        self._assert_refused(429, 'rate_limited')

    def test_a_refused_request_still_spends_the_budget(self):
        self.close_issuing()
        self._issue(409)
        self._issue(404, queue_id=self.queue_b.id)
        self._issue(422, request_key='short')
        self.assert_spent(DEVICE_COUNTER, self.device, 3)
