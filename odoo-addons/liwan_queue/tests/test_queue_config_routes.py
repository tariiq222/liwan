# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanQueueRouteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

KEYS = {
    'queues': {
        'id', 'name_ar', 'name_en', 'public_label', 'prefix', 'sequence', 'active', 'point_word',
        'point_word_custom_ar', 'point_word_custom_en', 'call_order', 'booked_ratio', 'window_before_minutes',
        'window_after_minutes', 'no_show_action', 'long_wait_minutes',
    },
    'points': {'id', 'label', 'queue_ids', 'active', 'operator', 'opened_at'},
    'priorities': {'id', 'name_ar', 'name_en', 'weight', 'kiosk_selectable', 'active'},
    'hours': {'id', 'queue_id', 'weekday', 'from_minute', 'to_minute'},
}
CREATE = {
    'queues': {'name_ar': 'المختبر', 'name_en': 'Lab', 'public_label': 'المختبر', 'prefix': 'C'},
    'points': {'label': '3'},
    'priorities': {'name_ar': 'كبار السن', 'name_en': 'Elderly'},
    'hours': {'weekday': 0, 'from_minute': 480, 'to_minute': 960},
}
INVALID = {
    'queues': ('booked_ratio', 11),
    'points': ('queue_ids', 'none'),
    'priorities': ('weight', 101),
    'hours': ('weekday', 7),
}


