# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The queue, agent, break reason and queue settings routes: what each answers, who it refuses and why, and what the
phone system is told."""
import urllib.error

from odoo.fields import Command
from odoo.tests import mute_logger, new_test_user, tagged

from .common import (
    LINE_NUMBERS,
    MANAGER_PASSWORD,
    PHONE_USER_PASSWORD,
    set_feature,
)
from .test_telephony_calls import assert_refused
from .test_telephony_queues import LiwanTelephonyQueueCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)

QUEUES = '/api/v1/telephony/queues'
LINES = '/api/v1/telephony/lines'
EXTENSIONS = '/api/v1/telephony/extensions'
AGENTS = '/api/v1/telephony/agents'
OWN_STATUS = '/api/v1/telephony/agent-status'
REASONS = '/api/v1/telephony/break-reasons'
SETTINGS = '/api/v1/telephony/settings'
OPTIONS = '/api/v1/telephony/settings/options'
BRANCH_MANAGER = 'telephony_queue_branch_manager'
BRANCH_PASSWORD = 'telephony_queue_branch_pass_123'
HANGUP = {'type': 'hangup', 'extension': None, 'queue': None, 'announcement': None, 'number': None}
QUEUE_SETTINGS = {
    'queueDefaultStrategy': 'round_robin',
    'queueRingSeconds': 30,
    'queueWrapUpSeconds': 0,
    'queueDefaultMaxWaitingCallers': 7,
    'queueDefaultHoldMusic': 'silence',
    'abandonedThresholdSeconds': 0,
    'agentStatusPolicy': 'supervisor',
    'agentAutoUnavailableMissedCalls': 0,
}


class LiwanTelephonyQueueApiCase(LiwanTelephonyQueueCase):

    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        set_feature(self, QUEUES_FEATURE)
        self.sign_in(self.manager, MANAGER_PASSWORD)

    def record_calls(self, model, method):
        """Replace ``method`` of ``model`` and return the list of what it was called on: a request's test cursor
        drops post-commit hooks, so a route is shown to queue a push by the call it makes."""
        calls = []
        self.patch(
            type(self.env[model]), method,
            lambda records, *args: calls.append(args[0] if args else records.id),
        )
        return calls

    def ok(self, method, path, body=None):
        response = self.api(method, path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def extension_ref(self, extension):
        return {'id': extension.id, 'number': extension.number, 'userName': extension.user_id.name or None}

    def sign_in_branch_manager(self):
        branch = self.env['res.company'].create({'name': 'Queue managers branch'})
        user = new_test_user(
            self.env, login=BRANCH_MANAGER, password=BRANCH_PASSWORD, name='Branch Manager',
            groups='liwan_core.group_employee', company_id=branch.id, company_ids=[Command.set([branch.id])],
        )
        self.env['liwan.access.assignment'].sudo().create({
            'user_id': user.id,
            'role_id': self.env.ref('liwan_telephony.role_telephony_manager').id,
            'company_id': branch.id,
        })
        self.authenticate(BRANCH_MANAGER, BRANCH_PASSWORD)


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyQueueRoutes(LiwanTelephonyQueueApiCase):

    def test_wait_estimate_is_optional_typed_and_requires_only_queues(self):
        self.assertFalse(self.ok('GET', f'{QUEUES}/{self.queue.id}')['waitTimeAnnouncement'])
        self.assertFalse(self.ok('GET', OPTIONS)['defaults']['waitTimeAnnouncement'])
        set_feature(self, 'telephony.ivr', False)
        path = f'{QUEUES}/{self.queue.id}'
        updated = self.ok('PATCH', path, {'waitTimeAnnouncement': True, 'positionAnnouncementSeconds': 15})
        self.assertTrue(updated['waitTimeAnnouncement'])
        self.assertFalse(updated['positionAnnouncement'])
        self.assertEqual(updated['positionAnnouncementSeconds'], 15)
        self.assertTrue(self.queue._liwan_agent_payload()['wait_time_announcement'])
        self.assertTrue(self.ok('PATCH', path, {'name': 'Renamed'})['waitTimeAnnouncement'])
        for bad in (1, 'true', None):
            assert_refused(self, self.api('PATCH', path, json={'waitTimeAnnouncement': bad}), 422, 'invalid', 'waitTimeAnnouncement')
        self.assertFalse(self.ok('PATCH', path, {'waitTimeAnnouncement': False})['waitTimeAnnouncement'])
        set_feature(self, QUEUES_FEATURE, False)
        assert_refused(self, self.api('PATCH', path, json={'waitTimeAnnouncement': True}), 403, 'feature_not_included')

    def test_a_queue_is_listed_created_patched_and_deleted(self):
        pushed = self.record_calls('liwan.telephony.queue', '_liwan_queue_agent_push')
        deleted = self.record_calls('liwan.telephony.queue', '_liwan_queue_agent_delete')
        support = {
            'id': self.queue.id,
            'name': 'Support',
            'number': '7001',
            'companyId': self.company.id,
            'active': True,
            'strategy': 'longest_idle',
            'maxWaitSeconds': 300,
            'noAnswerRetries': 3,
            'maxWaitingCallers': 0,
            'holdMusic': 'default',
            'positionAnnouncement': False,
            'waitTimeAnnouncement': False,
            'positionAnnouncementSeconds': 45,
            'callbackEnabled': False, 'callbackDelaySeconds': 30, 'callbackPromptId': None,
            'recording': 'policy',
            'noAnswerDestination': HANGUP,
            'members': [
                {'extension': self.extension_ref(self.extension), 'position': 1},
                {'extension': self.extension_ref(self.spare_extension), 'position': 2},
            ],
        }
        self.assertEqual(self.ok('GET', QUEUES), {'items': [support], 'total': 1})
        self.assertEqual(self.ok('GET', f'{QUEUES}/{self.queue.id}'), support)

        written = {
            'name': 'Sales',
            'number': '7002',
            'active': True,
            'strategy': 'ring_all',
            'maxWaitSeconds': 60,
            'noAnswerRetries': 0,
            'maxWaitingCallers': 5,
            'holdMusic': 'ringback',
            'positionAnnouncement': True,
            'waitTimeAnnouncement': True,
            'positionAnnouncementSeconds': 30,
            'callbackEnabled': False, 'callbackDelaySeconds': 30, 'callbackPromptId': None,
            'recording': 'never',
        }
        created = self.ok('POST', QUEUES, {
            **written,
            'noAnswerDestination': {'type': 'queue', 'queueId': self.queue.id},
            'members': [{'extensionId': self.spare_extension.id, 'position': 1}],
        })
        self.assertEqual(created, {
            **written,
            'id': created['id'],
            'companyId': self.company.id,
            'noAnswerDestination': {**HANGUP, 'type': 'queue', 'queue': {'id': self.queue.id, 'name': 'Support'}},
            'members': [{'extension': self.extension_ref(self.spare_extension), 'position': 1}],
        })
        self.assertEqual(pushed, [created['id']])

        path = f"{QUEUES}/{created['id']}"
        for write, answer in (
            (
                {'type': 'extension', 'extensionId': self.extension.id},
                {**HANGUP, 'type': 'extension', 'extension': self.extension_ref(self.extension)},
            ),
            (
                {'type': 'announcement', 'announcement': 'closed'},
                {**HANGUP, 'type': 'announcement', 'announcement': 'closed'},
            ),
            (
                {'type': 'external', 'number': '+966500000077'},
                {**HANGUP, 'type': 'external', 'number': '+966500000077'},
            ),
            ({'type': 'hangup'}, HANGUP),
        ):
            with self.subTest(destination=write['type']):
                self.assertEqual(self.ok('PATCH', path, {'noAnswerDestination': write})['noAnswerDestination'], answer)
        patched = self.ok('PATCH', path, {'members': [
            {'extensionId': self.spare_extension.id, 'position': 2},
            {'extensionId': self.extension.id, 'position': 1},
        ]})
        self.assertEqual(
            [member['extension']['number'] for member in patched['members']], ['1001', '1002'],
        )
        self.assertEqual(self.ok('PATCH', path, {'members': []})['members'], [])

        self.assertEqual(self.ok('DELETE', path), {'deleted': True, 'id': created['id']})
        self.assertEqual(deleted, [created['id']])
        assert_refused(self, self.api('GET', path), 404, 'not_found')

    # A number another company's queue holds is refused by the database constraint, which logs the statement.
    @mute_logger('odoo.sql_db')
    def test_a_queue_write_names_the_field_it_refuses(self):
        _branch, branch_extension, branch_queue = self.make_branch()
        member = {'extensionId': self.extension.id, 'position': 1}
        for payload, field in (
            ({'id': 5}, 'id'),
            ({'companyId': self.company.id}, 'companyId'),
            ({'name': ' '}, 'name'),
            ({'name': 'x' * 81}, 'name'),
            ({'number': '70a1'}, 'number'),
            ({'number': '1001'}, 'number'),
            ({'number': '7900'}, 'number'),
            ({'active': 'yes'}, 'active'),
            ({'strategy': 'unknown'}, 'strategy'),
            ({'strategy': ['ring_all']}, 'strategy'),
            ({'holdMusic': 'jazz'}, 'holdMusic'),
            ({'recording': 'always'}, 'recording'),
            ({'maxWaitSeconds': 9}, 'maxWaitSeconds'),
            ({'noAnswerRetries': 21}, 'noAnswerRetries'),
            ({'maxWaitingCallers': 501}, 'maxWaitingCallers'),
            ({'positionAnnouncement': 1}, 'positionAnnouncement'),
            ({'positionAnnouncementSeconds': 301}, 'positionAnnouncementSeconds'),
            ({'members': None}, 'members'),
            ({'members': [{'extensionId': self.extension.id}]}, 'members'),
            ({'members': [member, member]}, 'members'),
            ({'members': [{**member, 'position': 0}]}, 'members'),
            ({'members': [{**member, 'extensionId': branch_extension.id}]}, 'members'),
            ({'noAnswerDestination': None}, 'noAnswerDestination'),
            ({'noAnswerDestination': {'type': 'extension'}}, 'noAnswerDestination'),
            ({'noAnswerDestination': {'type': 'hangup', 'number': '+966500000077'}}, 'noAnswerDestination'),
            ({'noAnswerDestination': {'type': 'external', 'number': '0500000000'}}, 'noAnswerDestination'),
            ({'noAnswerDestination': {'type': 'announcement', 'announcement': 'bye'}}, 'noAnswerDestination'),
            ({'noAnswerDestination': {'type': 'extension', 'extensionId': branch_extension.id}}, 'noAnswerDestination'),
            ({'noAnswerDestination': {'type': 'queue', 'queueId': branch_queue.id}}, 'noAnswerDestination'),
        ):
            with self.subTest(payload=payload):
                assert_refused(
                    self, self.api('POST', QUEUES, json={'name': 'New', 'number': '7100', **payload}),
                    422, 'invalid', field,
                )
                assert_refused(
                    self, self.api('PATCH', f'{QUEUES}/{self.queue.id}', json=payload), 422, 'invalid', field,
                )
        assert_refused(self, self.api('POST', QUEUES, json={'number': '7100'}), 422, 'invalid', 'name')
        assert_refused(self, self.api('POST', QUEUES, json={'name': 'New'}), 422, 'invalid', 'number')
        assert_refused(self, self.api('POST', QUEUES, json={'name': 'Twice', 'number': '7001'}), 422, 'invalid', 'number')
        self.assertEqual((self.queue.name, self.queue.number, len(self.queue.member_ids)), ('Support', '7001', 2))

    def test_a_number_that_would_misroute_a_call_is_refused(self):
        path = f'{QUEUES}/{self.queue.id}'
        # With the plus it is the tenant's own number; without it, no E.164 number at all.
        for number in (LINE_NUMBERS[0], LINE_NUMBERS[0].removeprefix('+')):
            with self.subTest(number=number):
                destination = {'noAnswerDestination': {'type': 'external', 'number': number}}
                assert_refused(self, self.api('PATCH', path, json=destination), 422, 'invalid', 'noAnswerDestination')
                assert_refused(
                    self, self.api('POST', QUEUES, json={'name': 'Loop', 'number': '7100', **destination}),
                    422, 'invalid', 'noAnswerDestination',
                )
        self.ok('PATCH', path, {'noAnswerDestination': {'type': 'external', 'number': '+966500000077'}})
        for number in ('+966500000077', '966500000077'):
            with self.subTest(did=number):
                assert_refused(
                    self, self.api('PATCH', f'{LINES}/{self.line.id}', json={'numbers': [{'number': number}]}),
                    422, 'invalid', 'numbers',
                )
        self.assertEqual(self.line.number_ids.mapped('number'), list(LINE_NUMBERS))
        assert_refused(self, self.api('POST', QUEUES, json={'name': 'Police', 'number': '999'}), 422, 'invalid', 'number')
        assert_refused(self, self.api('PATCH', path, json={'number': '112'}), 422, 'invalid', 'number')
        assert_refused(self, self.api('POST', EXTENSIONS, json={'number': '911'}), 422, 'invalid', 'number')

    def test_a_no_answer_destination_never_closes_a_cycle_of_queues(self):
        def overflow(queue_id, target_id):
            return self.api(
                'PATCH', f'{QUEUES}/{queue_id}',
                json={'noAnswerDestination': {'type': 'queue', 'queueId': target_id}},
            )

        first = self.queue.id
        second = self.ok('POST', QUEUES, {'name': 'Second', 'number': '7002'})['id']
        third = self.ok('POST', QUEUES, {'name': 'Third', 'number': '7003'})['id']
        assert_refused(self, overflow(first, first), 422, 'invalid', 'noAnswerDestination')
        self.assertEqual(overflow(second, first).status_code, 200)
        assert_refused(self, overflow(first, second), 422, 'invalid', 'noAnswerDestination')
        self.assertEqual(overflow(third, second).status_code, 200)
        assert_refused(self, overflow(first, third), 422, 'invalid', 'noAnswerDestination')
        self.assertEqual(self.queue.no_answer_type, 'hangup')
        # An archived queue is still part of the chain, and the model holds the rule for every writer.
        self.env['liwan.telephony.queue'].browse(second).active = False
        with self.assertRaises(ApiError) as caught:
            self.queue.write({'no_answer_type': 'queue', 'no_answer_queue_id': third})
        self.assertEqual(caught.exception.status, 422)

    def test_a_targeted_queue_is_not_deleted(self):
        deleted = self.record_calls('liwan.telephony.queue', '_liwan_queue_agent_delete')
        path = f'{QUEUES}/{self.queue.id}'
        routed = self.ok('PATCH', f'{LINES}/{self.line.id}', {'numbers': [
            {'number': LINE_NUMBERS[0], 'destination': {'type': 'queue', 'queueId': self.queue.id}},
        ]})
        self.assertEqual(routed['numbers'], [{
            'number': LINE_NUMBERS[0],
            'followBusinessHours': False,
            'destination': {**HANGUP, 'type': 'queue', 'queue': {'id': self.queue.id, 'name': 'Support'}},
        }])
        assert_refused(self, self.api('DELETE', path), 422, 'invalid')
        self.ok('PATCH', f'{LINES}/{self.line.id}', {'numbers': []})
        other = self.ok('POST', QUEUES, {
            'name': 'Overflow', 'number': '7002',
            'noAnswerDestination': {'type': 'queue', 'queueId': self.queue.id},
        })
        self.ok('PATCH', f"{QUEUES}/{other['id']}", {'active': False})
        assert_refused(self, self.api('DELETE', path), 422, 'invalid')
        self.assertEqual(deleted, [])
        self.ok('DELETE', f"{QUEUES}/{other['id']}")
        self.ok('DELETE', path)
        self.assertFalse(self.queue.exists())

    def test_an_extension_resends_its_queues_and_a_queue_resends_its_lines(self):
        self.line.number_ids[1].write({'destination_type': 'queue', 'queue_id': self.queue.id})
        self.env['liwan.telephony.queue'].create({'name': 'Unrelated', 'number': '7002'})
        queues = self.record_calls('liwan.telephony.queue', '_liwan_queue_agent_push')
        lines = self.record_calls('liwan.telephony.line', '_liwan_queue_agent_push')
        self.set_agent()
        self.patch_agent(lambda method, url, payload, headers: {'ok': True})
        for active in (False, True):
            with self.subTest(extension_active=active):
                queues.clear()
                self.ok('PATCH', f'{EXTENSIONS}/{self.spare_extension.id}', {'active': active})
                self.assertEqual(queues, [self.queue.id])
        self.assertEqual(lines, [])
        self.ok('PATCH', f'{QUEUES}/{self.queue.id}', {'name': 'Renamed'})
        self.assertEqual(lines, [])
        for active in (False, True):
            with self.subTest(queue_active=active):
                lines.clear()
                self.ok('PATCH', f'{QUEUES}/{self.queue.id}', {'active': active})
                self.assertEqual(lines, [self.line.id])

    def test_without_the_queues_feature_every_queue_agent_and_reason_route_is_closed(self):
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Lunch'})
        set_feature(self, QUEUES_FEATURE, False)
        for method, path, body in (
            ('GET', QUEUES, None),
            ('GET', f'{QUEUES}/{self.queue.id}', None),
            ('POST', QUEUES, {'name': 'New', 'number': '7100'}),
            ('PATCH', f'{QUEUES}/{self.queue.id}', {'name': 'Taken'}),
            ('DELETE', f'{QUEUES}/{self.queue.id}', None),
            ('GET', REASONS, None),
            ('POST', REASONS, {'name': 'Prayer'}),
            ('PATCH', f'{REASONS}/{reason.id}', {'name': 'Taken'}),
            ('DELETE', f'{REASONS}/{reason.id}', None),
            ('GET', OWN_STATUS, None),
            ('PUT', OWN_STATUS, {'status': 'available'}),
            ('GET', AGENTS, None),
            ('PUT', f'{AGENTS}/{self.extension.id}/status', {'status': 'available'}),
            ('PATCH', f'{LINES}/{self.line.id}', {'numbers': [
                {'number': LINE_NUMBERS[0], 'destination': {'type': 'queue', 'queueId': self.queue.id}},
            ]}),
            *[('PATCH', SETTINGS, {key: value}) for key, value in QUEUE_SETTINGS.items()],
        ):
            with self.subTest(method=method, path=path, body=body):
                response = self.api(method, path, json=body)
                self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual((self.queue.name, reason.name, self.extension.agent_status), ('Support', 'Lunch', 'offline'))
        self.assertEqual(self.settings.queue_ring_seconds, 20)
        # What is not about queues stays open.
        self.ok('PATCH', f'{LINES}/{self.line.id}', {'numbers': [
            {'number': LINE_NUMBERS[0], 'destination': {'type': 'extension', 'extensionId': self.extension.id}},
        ]})
        self.ok('PATCH', SETTINGS, {'recordingRetentionDays': 30})
        self.ok('GET', OPTIONS)

    def test_a_phone_user_reads_queues_and_writes_none(self):
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Lunch'})
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        self.assertEqual(self.ok('GET', QUEUES)['total'], 1)
        self.assertEqual(self.ok('GET', REASONS)['total'], 1)
        for method, path, body in (
            ('POST', QUEUES, {'name': 'New', 'number': '7100'}),
            ('PATCH', f'{QUEUES}/{self.queue.id}', {'name': 'Taken'}),
            ('DELETE', f'{QUEUES}/{self.queue.id}', None),
            ('POST', REASONS, {'name': 'Prayer'}),
            ('PATCH', f'{REASONS}/{reason.id}', {'name': 'Taken'}),
            ('DELETE', f'{REASONS}/{reason.id}', None),
            ('GET', AGENTS, None),
            ('PUT', f'{AGENTS}/{self.spare_extension.id}/status', {'status': 'available'}),
        ):
            with self.subTest(method=method, path=path):
                assert_refused(self, self.api(method, path, json=body), 403, 'forbidden')
        self.assertEqual((self.queue.name, reason.name), ('Support', 'Lunch'))

    def test_another_companys_queue_and_agent_answer_like_missing_ones(self):
        _branch, branch_extension, branch_queue = self.make_branch()
        path = f'{QUEUES}/{branch_queue.id}'
        for method, body in (('GET', None), ('PATCH', {'name': 'Taken'}), ('DELETE', None)):
            with self.subTest(method=method):
                assert_refused(self, self.api(method, path, json=body), 404, 'not_found')
        assert_refused(
            self, self.api('PUT', f'{AGENTS}/{branch_extension.id}/status', json={'status': 'available'}),
            404, 'not_found',
        )
        assert_refused(self, self.api('PATCH', f'{LINES}/{self.line.id}', json={'numbers': [
            {'number': LINE_NUMBERS[0], 'destination': {'type': 'queue', 'queueId': branch_queue.id}},
        ]}), 422, 'invalid', 'numbers')
        self.assertEqual([item['id'] for item in self.ok('GET', QUEUES)['items']], [self.queue.id])
        self.assertEqual(
            [item['extension']['number'] for item in self.ok('GET', AGENTS)['items']], ['1001', '1002'],
        )
        self.assertEqual((branch_queue.name, branch_extension.agent_status), ('Branch', 'offline'))


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyAgentRoutes(LiwanTelephonyQueueApiCase):

    def test_an_agent_reads_and_changes_their_own_status(self):
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Lunch'})
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        agent = self.ok('GET', OWN_STATUS)
        # A status that never changed still has a date.
        self.assertTrue(agent['statusChangedAt'])
        self.assertEqual(agent, {
            'extension': self.extension_ref(self.spare_extension),
            'user': {'id': self.phone_user.id, 'name': self.phone_user.name},
            'status': 'offline',
            'breakReason': None,
            'statusChangedAt': agent['statusChangedAt'],
            'autoReason': None,
            'deviceRegistered': None,
            'queues': [{'id': self.queue.id, 'name': 'Support'}],
        })
        paused = self.ok('PUT', OWN_STATUS, {'status': 'break', 'breakReasonId': reason.id})
        self.assertEqual((paused['status'], paused['breakReason']), ('break', {'id': reason.id, 'name': 'Lunch'}))
        back = self.ok('PUT', OWN_STATUS, {'status': 'available'})
        self.assertEqual((back['status'], back['breakReason']), ('available', None))
        for payload, field in (
            ({}, 'status'),
            ({'status': 'busy'}, 'status'),
            ({'status': 'available', 'breakReasonId': reason.id}, 'breakReasonId'),
            ({'status': 'break', 'breakReasonId': 999999999}, 'breakReasonId'),
            ({'status': 'break', 'breakReasonId': None}, 'breakReasonId'),
            ({'status': 'break', 'extensionId': self.extension.id}, 'extensionId'),
        ):
            with self.subTest(payload=payload):
                assert_refused(self, self.api('PUT', OWN_STATUS, json=payload), 422, 'invalid', field)
        reason.active = False
        assert_refused(
            self, self.api('PUT', OWN_STATUS, json={'status': 'break', 'breakReasonId': reason.id}),
            422, 'invalid', 'breakReasonId',
        )
        self.spare_extension.user_id = False
        self.assertIsNone(self.ok('GET', OWN_STATUS))
        assert_refused(self, self.api('PUT', OWN_STATUS, json={'status': 'offline'}), 404, 'not_found')

    def test_the_status_policy_decides_which_route_changes_a_status(self):
        for policy, agent_status, supervisor_status in (
            ('both', 200, 200), ('agent', 200, 403), ('supervisor', 403, 200),
        ):
            self.settings.agent_status_policy = policy
            for user, password, path, expected in (
                (self.phone_user, PHONE_USER_PASSWORD, OWN_STATUS, agent_status),
                (self.manager, MANAGER_PASSWORD, f'{AGENTS}/{self.spare_extension.id}/status', supervisor_status),
            ):
                with self.subTest(policy=policy, user=user.login):
                    self.spare_extension.agent_status = 'offline'
                    self.sign_in(user, password)
                    response = self.api('PUT', path, json={'status': 'available'})
                    self.assertEqual(response.status_code, expected, response.text)
                    self.assertEqual(self.spare_extension.agent_status, 'available' if expected == 200 else 'offline')

    def test_device_registration_is_unknown_when_the_phone_system_cannot_say(self):
        def registrations():
            return [item['deviceRegistered'] for item in self.ok('GET', AGENTS)['items']]

        self.assertEqual(registrations(), [None, None])
        self.set_agent()
        self.patch_agent(lambda method, url, payload, headers: {'agents': [
            {'extension': '1001', 'device_registered': True, 'engine_state': None},
        ]})
        self.assertEqual(registrations(), [True, None])
        self.patch_agent(lambda method, url, payload, headers: {'agents': [
            {'extension': '1001', 'device_registered': False, 'engine_state': None},
            {'extension': '1002', 'device_registered': True, 'engine_state': None},
        ]})
        self.assertEqual(registrations(), [False, True])

        def unreachable(method, url, payload, headers):
            raise urllib.error.HTTPError(url, 502, 'Bad Gateway', {}, None)

        self.patch_agent(unreachable)
        self.assertEqual(registrations(), [None, None])

    def test_break_reasons_are_created_changed_and_removed(self):
        created = self.ok('POST', REASONS, {'name': ' Prayer ', 'sequence': 20})
        self.assertEqual(created, {'id': created['id'], 'name': 'Prayer', 'active': True, 'sequence': 20})
        path = f"{REASONS}/{created['id']}"
        changed = self.ok('PATCH', path, {'active': False, 'sequence': 5})
        self.assertEqual(changed, {**created, 'active': False, 'sequence': 5})
        self.assertEqual(self.ok('GET', REASONS), {'items': [changed], 'total': 1})
        for payload, field in (
            ({'name': ' '}, 'name'),
            ({'name': 'x' * 61}, 'name'),
            ({'active': 1}, 'active'),
            ({'sequence': '1'}, 'sequence'),
            ({'sequence': 2**31}, 'sequence'),
            ({'id': 9}, 'id'),
        ):
            with self.subTest(payload=payload):
                assert_refused(self, self.api('PATCH', path, json=payload), 422, 'invalid', field)
        assert_refused(self, self.api('POST', REASONS, json={}), 422, 'invalid', 'name')
        self.assertEqual(self.ok('DELETE', path), {'deleted': True, 'id': created['id']})
        assert_refused(self, self.api('PATCH', path, json={'name': 'Gone'}), 404, 'not_found')

    def test_only_the_root_companys_manager_writes_the_break_reasons(self):
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Lunch'})
        self.sign_in_branch_manager()
        self.assertEqual(self.ok('GET', REASONS)['total'], 1)
        for method, path, body in (
            ('POST', REASONS, {'name': 'Prayer'}),
            ('PATCH', f'{REASONS}/{reason.id}', {'name': 'Taken'}),
            ('DELETE', f'{REASONS}/{reason.id}', None),
        ):
            with self.subTest(method=method):
                assert_refused(self, self.api(method, path, json=body), 403, 'forbidden')
        self.assertEqual(self.env['liwan.telephony.break.reason'].search([]), reason)


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyQueueSettingsRoutes(LiwanTelephonyQueueApiCase):

    def test_the_queue_settings_round_trip_and_are_pushed(self):
        pushed = self.record_calls('liwan.telephony.settings', '_liwan_queue_agent_config_push')
        saved = self.ok('PATCH', SETTINGS, QUEUE_SETTINGS)
        self.assertEqual({key: saved[key] for key in QUEUE_SETTINGS}, QUEUE_SETTINGS)
        self.assertEqual(self.ok('GET', SETTINGS), saved)
        self.assertEqual(pushed, [self.settings.id])
        self.ok('PATCH', SETTINGS, {'recordingRetentionDays': 30})
        self.assertEqual(pushed, [self.settings.id])
        for payload, field in (
            ({'queueDefaultStrategy': 'unknown'}, 'queueDefaultStrategy'),
            ({'queueDefaultHoldMusic': None}, 'queueDefaultHoldMusic'),
            ({'agentStatusPolicy': 'nobody'}, 'agentStatusPolicy'),
            ({'queueRingSeconds': 4}, 'queueRingSeconds'),
            ({'queueWrapUpSeconds': 601}, 'queueWrapUpSeconds'),
            ({'queueDefaultMaxWaitingCallers': -1}, 'queueDefaultMaxWaitingCallers'),
            ({'abandonedThresholdSeconds': 121}, 'abandonedThresholdSeconds'),
            ({'agentAutoUnavailableMissedCalls': True}, 'agentAutoUnavailableMissedCalls'),
        ):
            with self.subTest(payload=payload):
                assert_refused(self, self.api('PATCH', SETTINGS, json=payload), 422, 'invalid', field)

    def test_every_strategy_round_trips_in_the_queue_and_company_default(self):
        for strategy in ('ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls'):
            with self.subTest(strategy=strategy):
                saved = self.ok('PATCH', SETTINGS, {'queueDefaultStrategy': strategy})
                self.assertEqual(saved['queueDefaultStrategy'], strategy)
                self.assertEqual(self.ok('GET', SETTINGS)['queueDefaultStrategy'], strategy)
                queue = self.ok('PATCH', f'{QUEUES}/{self.queue.id}', {'strategy': strategy})
                self.assertEqual(queue['strategy'], strategy)
                self.assertEqual(self.ok('GET', f'{QUEUES}/{self.queue.id}')['strategy'], strategy)

    def test_the_options_name_the_choices_defaults_and_bounds(self):
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        options = self.ok('GET', OPTIONS)
        self.assertEqual(set(options), {'enums', 'defaults', 'ranges'})
        self.assertEqual(options['enums'], {
            'strategy': ['ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls'],
            'holdMusic': ['default', 'ringback', 'silence'],
            'agentStatusPolicy': ['agent', 'supervisor', 'both'],
            'recording': ['policy', 'never'],
            'destinationType': ['extension', 'queue', 'announcement', 'external', 'hangup'],
            'announcement': ['unavailable', 'try_later', 'closed'],
            'reportHandleTimeMode': ['talk', 'talk_plus_wrap_up'],
            'reportExportPolicy': ['manager', 'supervisor'],
            'monitorAgentNotice': ['none', 'indicator'],
        })
        self.assertEqual(
            (options['defaults']['maxWaitSeconds'], options['defaults']['agentStatusPolicy']), (300, 'both'),
        )
        self.assertEqual(
            (options['ranges']['maxWaitSeconds'], options['ranges']['queueRingSeconds']), ([10, 7200], [5, 120]),
        )
