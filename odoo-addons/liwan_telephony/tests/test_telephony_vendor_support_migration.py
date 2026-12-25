# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
import json
from pathlib import Path

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import AGENT_URL, MANAGER_PASSWORD, LiwanTelephonyCase, set_feature
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_routing import (
    DEFAULTS,
    MARKER,
    POLICY_FIELDS,
)

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.15.0' / 'post-vendor-support-records.py'
PREVIOUS = '19.0.1.14.0'
SUPPORT_PASSWORD = 'telephony_support_pass_123'
TELEPHONY = '/api/v1/telephony'
PERIOD = '?from=2026-11-25&to=2026-11-25'
OLD_REVISION = '1764000000000000'


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyVendorSupportMigration(LiwanTelephonyCase):
    """The 19.0.1.15.0 migration: a phone or a call that named vendor support names nobody, and the rest is kept."""

    def setUp(self):
        super().setUp()
        for key in (EVENTS_FEATURE, QUEUES_FEATURE):
            set_feature(self, key)
        self.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        self.support = new_test_user(
            self.env, login='telephony_support_old', password=SUPPORT_PASSWORD, name='Old phone support',
            groups='liwan_core.group_vendor_support', company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        Extension = self.env['liwan.telephony.extension']
        self.phone = Extension.create({'number': '1010', 'user_id': self.support.id})
        self.plain_phone = Extension.create({'number': '1011', 'user_id': self.support.id})
        self.archived_phone = Extension.create({'number': '1012', 'user_id': self.support.id, 'active': False})
        with marked(self.env, {MARKER: self.phone.ids}):
            self.phone.write({
                'routing_dnd': True, 'routing_ring_seconds': 40, 'routing_dnd_extension_id': self.spare_extension.id,
                'routing_revision': OLD_REVISION, 'routing_pending': False,
            })
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Lunch'})
        self.phone.write({'agent_status': 'break', 'break_reason_id': reason.id})
        self.plain_phone.agent_status = 'available'
        self.extension.agent_status = 'available'
        self.queue = self.env['liwan.telephony.queue'].create({
            'name': 'Front desk', 'number': '7101', 'member_ids': [
                Command.create({'extension_id': self.phone.id, 'position': 1}),
                Command.create({'extension_id': self.extension.id, 'position': 2}),
            ],
        })
        self.old_call = self.env['liwan.telephony.call'].create({
            'linkedid': '1764049999.2', 'direction': 'in', 'state': 'ended', 'queue_id': self.queue.id,
            'remote_number': self.call.remote_number, 'extension_number': self.phone.number,
            'extension_id': self.phone.id, 'user_id': self.support.id, 'started_at': '2026-11-25 09:00:00',
            'answered_at': '2026-11-25 09:00:05', 'ended_at': '2026-11-25 09:02:00', 'wait_seconds': 5,
        })
        self.env.flush_all()

    @property
    def phones(self):
        return self.phone | self.plain_phone | self.archived_phone

    def migrate(self, version=PREVIOUS):
        spec = importlib.util.spec_from_file_location('post_vendor_support_records', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, version)
        self.env.flush_all()
        self.env.invalidate_all()

    def record_agent(self):
        """Name a phone system and return the list its requests are appended to."""
        self.set_agent()
        sent = []

        def answer(method, url, payload, _headers):
            body = json.loads(payload) if payload else {}
            sent.append((method, url.removeprefix(AGENT_URL), body))
            return {'synced': True, 'revision': body['revision']} if url.endswith('/routing') else {'ok': True}

        self.patch_agent(answer)
        return sent

    def resync_triggers(self):
        return self.env['ir.cron.trigger'].search([
            ('cron_id', '=', self.env.ref('liwan_telephony.ir_cron_liwan_telephony_queue_resync').id),
        ])

    def state(self):
        """Everything the script writes, beside what it must leave alone."""
        extensions = self.phones | self.extension | self.spare_extension
        names = ['user_id', 'active', 'agent_status', 'break_reason_id', 'agent_status_changed_at', 'routing_revision',
                 'routing_pending', *sorted(POLICY_FIELDS)]
        return (
            [[extension[name] for name in names] for extension in extensions],
            [(call.user_id, call.extension_id, call.remote_number) for call in (self.old_call, self.call)],
            self.queue.member_ids.extension_id, self.resync_triggers(),
        )

    def test_the_migration_frees_the_extensions_of_support(self):
        self.record_agent()
        self.sign_in(self.support, SUPPORT_PASSWORD)
        self.assertEqual(self.api('GET', f'{TELEPHONY}/agent-status').json()['extension']['id'], self.phone.id)
        self.migrate()
        self.assertFalse(self.phones.user_id)
        self.assertEqual(self.phones.mapped('active'), [True, True, False])
        self.assertEqual(set(self.phones.mapped('agent_status')), {'offline'})
        self.assertFalse(self.phones.break_reason_id)
        self.assertEqual({name: self.phone[name] or False for name in ('routing_dnd', 'routing_ring_seconds')},
                         {name: DEFAULTS[name] for name in ('routing_dnd', 'routing_ring_seconds')})
        self.assertFalse(self.phone.routing_dnd_extension_id)
        # An employee's phone keeps its person and status.
        self.assertEqual((self.extension.user_id, self.extension.agent_status), (self.manager, 'available'))

        session = self.api('POST', f'{TELEPHONY}/session')
        self.assertEqual((session.status_code, session.json()['code']), (404, 'not_found'), session.text)
        for path, method, body in (
            ('agent-status', 'PUT', {'status': 'available'}),
            ('my-routing', 'PATCH', {'doNotDisturb': True, 'ringSeconds': 20, 'dndDestination': None, 'noAnswerDestination': None}),
        ):
            with self.subTest(path=path):
                read = self.api('GET', f'{TELEPHONY}/{path}')
                self.assertEqual((read.status_code, read.json()), (200, None), read.text)
                written = self.api(method, f'{TELEPHONY}/{path}', body)
                self.assertEqual((written.status_code, written.json()['code']), (404, 'not_found'), written.text)

        revived = self.api('PATCH', f'{TELEPHONY}/extensions/{self.archived_phone.id}', {'active': True})
        self.assertEqual((revived.status_code, revived.json()['user']), (200, None), revived.text)
        self.sign_in(self.manager, MANAGER_PASSWORD)
        people = {row['extension']['id']: row['user'] for row in self.api('GET', f'{TELEPHONY}/agents').json()['items']}
        self.assertEqual([people[phone.id] for phone in self.phones], [None, None, None])
        self.assertEqual(people[self.extension.id]['id'], self.manager.id)
        # The membership stays, and it is a phone without a person beside the employee's own.
        self.assertEqual(self.queue.member_ids.extension_id, self.phone | self.extension)
        self.assertEqual(self.queue.member_ids.extension_id.user_id, self.manager)

    def test_the_phone_system_learns_the_new_state_from_the_resync(self):
        """The upgrade asks the phone system nothing; the scheduled action it wakes sends the phones as they now are."""
        sent = self.record_agent()
        before = self.resync_triggers()
        self.migrate()
        self.env.cr.postcommit.run()
        self.assertEqual(sent, [])
        self.assertEqual(len(self.resync_triggers() - before), 1)
        self.assertTrue(self.phone.routing_pending)
        self.assertGreater(int(self.phone.routing_revision), int(OLD_REVISION))
        self.assertEqual((self.plain_phone.routing_revision, self.plain_phone.routing_pending), ('0', False))

        self.phone._liwan_sync_routing()
        self.assertFalse(self.phone.routing_pending)
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.env.cr.postcommit.run()
        bodies = {path: body for _method, path, body in sent}
        database = self.env.cr.dbname
        self.assertEqual(bodies['/extensions/1010/routing'], {
            'database': database, 'company_id': self.company.id, 'revision': int(self.phone.routing_revision),
            'do_not_disturb': False, 'ring_seconds': 20, 'dnd_destination': None, 'no_answer_destination': None,
        })
        for number in ('1010', '1011'):
            self.assertEqual(bodies[f'/agents/{number}/status'], {'database': database, 'status': 'offline'})
        self.assertEqual(bodies['/agents/1001/status']['status'], 'available')

    def test_the_migration_leaves_no_call_with_support(self):
        self.sign_in(self.manager, MANAGER_PASSWORD)
        report = self.api('GET', f'{TELEPHONY}/queue-report{PERIOD}').json()
        self.assertEqual([row['agent']['id'] for row in report['byAgent']], [self.support.id])
        self.migrate()
        self.assertFalse(self.old_call.user_id)
        self.assertEqual((self.old_call.extension_id, self.old_call.extension_number), (self.phone, '1010'))
        self.assertEqual(self.old_call.remote_number, self.call.remote_number)
        self.assertEqual(self.call.user_id, self.manager)
        report = self.api('GET', f'{TELEPHONY}/queue-report{PERIOD}').json()
        self.assertEqual([row['agent'] for row in report['byAgent']], [None])

    def test_a_second_run_changes_nothing(self):
        self.migrate()
        first = self.state()
        self.migrate()
        self.assertEqual(self.state(), first)

    def test_a_fresh_install_migrates_nothing(self):
        before = self.state()
        self.migrate(version=None)
        self.assertEqual(self.state(), before)
