# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .device_case import LiwanQueueDeviceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_queue.controllers.public_common import (
    DEVICE_COUNTER,
    DEVICE_LIMIT,
)
from odoo.addons.liwan_queue.controllers.public_pairing import (
    PAIRING_COUNTER,
    PAIRING_LIMIT,
)
from odoo.addons.liwan_queue.models.queue_device import (
    CODE_ALPHABET,
    CODE_LENGTH,
    MAX_PENDING,
    PAIRING_MINUTES,
)

STATUS = 'pairing/status'


@tagged('post_install', '-at_install', 'liwan')
class TestQueuePairingRoutes(LiwanQueueDeviceCase):

    def _bind(self, code, kind='kiosk'):
        return self.env['liwan.queue.device']._liwan_bind(code, kind, 'Entrance', self.queue_a)

    def _profile(self):
        return self.env['liwan.entitlement.service']._liwan_profile()

    def test_pairing_answers_a_six_character_code_valid_ten_minutes(self):
        before = fields.Datetime.now()
        pairing = self.answer('pairing')
        self.assertEqual(set(pairing), {'device_id', 'code', 'secret', 'expires_at'})
        self.assertEqual(len(pairing['code']), CODE_LENGTH)
        self.assertLessEqual(set(pairing['code']), set(CODE_ALPHABET))
        expires_at = fields.Datetime.to_datetime(pairing['expires_at'].replace('T', ' ').rstrip('Z'))
        self.assertGreaterEqual(expires_at, before + timedelta(minutes=PAIRING_MINUTES))
        self.assertLessEqual(expires_at, fields.Datetime.now() + timedelta(minutes=PAIRING_MINUTES))

    def test_status_is_pending_then_answers_the_token_exactly_once(self):
        pairing = self.answer('pairing')
        poll = {'device_id': pairing['device_id'], 'secret': pairing['secret']}
        self.assertEqual(self.answer(STATUS, poll), {'state': 'pending', 'kind': None, 'token': None})
        device = self._bind(pairing['code'], 'display')
        answer = self.answer(STATUS, poll)
        self.assertEqual((set(answer), answer['state'], answer['kind']), ({'state', 'kind', 'token'}, 'paired', 'display'))
        self.assertEqual(self.guest._liwan_device(device.id, answer['token'], 'display'), device)
        self.assertEqual(self.answer(STATUS, poll, status=404)['code'], 'not_found')
        self.assertEqual(self.guest._liwan_device(device.id, answer['token'], 'display'), device)

    def test_wrong_secret_expired_code_and_unknown_device_are_the_same_404(self):
        pending, _code, secret = self.guest._liwan_new_pairing()
        expired, _code, expired_secret = self.guest._liwan_new_pairing()
        expired.write({'pairing_expires_at': fields.Datetime.now() - timedelta(seconds=1)})
        claimed, claimed_secret = self.bound()
        token = self.guest._liwan_claim_token(claimed)
        foreign, foreign_secret = self.bound(queues=self.other_queue, company=self.other_company)
        bodies = {
            'wrong secret': {'device_id': pending.id, 'secret': 'x' * len(secret)},
            'secret of another device': {'device_id': pending.id, 'secret': expired_secret},
            'no secret': {'device_id': pending.id},
            'secret that is no text': {'device_id': pending.id, 'secret': [secret]},
            'secret that cannot be encoded': {'device_id': pending.id, 'secret': '\ud800'},
            'secret beyond any length': {'device_id': pending.id, 'secret': 'x' * 100000},
            'expired': {'device_id': expired.id, 'secret': expired_secret},
            'claimed': {'device_id': claimed.id, 'secret': claimed_secret},
            'token as secret': {'device_id': claimed.id, 'secret': token},
            'outside the tenant': {'device_id': foreign.id, 'secret': foreign_secret},
            'unknown device': {'device_id': foreign.id + 1000, 'secret': secret},
            'id beyond the column': {'device_id': 2 ** 40, 'secret': secret},
            'id as text': {'device_id': str(pending.id), 'secret': secret},
            'id as a flag': {'device_id': True, 'secret': secret},
            'nothing': {},
        }
        answers = {case: self.ask(STATUS, body) for case, body in bodies.items()}
        set_probe_feature(self, 'queue.enabled', enabled=False)
        answers['closed feature'] = self.ask(STATUS, {'device_id': pending.id, 'secret': secret})
        answers['closed feature on pairing'] = self.ask('pairing')
        expected = (404, answers['wrong secret'].json())
        self.assertEqual(expected[1]['code'], 'not_found')
        for case, response in answers.items():
            self.assertEqual((response.status_code, response.json()), expected, case)
        self.assertFalse(foreign.token_hash)

    def test_an_expired_binding_is_not_claimed(self):
        device, secret = self.bound()
        device.pairing_expires_at = fields.Datetime.now()
        self.answer(STATUS, {'device_id': device.id, 'secret': secret}, status=404)
        self.assertFalse(device.token_hash)

    def test_one_of_the_two_features_is_enough(self):
        set_probe_feature(self, 'queue.kiosk', enabled=False)
        self.answer('pairing')
        set_probe_feature(self, 'queue.display', enabled=False)
        self.answer('pairing', status=404)

    def test_an_unknown_field_is_422(self):
        self.assertEqual(self.answer('pairing', {'kind': 'kiosk'}, status=422)['field'], 'kind')
        self.assertEqual(self.answer(STATUS, {'token': 'x'}, status=422)['field'], 'token')

    def test_a_secret_in_the_query_string_is_not_read(self):
        device, _code, secret = self.guest._liwan_new_pairing()
        self.answer(f'{STATUS}?device_id={device.id}&secret={secret}', status=404)

    def test_fifty_pending_devices_cap_the_next_pairing_at_429(self):
        devices = [self.guest._liwan_new_pairing()[0] for _ in range(MAX_PENDING)]
        self.assertEqual(self.answer('pairing', status=429)['code'], 'rate_limited')
        # A bound device waits for nobody, and an expired pairing is dropped.
        self._bind(devices[0].pairing_code)
        self.answer('pairing')
        self.answer('pairing', status=429)
        devices[1].pairing_expires_at = fields.Datetime.now()
        self.answer('pairing')
        self.assertFalse(devices[1].exists())
        self.assertTrue(devices[0].exists())

    def test_a_refused_pairing_spends_the_budget(self):
        for _ in range(MAX_PENDING):
            self.guest._liwan_new_pairing()
        self.answer('pairing', status=429)
        counter = self.env['liwan.api.public.limit'].search([('scope', '=', PAIRING_COUNTER)])
        self.assertEqual((counter.res_id, counter.reads), (self._profile().id, 1))

    def test_new_codes_are_capped_a_minute_for_the_tenant(self):
        self.spend(PAIRING_COUNTER, self._profile(), PAIRING_LIMIT)
        self.assertEqual(self.answer('pairing', status=429)['code'], 'rate_limited')
        self.assertFalse(self.env['liwan.queue.device'].search([]))

    def test_status_is_capped_a_minute_for_the_holder_alone(self):
        device, _code, secret = self.guest._liwan_new_pairing()
        poll = {'device_id': device.id, 'secret': secret}
        self.answer(STATUS, {**poll, 'secret': 'wrong'}, status=404)
        self.assertFalse(self.env['liwan.api.public.limit'].search([('scope', '=', DEVICE_COUNTER)]))
        self.spend(DEVICE_COUNTER, device, DEVICE_LIMIT - 1)
        self.answer(STATUS, poll)
        self.assertEqual(self.answer(STATUS, poll, status=429)['code'], 'rate_limited')
