# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import MissingError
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
        claimed, claimed_secret = self.bound()
        token = self.guest._liwan_claim_token(claimed)
        foreign, foreign_secret = self.bound(queues=self.other_queue, company=self.other_company)
        # Last: a later pairing would drop the expired row, and the case would then be an unknown device.
        expired.write({'pairing_expires_at': fields.Datetime.now() - timedelta(seconds=1)})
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
            'unknown field, no secret': {'unexpected': 'x'},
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
        self.assertTrue(expired.exists())

    def test_an_expired_binding_is_not_claimed(self):
        device, secret = self.bound()
        device.pairing_expires_at = fields.Datetime.now()
        self.answer(STATUS, {'device_id': device.id, 'secret': secret}, status=404)
        self.assertFalse(device.token_hash)

    def test_a_binding_of_an_archived_branch_is_not_claimed(self):
        branch = self.env['res.company'].create({'name': 'Queue archived branch', 'parent_id': self.env.company.id})
        device, secret = self.bound(queues=self.env['liwan.queue.queue'], company=branch)
        self.archive_branch(branch)
        self.answer(STATUS, {'device_id': device.id, 'secret': secret}, status=404)
        self.assertFalse(device.token_hash)

    def test_one_of_the_two_features_is_enough(self):
        set_probe_feature(self, 'queue.kiosk', enabled=False)
        self.answer('pairing')
        set_probe_feature(self, 'queue.display', enabled=False)
        self.answer('pairing', status=404)

    def test_an_unknown_field_is_422(self):
        self.assertEqual(self.answer('pairing', {'kind': 'kiosk'}, status=422)['field'], 'kind')
        device, _code, secret = self.guest._liwan_new_pairing()
        poll = {'device_id': device.id, 'secret': secret, 'token': 'x'}
        self.assertEqual(self.answer(STATUS, poll, status=422)['field'], 'token')

    def test_a_secret_in_the_query_string_is_not_read(self):
        device, _code, secret = self.guest._liwan_new_pairing()
        self.answer(f'{STATUS}?device_id={device.id}&secret={secret}', status=404)

    def _fill(self):
        """``[(device, code, secret)]`` of as many pending devices as there may be, oldest first."""
        return [self.guest._liwan_new_pairing() for _ in range(MAX_PENDING)]

    def _pending_ids(self):
        return self.env['liwan.queue.device'].search([('company_id', '=', False)], order='id').ids

    def test_at_the_cap_a_new_device_replaces_the_oldest_pending_one(self):
        pairings = self._fill()
        (oldest, code, secret), (second, _code, _secret) = pairings[:2]
        oldest_id = oldest.id
        pairing = self.answer('pairing')
        self.assertFalse(oldest.exists())
        self.assertEqual(self._pending_ids(), [*(device.id for device, _code, _secret in pairings[1:]), pairing['device_id']])
        # The device pushed out is told what an expired one is, and its code binds nothing.
        self.answer(STATUS, {'device_id': oldest_id, 'secret': secret}, status=404)
        with self.assertRaises(MissingError):
            self._bind(code)
        # The new one pairs as usual.
        self._bind(pairing['code'])
        poll = {'device_id': pairing['device_id'], 'secret': pairing['secret']}
        self.assertEqual(self.answer(STATUS, poll)['state'], 'paired')
        # Binding freed a place, so the next request pushes nobody out.
        self.answer('pairing')
        self.assertTrue(second.exists())

    def test_expired_pending_devices_go_before_any_waiting_one(self):
        pairings = self._fill()
        oldest, newest = pairings[0][0], pairings[-1][0]
        newest.pairing_expires_at = fields.Datetime.now()
        self.answer('pairing')
        self.assertFalse(newest.exists())
        self.assertTrue(oldest.exists())

    def test_a_bound_device_survives_any_number_of_pairings(self):
        unclaimed, secret = self.bound()
        paired, token = self.paired('display')
        for _ in range(2):
            self._fill()
        self.assertEqual(len(self._pending_ids()), MAX_PENDING)
        # An expired binding stays too: the manager sees it in the list and deletes it.
        late, _secret = self.bound()
        late.pairing_expires_at = fields.Datetime.now()
        self.answer('pairing')
        self.assertTrue(late.exists())
        self.assertEqual(self.guest._liwan_device(paired.id, token, 'display'), paired)
        self.assertEqual(self.answer(STATUS, {'device_id': unclaimed.id, 'secret': secret})['state'], 'paired')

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
