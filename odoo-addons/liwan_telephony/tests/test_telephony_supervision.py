# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Live snapshots expose only the authorized company's labels and anonymous durations."""
import json
import time
import urllib.error

from odoo.tests import tagged

from .common import PHONE_USER_PASSWORD, set_feature
from .test_telephony_queue_api import LiwanTelephonyQueueApiCase
from odoo.addons.liwan_telephony.models.feature_registry import QUEUES_FEATURE

PATH = '/api/v1/telephony/supervision'


@tagged('post_install', '-at_install', 'liwan', 'telephony_supervision')
class TestTelephonySupervision(LiwanTelephonyQueueApiCase):
    def answer(self, *, state='ready', measured=None, active=None):
        return {'cell_state': 'ready', 'queues': [{
            'queue_id': self.queue.id, 'state': state,
            'measured_at': time.time() if measured is None else measured,
            'waiting_seconds': [25, 4],
            'active': active if active is not None else [{'extension': self.extension.number, 'seconds': 60}],
        }]}

    def phone(self, answer):
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append((method, url, json.loads(payload))) or answer)
        return sent

    def test_company_scoped_queue_selection_and_label_projection(self):
        _branch, foreign_extension, foreign_queue = self.make_branch()
        sent = self.phone(self.answer(active=[{'extension': self.extension.number, 'seconds': 60},
                                               {'extension': foreign_extension.number, 'seconds': None}]))
        data = self.ok('GET', PATH)
        self.assertEqual(sent[0][0], 'POST')
        self.assertTrue(sent[0][1].endswith('/queues/status'))
        self.assertEqual(sent[0][2], {'database': self.env.cr.dbname, 'queue_ids': [self.queue.id]})
        self.assertEqual(data['total'], 1)
        row = data['items'][0]
        self.assertEqual(row['queue'], {'id': self.queue.id, 'name': self.queue.name})
        self.assertEqual(row['waitingSeconds'], [25, 4])
        self.assertEqual(row['activeCalls'], [{'agent': {'id': self.extension.id, 'name': self.manager.name}, 'connectedSeconds': 60},
                                              {'agent': None, 'connectedSeconds': None}])
        self.assertNotIn(foreign_queue.name, json.dumps(data))
        self.assertEqual(self.api('GET', f'{PATH}?queueId={foreign_queue.id}').status_code, 404)

    def test_unconfigured_or_failed_cell_has_no_inferred_empty_statistics(self):
        data = self.ok('GET', PATH)
        self.assertEqual(data['cellState'], 'unknown')
        self.assertIsNone(data['items'][0]['waitingSeconds'])
        self.set_agent()
        self.patch_agent(lambda *args: (_ for _ in ()).throw(urllib.error.URLError('private-host')))
        data = self.ok('GET', PATH)
        self.assertEqual(data['cellState'], 'unavailable')
        self.assertEqual(data['items'][0]['state'], 'unavailable')
        self.assertNotIn('private-host', json.dumps(data))

    def test_stale_and_malformed_responses_cannot_claim_fresh_counts(self):
        self.phone(self.answer(measured=time.time() - 60))
        self.assertEqual(self.ok('GET', PATH)['items'][0]['state'], 'stale')
        for bad in ({'queues': []}, {'cell_state': 'ready', 'queues': [{**self.answer()['queues'][0], 'queue_id': 999999}]},
                    self.answer(active=[{'extension': self.extension.number, 'seconds': -1}]),
                    self.answer(state=['ready'])):
            with self.subTest(bad=bad):
                self.phone(bad)
                data = self.ok('GET', PATH)
                self.assertEqual(data['items'][0]['state'], 'unavailable')
                self.assertIsNone(data['items'][0]['waitingSeconds'])

    def test_supervision_and_queue_feature_are_rechecked(self):
        self.phone(self.answer())
        self.assertEqual(self.api('GET', PATH).status_code, 200)
        set_feature(self, QUEUES_FEATURE, False)
        self.assertEqual(self.api('GET', PATH).status_code, 403)
        set_feature(self, QUEUES_FEATURE)
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        self.assertEqual(self.api('GET', PATH).status_code, 403)

    def test_pagination_and_empty_company_preserve_real_total(self):
        self.env['liwan.telephony.queue'].create({'name': 'Sales', 'number': '7002'})
        data = self.ok('GET', f'{PATH}?limit=1&offset=1')
        self.assertEqual(data['total'], 2)
        self.assertEqual([row['queue']['name'] for row in data['items']], ['Sales'])
        self.queue.active = False
        self.assertEqual(self.ok('GET', f'{PATH}?queueId={self.queue.id}')['items'], [])
