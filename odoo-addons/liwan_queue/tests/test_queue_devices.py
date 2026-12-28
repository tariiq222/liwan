# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .device_case import LiwanQueueDeviceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

DEVICE_KEYS = {'id', 'name', 'kind', 'queue_ids', 'paired_at', 'last_seen_at', 'voice_available'}
SECRETS = ('token_hash', 'pairing_code', 'pairing_secret_hash')


@tagged('post_install', '-at_install', 'liwan')
class TestQueueDevices(LiwanQueueDeviceCase):

    def _body(self, code, **values):
        return {'code': code, 'kind': 'kiosk', 'name': 'Entrance', 'queue_ids': self.queue_a.ids, **values}

    def _pending(self):
        """``(device, code)`` of a new pending device."""
        return self.guest._liwan_new_pairing()[:2]

    def test_bind_answers_exactly_the_device_shape(self):
        device, code = self._pending()
        self.sign_in(self.manager)
        body = self.send('POST', 'devices/pair', self._body(code, queue_ids=(self.queue_a | self.queue_b).ids))
        self.assertEqual(set(body), DEVICE_KEYS)
        self.assertEqual((body['id'], body['name'], body['kind']), (device.id, 'Entrance', 'kiosk'))
        self.assertEqual(set(body['queue_ids']), set((self.queue_a | self.queue_b).ids))
        self.assertRegex(body['paired_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertEqual((body['last_seen_at'], body['voice_available']), (None, None))
        self.assertEqual((device.company_id, bool(device.token_hash)), (self.env.company, False))

    def test_bind_accepts_a_lowercase_and_spaced_code(self):
        device, _code = self._pending()
        device.pairing_code = 'K7M2QX'
        self.sign_in(self.manager)
        self.assertEqual(self.send('POST', 'devices/pair', self._body(' k7m 2qx '))['id'], device.id)

    def test_bind_restarts_the_window_in_which_the_token_is_claimed(self):
        device, code = self._pending()
        device.pairing_expires_at = fields.Datetime.now() + timedelta(seconds=30)
        self.env['liwan.queue.device']._liwan_bind(code, 'kiosk', 'Entrance', self.queue_a)
        self.assertGreater(device.pairing_expires_at, fields.Datetime.now() + timedelta(minutes=9))

    def test_unknown_expired_and_used_codes_are_the_same_404(self):
        expired, expired_code = self._pending()
        _used, used_code = self._pending()
        # Last: a later pairing would drop the expired row, and its code would then be an unknown one.
        expired.pairing_expires_at = fields.Datetime.now()
        self.sign_in(self.manager)
        self.send('POST', 'devices/pair', self._body(used_code))
        answers = [self.send('POST', 'devices/pair', self._body(code), status=404) for code in ('I' * 6, expired_code, used_code)]
        self.assertEqual(answers[1:], answers[:1] * 2)
        self.assertFalse(expired.company_id)

    def test_bind_needs_settings_manage_and_the_feature_of_the_kind(self):
        device, code = self._pending()
        self.sign_in(self.agent)
        self.send('POST', 'devices/pair', self._body(code), status=403)
        with self.assertRaises(AccessError):
            self.env['liwan.queue.device'].with_user(self.agent)._liwan_bind(code, 'kiosk', 'Entrance', self.queue_a)
        set_probe_feature(self, 'queue.kiosk', enabled=False)
        self.sign_in(self.manager)
        self.send('POST', 'devices/pair', self._body(code), status=403)
        self.assertFalse(device.company_id)
        self.assertEqual(self.send('POST', 'devices/pair', self._body(code, kind='display'))['kind'], 'display')

    def test_bind_refuses_services_of_another_company(self):
        device, code = self._pending()
        self.sign_in(self.manager)
        for ids in (self.other_queue.ids, (self.queue_a | self.other_queue).ids):
            refused = self.send('POST', 'devices/pair', self._body(code, queue_ids=ids), status=422)
            self.assertEqual(refused['field'], 'queue_ids')
        self.assertFalse(device.company_id)
        with self.assertRaises(UserError):
            self.env['liwan.queue.device']._liwan_bind(code, 'kiosk', 'Entrance', self.other_queue)

    def test_a_grant_in_a_branch_binds_and_lists_nothing_in_the_parent(self):
        company = self.env.company
        branch = self.env['res.company'].create({'name': 'Queue device branch', 'parent_id': company.id})
        user = new_test_user(
            self.env, login='queue_device_branch', password='queue_device_branch_pass_123',
            groups='liwan_core.group_employee', company_id=company.id,
            company_ids=[Command.set((company | branch).ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': self.env.ref('liwan_queue.role_queue_manager').id, 'company_id': branch.id,
        })
        own, _token = self.paired()
        pending, code = self._pending()
        self.sign_in(user)
        self.send('GET', 'devices', status=403)
        self.send('POST', 'devices/pair', self._body(code), status=403)
        self.send('PATCH', f'devices/{own.id}', {'name': 'Taken'}, status=404)
        self.send('DELETE', f'devices/{own.id}', status=404)
        self.assertFalse(pending.company_id)
        self.assertEqual(own.name, 'Entrance')

    def test_a_bad_body_is_422_on_the_field(self):
        _device, code = self._pending()
        self.sign_in(self.manager)
        for field, value in (
            ('code', ''), ('code', 7), ('code', '\x00'), ('kind', 'printer'), ('kind', None), ('kind', ['kiosk']),
            ('name', ' '), ('name', 'a\x00b'), ('name', '\ud800'), ('queue_ids', 'all'), ('company', 1),
        ):
            refused = self.send('POST', 'devices/pair', {**self._body(code), field: value}, status=422)
            self.assertEqual(refused['field'], field, value)
        for field in ('code', 'kind', 'name', 'queue_ids'):
            body = self._body(code)
            del body[field]
            self.assertEqual(self.send('POST', 'devices/pair', body, status=422)['field'], field)

    def test_the_list_holds_the_bound_devices_of_the_company_and_no_secret(self):
        device, token = self.paired('display')
        self._pending()
        self.paired(queues=self.other_queue, company=self.other_company)
        self.sign_in(self.manager)
        body = self.send('GET', 'devices')
        self.assertEqual(([item['id'] for item in body['items']], body['total']), (device.ids, 1))
        self.assertEqual(set(body['items'][0]), DEVICE_KEYS)
        text = str(body)
        for secret in (token, *(device[name] for name in SECRETS if device[name])):
            self.assertNotIn(secret, text)
        self.sign_in(self.agent)
        self.send('GET', 'devices', status=403)

    def test_voice_is_unknown_until_a_display_reports_it(self):
        display, _token = self.paired('display')
        kiosk, _token = self.paired('kiosk')
        self.sign_in(self.manager)

        def voices():
            return {item['id']: item['voice_available'] for item in self.send('GET', 'devices')['items']}

        self.assertEqual(voices(), {display.id: None, kiosk.id: None})
        (display | kiosk).write({'last_seen_at': fields.Datetime.now()})
        self.assertEqual(voices(), {display.id: None, kiosk.id: None})
        for stored, shown in (('no', False), ('yes', True)):
            display.voice_available = stored
            self.assertEqual(voices(), {display.id: shown, kiosk.id: None})

    def test_patch_changes_the_name_and_the_services_alone(self):
        device, token = self.paired()
        self.sign_in(self.manager)
        body = self.send('PATCH', f'devices/{device.id}', {'name': 'Hall', 'queue_ids': self.queue_b.ids})
        self.assertEqual((body['name'], body['queue_ids']), ('Hall', self.queue_b.ids))
        self.assertEqual(self.guest._liwan_device(device.id, token, 'kiosk'), device)
        for field, value in (('kind', 'display'), ('token_hash', 'x'), ('name', None), ('queue_ids', self.other_queue.ids)):
            refused = self.send('PATCH', f'devices/{device.id}', {field: value}, status=422)
            self.assertEqual(refused['field'], field)
        self.sign_in(self.agent)
        self.send('PATCH', f'devices/{device.id}', {'name': 'Taken'}, status=403)

    def test_an_archived_service_stays_linked(self):
        device, _token = self.paired()
        self.queue_a.active = False
        self.sign_in(self.manager)
        self.assertEqual(self.send('PATCH', f'devices/{device.id}', {'name': 'Hall'})['queue_ids'], self.queue_a.ids)

    def test_delete_device_answers_deleted_and_id_and_kills_the_token(self):
        device, token = self.paired()
        device_id = device.id
        self.sign_in(self.agent)
        self.send('DELETE', f'devices/{device_id}', status=403)
        self.sign_in(self.manager)
        self.assertEqual(self.send('DELETE', f'devices/{device_id}'), {'deleted': True, 'id': device_id})
        with self.assertRaises(MissingError):
            self.guest._liwan_device(device_id, token, 'kiosk')
        self.send('DELETE', f'devices/{device_id}', status=404)

    def test_a_pending_device_and_one_of_another_company_are_not_found(self):
        pending, _code = self._pending()
        foreign, _token = self.paired(queues=self.other_queue, company=self.other_company)
        self.sign_in(self.manager)
        for device in (pending, foreign):
            self.send('PATCH', f'devices/{device.id}', {'name': 'Taken'}, status=404)
            self.send('DELETE', f'devices/{device.id}', status=404)
            self.assertTrue(device.exists())

    def test_a_closed_application_refuses_every_device_route(self):
        device, _token = self.paired()
        _pending, code = self._pending()
        set_probe_feature(self, 'queue.enabled', enabled=False)
        self.sign_in(self.manager)
        self.send('GET', 'devices', status=403)
        self.send('POST', 'devices/pair', self._body(code), status=403)
        self.send('PATCH', f'devices/{device.id}', {'name': 'Hall'}, status=403)
        self.send('DELETE', f'devices/{device.id}', status=403)
        self.assertTrue(device.exists())

    def test_only_a_manager_reaches_the_devices_and_nobody_creates_one(self):
        device, _token = self.paired()
        Device = self.env['liwan.queue.device']
        self.assertEqual(Device.with_user(self.manager).search([]), device)
        with self.assertRaises(AccessError):
            Device.with_user(self.manager).create({})
        for user in (self.agent, self.outsider):
            with self.assertRaises(AccessError, msg=user.login):
                Device.with_user(user).search([])
