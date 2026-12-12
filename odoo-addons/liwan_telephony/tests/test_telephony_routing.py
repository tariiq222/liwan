# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import (
    MANAGER_PASSWORD,
    PHONE_USER_PASSWORD,
    LiwanTelephonyCase,
    set_feature,
)
from .test_telephony_calls import assert_refused
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)

PATH = '/api/v1/telephony/my-routing'
DEFAULT = {'doNotDisturb': False, 'ringSeconds': 20, 'dndDestination': None, 'noAnswerDestination': None}


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyRouting(LiwanTelephonyCase):
    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        set_feature(self, QUEUES_FEATURE)
        self.queue = self.env['liwan.telephony.queue'].create({'name': 'Support', 'number': '8000'})
        self.sign_in(self.manager, MANAGER_PASSWORD)

    def test_defaults_full_write_and_real_response_fixture(self):
        response = self.api('GET', PATH)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual({key: result[key] for key in DEFAULT}, DEFAULT)
        self.assertEqual(result['extension']['id'], self.extension.id)
        self.assertEqual(result['extensions'][0]['id'], self.spare_extension.id)
        self.assertEqual(result['queues'][0]['id'], self.queue.id)
        self.assertFalse(result['pending'])
        response = self.api('PATCH', PATH, json={
            **DEFAULT, 'doNotDisturb': True, 'dndDestination': {'type': 'extension', 'id': self.spare_extension.id},
            'noAnswerDestination': {'type': 'queue', 'id': self.queue.id}, 'ringSeconds': 35,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['pending'])
        self.assertEqual(self.extension.agent_status, 'offline')
        self.assertTrue(self.extension.routing_dnd)

    def test_ownership_capability_feature_and_company(self):
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        assert_refused(self, self.api('GET', PATH), 404, 'not_found')
        assert_refused(self, self.api('PATCH', PATH, json=DEFAULT), 404, 'not_found')
        self.spare_extension.user_id = self.phone_user
        response = self.api('PATCH', PATH, json={**DEFAULT, 'doNotDisturb': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(self.extension.routing_dnd)
        self.assertTrue(self.spare_extension.routing_dnd)
        with self.assertRaises(AccessError):
            self.extension.with_user(self.phone_user).write({'routing_dnd': True})
        self.sign_in(self.outsider, 'telephony_outsider_pass_123')
        assert_refused(self, self.api('GET', PATH), 403, 'forbidden')
        self.sign_in(self.manager, MANAGER_PASSWORD)
        set_feature(self, EVENTS_FEATURE, False)
        assert_refused(self, self.api('GET', PATH), 403, 'feature_not_included')

    def test_validation_and_reference_guards(self):
        other_company = self.env['res.company'].create({'name': 'Other routing company'})
        other = self.env['liwan.telephony.extension'].create({'number': '9000', 'company_id': other_company.id})
        for patch in (
            {'ringSeconds': 4}, {'ringSeconds': 61}, {'ringSeconds': True}, {'doNotDisturb': 1},
            {'dndDestination': {'type': 'external', 'id': 1}},
            {'dndDestination': {'type': 'extension', 'id': self.extension.id}},
            {'dndDestination': {'type': 'extension', 'id': other.id}},
            {'noAnswerDestination': {'type': 'queue', 'id': True}},
            {'target': '9000'},
        ):
            assert_refused(self, self.api('PATCH', PATH, json={**DEFAULT, **patch}), 422, 'invalid', next(iter(patch)))
        assert_refused(self, self.api('PATCH', PATH, json={'doNotDisturb': True}), 422, 'invalid', 'dndDestination')
        set_feature(self, QUEUES_FEATURE, False)
        self.assertEqual(self.api('GET', PATH).json()['queues'], [])
        assert_refused(self, self.api('PATCH', PATH, json={
            **DEFAULT, 'dndDestination': {'type': 'queue', 'id': self.queue.id},
        }), 403, 'feature_not_included')
        set_feature(self, QUEUES_FEATURE)
        self.assertEqual(self.api('PATCH', PATH, json={
            **DEFAULT, 'dndDestination': {'type': 'extension', 'id': self.spare_extension.id},
        }).status_code, 200)
        with self.assertRaises(ApiError), self.env.cr.savepoint():
            self.spare_extension.write({'active': False})
        self.spare_extension.user_id = self.manager
        with self.assertRaises(ApiError), self.env.cr.savepoint():
            self.spare_extension.with_user(self.manager)._liwan_set_routing({
                **DEFAULT, 'noAnswerDestination': {'type': 'extension', 'id': self.extension.id},
            })

    def test_sync_revision_ack_retry_and_assignment_reset(self):
        self.set_agent()
        sent = []

        def answer(method, url, payload, headers):
            body = json.loads(payload)
            sent.append((method, url, body))
            return {'synced': True, 'revision': body['revision'] - 1}
        self.patch_agent(answer)
        self.extension.with_user(self.manager)._liwan_set_routing({**DEFAULT, 'doNotDisturb': True})
        first = self.extension.routing_revision
        self.extension._liwan_sync_routing()
        self.assertTrue(self.extension.routing_pending)
        self.patch_agent(lambda method, url, payload, headers: {'synced': True, 'revision': json.loads(payload)['revision']})
        self.extension._liwan_sync_routing()
        self.assertFalse(self.extension.routing_pending)
        self.assertEqual(sent[0][2]['company_id'], self.company.id)
        self.extension.with_user(self.manager)._liwan_set_routing({**DEFAULT, 'doNotDisturb': False})
        self.assertGreater(int(self.extension.routing_revision), int(first))
        self.extension.write({'user_id': self.phone_user.id})
        self.assertFalse(self.extension.routing_dnd)
        self.assertFalse(self.extension.routing_dnd_extension_id)
        self.assertEqual(self.extension.routing_ring_seconds, 20)
        self.assertTrue(self.extension.routing_pending)

    def test_noop_lifecycle_preserves_policy_and_identity_changes_are_guarded(self):
        self.extension.with_user(self.manager)._liwan_set_routing({**DEFAULT, 'doNotDisturb': True})
        revision = self.extension.routing_revision
        self.extension.write({'user_id': self.manager.id, 'active': True, 'number': self.extension.number,
                              'company_id': self.company.id})
        self.assertTrue(self.extension.routing_dnd)
        self.assertEqual(self.extension.routing_revision, revision)
        for values in ({'number': '4000'}, {'company_id': self.env['res.company'].create({'name': 'Move target'}).id}):
            with self.assertRaises(ApiError), self.env.cr.savepoint():
                self.extension.write(values)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.env['liwan.telephony.extension'].with_context(default_routing_dnd=True).create({'number': '4400'})

    def test_withdrawn_queue_target_gets_new_revision_and_ack(self):
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: (
            sent.append(json.loads(payload)) or {'synced': True, 'revision': json.loads(payload)['revision']}
        ))
        self.extension.with_user(self.manager)._liwan_set_routing({
            **DEFAULT, 'dndDestination': {'type': 'queue', 'id': self.queue.id},
        })
        self.extension._liwan_sync_routing()
        revision = self.extension.routing_revision
        set_feature(self, QUEUES_FEATURE, False)
        self.extension._liwan_sync_routing()
        self.assertGreater(int(self.extension.routing_revision), int(revision))
        self.assertIsNone(sent[-1]['dnd_destination'])
        self.assertFalse(self.extension.routing_dnd_queue_id)
        self.assertFalse(self.extension.routing_pending)

    def test_queue_exit_cycle_and_inactive_target(self):
        self.queue.write({'no_answer_type': 'extension', 'no_answer_extension_id': self.extension.id})
        assert_refused(self, self.api('PATCH', PATH, json={
            **DEFAULT, 'noAnswerDestination': {'type': 'queue', 'id': self.queue.id},
        }), 422, 'invalid', 'destination')
        self.spare_extension.active = False
        assert_refused(self, self.api('PATCH', PATH, json={
            **DEFAULT, 'dndDestination': {'type': 'extension', 'id': self.spare_extension.id},
        }), 422, 'invalid', 'dndDestination')

    def test_after_commit_delivery_and_cron_retry(self):
        self.set_agent()
        sent = []
        failing = [True]

        def answer(method, url, payload, headers):
            if url.endswith('/routing'):
                body = json.loads(payload)
                sent.append(body)
                if failing[0]:
                    raise ApiError(503, 'unavailable', 'Temporary test failure')
                return {'synced': True, 'revision': body['revision']}
            return {'ok': True}
        self.patch_agent(answer)
        self.extension.with_user(self.manager)._liwan_set_routing({**DEFAULT, 'doNotDisturb': True})
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        self.extension.invalidate_recordset()
        self.assertTrue(self.extension.routing_pending)
        revision = self.extension.routing_revision
        failing[0] = False
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.env.cr.postcommit.run()
        self.extension.invalidate_recordset()
        self.assertFalse(self.extension.routing_pending)
        self.assertEqual(self.extension.routing_revision, revision)
        self.assertEqual(sent[-1]['revision'], int(revision))