@tagged('post_install', '-at_install', 'liwan')
class TestQueueConfigRoutes(LiwanQueueRouteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.priority = cls.env['liwan.queue.priority'].create({'name_ar': 'أولوية', 'name_en': 'Priority'})
        cls.hours = cls.env['liwan.queue.hours'].create({'weekday': 1, 'from_minute': 0, 'to_minute': 60})
        other = {'company_id': cls.other_company.id}
        cls.other_records = {
            'queues': cls.other_queue,
            'points': cls.env['liwan.queue.point'].create({**other, 'label': '9'}),
            'priorities': cls.env['liwan.queue.priority'].create({**other, 'name_ar': 'أخرى', 'name_en': 'Other'}),
            'hours': cls.env['liwan.queue.hours'].create({**other, 'weekday': 0, 'from_minute': 0, 'to_minute': 60}),
        }
        cls.own_records = {
            'queues': cls.queue_a, 'points': cls.point_1, 'priorities': cls.priority, 'hours': cls.hours,
        }

    def test_every_answer_has_exactly_the_keys_of_the_shape(self):
        self.sign_in(self.manager)
        for resource, keys in KEYS.items():
            created = self.send('POST', resource, CREATE[resource])
            patched = self.send('PATCH', f'{resource}/{created["id"]}', {})
            listed = self.send('GET', resource)
            self.assertEqual(set(created), keys, resource)
            self.assertEqual(patched, created, resource)
            self.assertEqual(listed['total'], len(listed['items']), resource)
            self.assertIn(created, listed['items'], resource)

    def test_lists_carry_only_the_current_company(self):
        self.sign_in(self.agent)
        for resource, record in self.other_records.items():
            ids = [item['id'] for item in self.send('GET', resource)['items']]
            self.assertIn(self.own_records[resource].id, ids, resource)
            self.assertNotIn(record.id, ids, resource)

    def test_optional_fields_take_the_model_defaults(self):
        self.sign_in(self.manager)
        service = self.send('POST', 'queues', CREATE['queues'])
        self.assertEqual(
            (service['point_word'], service['call_order'], service['booked_ratio'], service['active']),
            ('inherit', 'promised_time', 2, True),
        )
        self.assertEqual(self.send('POST', 'points', CREATE['points'])['queue_ids'], [])
        self.assertEqual(self.send('POST', 'priorities', CREATE['priorities'])['weight'], 1)
        self.assertIsNone(self.send('POST', 'hours', CREATE['hours'])['queue_id'])

    def test_agent_is_refused_every_write(self):
        self.sign_in(self.agent)
        for resource, values in CREATE.items():
            self.send('POST', resource, values, status=403)
            self.send('PATCH', f'{resource}/{self.own_records[resource].id}', {}, status=403)
        self.send('DELETE', f'hours/{self.hours.id}', status=403)
        self.assertTrue(self.hours.exists())

    def test_outsider_is_refused_every_read(self):
        self.sign_in(self.outsider)
        for resource in KEYS:
            self.send('GET', resource, status=403)

    def test_a_closed_feature_refuses_read_and_write(self):
        set_probe_feature(self, 'queue.enabled', enabled=False)
        self.sign_in(self.manager)
        for resource, values in CREATE.items():
            self.send('GET', resource, status=403)
            self.send('POST', resource, values, status=403)
            self.send('PATCH', f'{resource}/{self.own_records[resource].id}', {}, status=403)
        self.send('DELETE', f'hours/{self.hours.id}', status=403)

    def test_a_record_of_another_company_is_not_found(self):
        self.sign_in(self.manager)
        for resource, record in self.other_records.items():
            self.send('PATCH', f'{resource}/{record.id}', {}, status=404)
        self.send('DELETE', f'hours/{self.other_records["hours"].id}', status=404)
        self.assertTrue(self.other_records['hours'].exists())

    def test_a_service_of_another_company_cannot_be_linked(self):
        self.sign_in(self.manager)
        refused = self.send('POST', 'points', {'label': '3', 'queue_ids': [self.other_queue.id]}, status=422)
        self.assertEqual(refused['field'], 'queue_ids')
        refused = self.send('POST', 'hours', {**CREATE['hours'], 'queue_id': self.other_queue.id}, status=422)
        self.assertEqual(refused['field'], 'queue_id')

    def test_a_company_id_in_the_body_is_refused(self):
        self.sign_in(self.manager)
        for resource, values in CREATE.items():
            self.send('POST', resource, {**values, 'company_id': self.other_company.id}, status=404)

    def test_an_unknown_key_or_a_bad_value_is_422_on_the_field(self):
        self.sign_in(self.manager)
        for resource, (field, value) in INVALID.items():
            path = f'{resource}/{self.own_records[resource].id}'
            self.assertEqual(self.send('PATCH', path, {'nope': 1}, status=422)['field'], 'nope')
            self.assertEqual(self.send('PATCH', path, {field: value}, status=422)['field'], field)
            self.assertEqual(self.send('POST', resource, {**CREATE[resource], field: value}, status=422)['field'], field)

    def test_a_nul_byte_in_a_text_is_422_on_the_field(self):
        self.sign_in(self.manager)
        refused = self.send('POST', 'queues', {**CREATE['queues'], 'name_ar': 'a\x00b'}, status=422)
        self.assertEqual(refused['field'], 'name_ar')

    def test_a_lone_surrogate_in_a_text_is_422_on_the_field(self):
        self.sign_in(self.manager)
        refused = self.send('PATCH', f'points/{self.point_1.id}', {'label': 'a\ud800'}, status=422)
        self.assertEqual(refused['field'], 'label')

    def test_a_missing_required_field_is_422_on_it(self):
        self.sign_in(self.manager)
        for resource, values in CREATE.items():
            first = next(iter(values))
            body = {name: value for name, value in values.items() if name != first}
            self.assertEqual(self.send('POST', resource, body, status=422)['field'], first)

    def test_archive_and_restore_through_patch(self):
        self.sign_in(self.manager)
        for resource in ('queues', 'points', 'priorities'):
            record_id = self.own_records[resource].id
            self.assertFalse(self.send('PATCH', f'{resource}/{record_id}', {'active': False})['active'])
            listed = {
                flag: [item['id'] for item in self.send('GET', f'{resource}?active={flag}')['items']]
                for flag in ('true', 'false', 'all')
            }
            self.assertNotIn(record_id, listed['true'], resource)
            self.assertIn(record_id, listed['false'], resource)
            self.assertIn(record_id, listed['all'], resource)
            self.assertTrue(self.send('PATCH', f'{resource}/{record_id}', {'active': True})['active'])
        self.assertEqual(self.send('GET', 'queues?active=maybe', status=422)['field'], 'active')

    def test_an_operated_point_is_not_archived(self):
        service = self.env['liwan.queue.service'].with_user(self.agent)
        service._liwan_open_point(self.point_1.with_user(self.agent))
        self.sign_in(self.manager)
        refused = self.send('PATCH', f'points/{self.point_1.id}', {'active': False}, status=409)
        self.assertEqual(refused['code'], 'conflict')
        self.assertTrue(self.point_1.active)

    def test_duplicate_prefix_is_422_on_prefix(self):
        self.sign_in(self.manager)
        self.assertEqual(self.send('POST', 'queues', {**CREATE['queues'], 'prefix': 'A'}, status=422)['field'], 'prefix')
        refused = self.send('PATCH', f'queues/{self.queue_b.id}', {'prefix': 'A'}, status=422)
        self.assertEqual(refused['field'], 'prefix')
        self.send('PATCH', f'queues/{self.queue_a.id}', {'prefix': 'A'})

    def test_hours_that_do_not_end_after_they_start_are_422(self):
        self.sign_in(self.manager)
        refused = self.send('PATCH', f'hours/{self.hours.id}', {'from_minute': 60}, status=422)
        self.assertEqual(refused['field'], 'to_minute')

    def test_delete_hours_answers_deleted_and_id(self):
        self.sign_in(self.manager)
        hours_id = self.hours.id
        self.assertEqual(self.send('DELETE', f'hours/{hours_id}'), {'deleted': True, 'id': hours_id})
        self.assertFalse(self.hours.exists())
