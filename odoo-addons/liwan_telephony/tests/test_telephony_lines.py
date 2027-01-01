# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The lines and extensions of the settings page (design sections 5, 8): what a write accepts and what it refuses."""
import json
import urllib.error

from odoo import SUPERUSER_ID, api
from odoo.exceptions import ValidationError
from odoo.fields import Command
from odoo.tests import mute_logger, new_test_user, tagged

from .common import (
    AGENT_KEY,
    AGENT_URL,
    LINE_NUMBERS,
    LINE_SHAPE,
    LINE_WRITE_SHAPE,
    MANAGER_PASSWORD,
    PHONE_USER_PASSWORD,
    LiwanTelephonyCase,
    set_feature,
)
from .test_telephony_calls import assert_refused
from odoo.addons.liwan_telephony.models.agent_client import (
    DATABASE_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    _liwan_sign_reverse,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    EXTENSIONS_LIMIT,
    IVR_FEATURE,
)

LINES = '/api/v1/telephony/lines'
HOST_INFO = '/api/v1/telephony/lines/host-info'
EXTENSIONS = '/api/v1/telephony/extensions'
NEW_LINE = {'name': 'GSM gateway', 'kind': 'mobile_gateway'}
NEW_TRUNK = {'name': 'STC trunk', 'kind': 'sip_trunk', 'authMethod': 'credentials', 'providerHost': 'sip.stc.test'}
LINE_CONTROLLER_LOGGER = 'odoo.addons.liwan_telephony.controllers.telephony_lines'
AGENT_LOGGER = 'odoo.addons.liwan_telephony.models.agent_client'


def to_extension(extension_id):
    """The write form of a destination that is an extension."""
    return {'type': 'extension', 'extensionId': extension_id}


def extension_destination(extension, user_name):
    """The wire form of a destination that is ``extension``."""
    return {
        'type': 'extension',
        'extension': {'id': extension.id, 'number': extension.number, 'userName': user_name},
        'queue': None,
        'announcement': None,
        'number': None,
    }


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyLines(LiwanTelephonyCase):

    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        self.sign_in(self.manager, MANAGER_PASSWORD)

    def test_the_list_and_detail_are_the_target_shape(self):
        listed = self.api('GET', LINES).json()
        self.assertEqual(set(listed), {'items', 'total'})
        self.assertEqual(listed['total'], 1)
        expected = {
            'id': self.line.id,
            'name': 'Main trunk',
            'kind': 'sip_trunk',
            'mode': 'a',
            'authMethod': 'credentials',
            'providerHost': 'sip.provider.test',
            'providerPort': 5060,
            'authUsername': None,
            'numbers': [
                {
                    'number': LINE_NUMBERS[0],
                    'followBusinessHours': False,
                    'destination': extension_destination(self.extension, self.manager.name),
                },
                {
                    'number': LINE_NUMBERS[1],
                    'followBusinessHours': False,
                    'destination': None,
                },
            ],
            'remoteExtensionRanges': [],
            'outboundFormat': None,
            'callerId': None,
            'maxConcurrent': 1,
            'state': 'untested',
            'stateDetail': None,
            'lastTestedAt': None,
            'isDefaultOutbound': False,
        }
        self.assertEqual(listed['items'][0], expected)
        self.assertEqual(set(listed['items'][0]), LINE_SHAPE)
        detail = self.api('GET', f'{LINES}/{self.line.id}')
        self.assertEqual((detail.status_code, detail.json()), (200, expected))
        assert_refused(self, self.api('GET', f'{LINES}/999999999'), 404, 'not_found')

    def test_a_line_lists_its_remote_ranges_in_order(self):
        self.env['liwan.telephony.line.remote.range'].create([
            {'line_id': self.line.id, 'first': '222', 'last': '222'},
            {'line_id': self.line.id, 'first': '101', 'last': '154'},
        ])
        detail = self.api('GET', f'{LINES}/{self.line.id}').json()
        self.assertEqual(detail['remoteExtensionRanges'], [
            {'first': '101', 'last': '154'}, {'first': '222', 'last': '222'},
        ])

    def test_a_line_is_created_with_routed_numbers_and_patched(self):
        created = self.api('POST', LINES, json={
            **NEW_LINE,
            'providerHost': '10.0.0.8',
            'providerPort': 5061,
            'authUsername': '  gw_office  ',
            'numbers': [
                {'number': '+966500000003', 'followBusinessHours': False, 'destination': to_extension(self.extension.id)},
                {'number': '+966500000004'},
            ],
            'outboundFormat': '9665',
            'callerId': LINE_NUMBERS[0],
            'maxConcurrent': 5,
            'isDefaultOutbound': False,
        })
        self.assertEqual(created.status_code, 200, created.text)
        line = created.json()
        self.assertEqual(set(line), LINE_WRITE_SHAPE)
        self.assertIsNone(line['provisioning'])
        self.assertEqual(
            (line['kind'], line['mode'], line['providerPort'], line['authUsername']),
            ('mobile_gateway', 'b', 5061, 'gw_office'),
        )
        self.assertEqual(line['numbers'], [
            {'number': '+966500000003', 'followBusinessHours': False, 'destination': extension_destination(self.extension, self.manager.name)},
            {'number': '+966500000004', 'followBusinessHours': False, 'destination': None},
        ])
        self.assertEqual(
            (line['outboundFormat'], line['callerId'], line['maxConcurrent']),
            ('9665', LINE_NUMBERS[0], 5),
        )
        self.assertEqual(
            (line['state'], line['stateDetail'], line['lastTestedAt'], line['isDefaultOutbound']),
            ('untested', None, None, False),
        )
        self.assertEqual(self.api('GET', LINES).json()['total'], 2)

        patched = self.api('PATCH', f"{LINES}/{line['id']}", json={
            'name': 'Site gateway',
            'numbers': [{'number': '+966500000009', 'followBusinessHours': False, 'destination': to_extension(self.spare_extension.id)}],
            'providerHost': None,
            'authUsername': '',
            'outboundFormat': '',
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        body = patched.json()
        self.assertEqual(set(body), LINE_WRITE_SHAPE)
        self.assertIsNone(body['provisioning'])
        self.assertEqual(body['name'], 'Site gateway')
        self.assertEqual(body['numbers'], [
            {'number': '+966500000009', 'followBusinessHours': False, 'destination': extension_destination(self.spare_extension, None)},
        ])
        self.assertEqual((body['providerHost'], body['authUsername'], body['outboundFormat']), (None, None, None))

        unchanged = self.api('PATCH', f"{LINES}/{line['id']}", json={})
        self.assertEqual((unchanged.status_code, unchanged.json()['kind']), (200, 'mobile_gateway'))

    def test_an_unknown_key_a_wrong_type_and_an_out_of_range_value_answer_422(self):
        branch = self.env['res.company'].create({'name': 'Foreign ext branch', 'parent_id': self.company.id})
        foreign_ext = self.env['liwan.telephony.extension'].create({'number': '2999', 'company_id': branch.id})
        for payload, field in (
            ({'password': 'x'}, 'password'),
            ({'mode': 'b'}, 'mode'),
            ({'state': 'connected'}, 'state'),
            ({'kind': 'existing_pbx'}, 'kind'),
            ({'kind': None}, 'kind'),
            ({'authMethod': 'token'}, 'authMethod'),
            ({'name': '   '}, 'name'),
            ({'name': 'x' * 121}, 'name'),
            ({'name': 5}, 'name'),
            ({'providerHost': 'sip provider'}, 'providerHost'),
            ({'providerHost': 'x' * 254}, 'providerHost'),
            ({'providerHost': 7}, 'providerHost'),
            ({'providerPort': 0}, 'providerPort'),
            ({'providerPort': 65536}, 'providerPort'),
            ({'providerPort': '5060'}, 'providerPort'),
            ({'providerPort': True}, 'providerPort'),
            ({'authUsername': 'has space'}, 'authUsername'),
            ({'authUsername': 'bad\nuser'}, 'authUsername'),
            ({'authUsername': 'user;semi'}, 'authUsername'),
            ({'authUsername': "user'quote"}, 'authUsername'),
            ({'authUsername': 'user"dquote'}, 'authUsername'),
            ({'authUsername': 'user@host'}, 'authUsername'),
            ({'authUsername': 'user:port'}, 'authUsername'),
            ({'authUsername': 'user/slash'}, 'authUsername'),
            ({'authUsername': 'x' * 81}, 'authUsername'),
            ({'authUsername': 123}, 'authUsername'),
            ({'numbers': '+966500000001'}, 'numbers'),
            ({'numbers': None}, 'numbers'),
            ({'numbers': ['+966500000001']}, 'numbers'),
            ({'numbers': [{'number': '966500000001'}]}, 'numbers'),
            ({'numbers': [{'number': LINE_NUMBERS[0], 'extra': 1}]}, 'numbers'),
            ({'numbers': [{'number': LINE_NUMBERS[0]}, {'number': LINE_NUMBERS[0]}]}, 'numbers'),
            ({'numbers': [{'number': LINE_NUMBERS[0], 'extensionId': self.extension.id}]}, 'numbers'),
            *[
                ({'numbers': [{'number': LINE_NUMBERS[0], 'destination': destination}]}, 'numbers')
                for destination in (
                    self.extension.id,
                    {'type': 'extension'},
                    to_extension(0),
                    to_extension(True),
                    to_extension('1001'),
                    to_extension(999999999),
                    to_extension(foreign_ext.id),
                    {'type': 'extension', 'extensionId': self.extension.id, 'queueId': 1},
                    {'type': 'announcement', 'announcement': 'closed'},
                    {'type': 'external', 'number': LINE_NUMBERS[1]},
                    {'type': 'hangup'},
                    {'type': ['extension']},
                )
            ],
            ({'outboundFormat': '966x'}, 'outboundFormat'),
            ({'outboundFormat': '1' * 11}, 'outboundFormat'),
            ({'callerId': '0500000000'}, 'callerId'),
            ({'maxConcurrent': 0}, 'maxConcurrent'),
            ({'maxConcurrent': 1001}, 'maxConcurrent'),
            ({'isDefaultOutbound': 'yes'}, 'isDefaultOutbound'),
            ({'isDefaultOutbound': 1}, 'isDefaultOutbound'),
            ({'isDefaultOutbound': True}, 'isDefaultOutbound'),
        ):
            assert_refused(self, self.api('POST', LINES, json={**NEW_LINE, **payload}), 422, 'invalid', field)
            assert_refused(self, self.api('PATCH', f'{LINES}/{self.line.id}', json=payload), 422, 'invalid', field)
        assert_refused(self, self.api('POST', LINES, json={}), 422, 'invalid', 'name')
        assert_refused(self, self.api('PATCH', f'{LINES}/999999999', json={'name': 'Nowhere'}), 404, 'not_found')
        self.assertEqual(self.api('GET', LINES).json()['total'], 1)
        self.assertEqual(self.line.number_ids.mapped('number'), list(LINE_NUMBERS))

    def test_cross_company_extension_constraint_on_line_number_model(self):
        branch = self.env['res.company'].create({'name': 'Constraint branch', 'parent_id': self.company.id})
        foreign_ext = self.env['liwan.telephony.extension'].create({'number': '2888', 'company_id': branch.id})
        with self.assertRaises(ValidationError):
            self.env['liwan.telephony.line.number'].create({
                'line_id': self.line.id,
                'number': '+966500000099',
                'destination_type': 'extension',
                'extension_id': foreign_ext.id,
            })

    def test_auth_password_validation_and_never_stored_or_returned(self):
        # The model itself has no password column at all.
        self.assertFalse(any('password' in name for name in self.env['liwan.telephony.line']._fields))

        # Refused on mode b (gateway) and on IP-auth SIP trunk.
        assert_refused(
            self, self.api('POST', LINES, json={**NEW_LINE, 'authPassword': 'secret'}), 422, 'invalid', 'authPassword',
        )
        assert_refused(
            self,
            self.api('POST', LINES, json={**NEW_TRUNK, 'authMethod': 'ip', 'authPassword': 'secret'}),
            422, 'invalid', 'authPassword',
        )
        assert_refused(
            self,
            self.api('PATCH', f'{LINES}/{self.line.id}', json={'authMethod': 'ip', 'authPassword': 'secret'}),
            422, 'invalid', 'authPassword',
        )
        # Empty, whitespace-only, multiline, too long, or non-string refused.
        for bad in ('', '   ', 'line1\nline2', 'line1\rline2', 'x' * 129, 123, True):
            assert_refused(
                self, self.api('POST', LINES, json={**NEW_TRUNK, 'authPassword': bad}), 422, 'invalid', 'authPassword',
            )
            assert_refused(
                self, self.api('PATCH', f'{LINES}/{self.line.id}', json={'authPassword': bad}),
                422, 'invalid', 'authPassword',
            )

        # Unconfigured agent refuses authPassword with 503 and rolls back so a password is never silently dropped.
        unconfigured_create = self.api('POST', LINES, json={
            **NEW_TRUNK, 'name': 'No agent trunk', 'authPassword': 'never-dropped',
        })
        assert_refused(self, unconfigured_create, 503, 'unavailable')
        self.assertFalse(self.env['liwan.telephony.line'].search([('name', '=', 'No agent trunk')]))

        unconfigured_patch = self.api('PATCH', f'{LINES}/{self.line.id}', json={
            'name': 'Should roll back', 'authPassword': 'never-dropped',
        })
        assert_refused(self, unconfigured_patch, 503, 'unavailable')
        self.assertEqual(self.line.name, 'Main trunk')

        # Accepted on SIP trunk with credentials; forwarded to agent synchronously and never returned.
        self.set_agent()
        sent = []

        def record(method, url, payload, headers):
            sent.append((method, url, json.loads(payload) if payload else None, headers, payload))
            return {'ok': True}

        self.patch_agent(record)
        created = self.api('POST', LINES, json={
            **NEW_TRUNK,
            'authUsername': 'stc_user',
            'authPassword': 'stc-secret-value',
            'numbers': [
                {'number': '+966500000010', 'destination': to_extension(self.extension.id)},
                {'number': '+966500000011', 'destination': None},
            ],
        })
        self.assertEqual(created.status_code, 200, created.text)
        body = created.json()
        self.assertNotIn('authPassword', body)
        self.assertNotIn('password', body)
        self.assertEqual(len(sent), 1)
        method, url, payload, headers, raw_payload = sent[0]
        self.assertEqual((method, url), ('PUT', f"{AGENT_URL}/lines/{body['id']}"))
        self.assertEqual(payload, {
            'database': self.env.cr.dbname,
            'company_id': self.company.id,
            'kind': 'sip_trunk',
            'mode': 'a',
            'auth_method': 'credentials',
            'provider_host': 'sip.stc.test',
            'provider_port': 5060,
            'auth_username': 'stc_user',
            'auth_password': 'stc-secret-value',
            'outbound_format': None,
            'caller_id': None,
            'max_concurrent': 1,
            'active': True,
            'is_default_outbound': False,
            'generate_credentials': False,
            'routes': [{'did': '+966500000010', 'target_type': 'extension', 'target': '1001', 'follow_business_hours': False}],
        })
        self.assertEqual(headers[DATABASE_HEADER], self.env.cr.dbname)
        self.assertEqual(
            headers[SIGNATURE_HEADER],
            _liwan_sign_reverse(AGENT_KEY, headers[TIMESTAMP_HEADER], 'PUT', f"/lines/{body['id']}", raw_payload),
        )

        # Agent failure during password create or patch rolls back so the password is never silently dropped.
        def fail(method, url, payload, headers):
            reason = 'agent down'
            raise urllib.error.URLError(reason)

        self.patch_agent(fail)
        failed_create = self.api('POST', LINES, json={
            **NEW_TRUNK, 'name': 'Unreachable trunk', 'authPassword': 'lost-if-committed',
        })
        assert_refused(self, failed_create, 503, 'unavailable')
        self.assertFalse(self.env['liwan.telephony.line'].search([('name', '=', 'Unreachable trunk')]))

        failed_patch = self.api('PATCH', f"{LINES}/{body['id']}", json={
            'name': 'Renamed before fail', 'authPassword': 'new-secret',
        })
        assert_refused(self, failed_patch, 503, 'unavailable')
        self.assertEqual(self.env['liwan.telephony.line'].browse(body['id']).name, 'STC trunk')

    def test_inactive_extension_is_accepted_on_save_and_omitted_from_agent_routes(self):
        self.spare_extension.active = False
        patched = self.api('PATCH', f'{LINES}/{self.line.id}', json={
            'numbers': [
                {'number': LINE_NUMBERS[0], 'destination': to_extension(self.extension.id)},
                {'number': LINE_NUMBERS[1], 'destination': to_extension(self.spare_extension.id)},
            ],
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        payload = self.line._liwan_agent_payload()
        self.assertEqual(payload['routes'], [{'did': LINE_NUMBERS[0], 'target_type': 'extension', 'target': '1001', 'follow_business_hours': False}])

    def test_mode_b_create_provisions_credentials_once_and_falls_back_when_agent_offline(self):
        self.set_agent()
        sent = []

        def provision(method, url, payload, headers):
            sent.append((method, url, json.loads(payload)))
            return {
                'ok': True,
                'device_username': 'gw_abc123',
                'device_password': 'one-time-password-999',
                'sip_host': 'pbx.liwan.test',
                'sip_port': 5060,
            }

        self.patch_agent(provision)
        created = self.api('POST', LINES, json=NEW_LINE)
        self.assertEqual(created.status_code, 200, created.text)
        body = created.json()
        self.assertEqual(set(body), LINE_WRITE_SHAPE)
        self.assertEqual(body['authUsername'], 'gw_abc123')
        self.assertEqual(body['provisioning'], {
            'deviceUsername': 'gw_abc123',
            'devicePassword': 'one-time-password-999',
            'sipHost': 'pbx.liwan.test',
            'sipPort': 5060,
        })
        self.assertEqual(len(sent), 1)
        self.assertIs(sent[0][2]['generate_credentials'], True)
        # Re-reading the line returns authUsername but never the one-time password.
        detail = self.api('GET', f"{LINES}/{body['id']}").json()
        self.assertEqual(detail['authUsername'], 'gw_abc123')
        self.assertNotIn('provisioning', detail)

        # When agent is offline during mode b create, the line still saves with provisioning=None and logs a warning.
        def fail(method, url, payload, headers):
            reason = 'agent down'
            raise urllib.error.URLError(reason)

        self.patch_agent(fail)
        with self.assertLogs(LINE_CONTROLLER_LOGGER, level='WARNING') as logs:
            offline = self.api('POST', LINES, json={'name': 'Offline gateway', 'kind': 'analog_gateway'})
        self.assertEqual(offline.status_code, 200, offline.text)
        self.assertIsNone(offline.json()['provisioning'])
        self.assertIn(self.env.cr.dbname, logs.output[0])

        # Incomplete provisioning answer (e.g. missing sip_host) never emits sipHost='' or stores authUsername.
        self.patch_agent(lambda method, url, payload, headers: {
            'device_username': 'gw_incomplete', 'device_password': 'secret', 'sip_host': '', 'sip_port': 5060,
        })
        incomplete = self.api('POST', LINES, json={'name': 'Incomplete gateway', 'kind': 'mobile_gateway'})
        self.assertEqual(incomplete.status_code, 200, incomplete.text)
        self.assertIsNone(incomplete.json()['provisioning'])
        self.assertIsNone(incomplete.json()['authUsername'])

    def test_postcommit_push_and_delete_hooks(self):
        self.set_agent()
        sent = []

        def record(method, url, payload, headers):
            sent.append((method, url, json.loads(payload) if payload else None))
            return {'ok': True}

        self.patch_agent(record)
        # Mode a save without password queues postcommit push; inside HttpCase no immediate call leaves.
        saved = self.api('PATCH', f'{LINES}/{self.line.id}', json={'name': 'Main trunk updated'})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(sent, [])

        self.line._liwan_queue_agent_push()
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0][0], sent[0][1]), ('PUT', f'{AGENT_URL}/lines/{self.line.id}'))
        self.assertIsNone(sent[0][2]['auth_password'])
        self.assertIs(sent[0][2]['generate_credentials'], False)

        # Rolled-back write never reaches the agent.
        sent.clear()
        cursor = self.registry.cursor()
        try:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [self.company.id]})
            row = env['liwan.telephony.line'].browse(self.line.id)
            row.write({'name': 'Rolled back'})
            row._liwan_queue_agent_push()
            cursor.rollback()
        finally:
            cursor.close()
        self.env.cr.postcommit.run()
        self.assertEqual(sent, [])

        # Delete hook sends DELETE /lines/{id} after commit.
        self.line._liwan_queue_agent_delete(self.line.id)
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        self.assertEqual(sent, [('DELETE', f'{AGENT_URL}/lines/{self.line.id}', None)])

        # Failed postcommit hook logs warning instead of raising.
        def fail(method, url, payload, headers):
            reason = 'agent down'
            raise urllib.error.URLError(reason)

        self.patch_agent(fail)
        self.line._liwan_queue_agent_push()
        with self.assertLogs(AGENT_LOGGER, level='WARNING') as logs:
            self.env.cr.postcommit.run()
        self.assertIn(self.env.cr.dbname, logs.output[-1])

    def test_a_line_push_answered_with_a_pending_gateway_reload_logs_a_warning(self):
        self.set_agent()
        for pending, logged in ((True, True), (False, False)):
            with self.subTest(pending=pending):
                self.patch_agent(lambda *_args, pending=pending: {'ok': True, 'gateway_reload_pending': pending})
                self.line._liwan_queue_agent_push()
                if logged:
                    with self.assertLogs(AGENT_LOGGER, level='WARNING') as logs:
                        self.env.cr.postcommit.run()
                    self.assertIn(f'line {self.line.id}', logs.output[0])
                    self.assertIn(self.env.cr.dbname, logs.output[0])
                else:
                    with self.assertNoLogs(AGENT_LOGGER, level='WARNING'):
                        self.env.cr.postcommit.run()

    def test_delete_line_removes_record_and_numbers(self):
        created = self.api('POST', LINES, json={
            **NEW_LINE, 'numbers': [{'number': '+966500000055'}],
        }).json()
        line_id = created['id']
        deleted = self.api('DELETE', f'{LINES}/{line_id}')
        self.assertEqual((deleted.status_code, deleted.json()), (200, {'deleted': True, 'id': line_id}))
        self.assertFalse(self.env['liwan.telephony.line'].browse(line_id).exists())
        self.assertFalse(self.env['liwan.telephony.line.number'].search([('number', '=', '+966500000055')]))
        assert_refused(self, self.api('DELETE', f'{LINES}/{line_id}'), 404, 'not_found')

    def test_line_test_updates_state_and_manages_default_outbound(self):
        # Unconfigured agent -> 503.
        assert_refused(self, self.api('POST', f'{LINES}/{self.line.id}/test'), 503, 'unavailable')

        self.set_agent()
        calls = []
        response_plan = {'state': 'connected', 'detail': 'Registered with provider'}

        def handle(method, url, payload, headers):
            calls.append((method, url, json.loads(payload) if payload else None))
            if url.endswith('/test'):
                return dict(response_plan)
            return {'ok': True}

        self.patch_agent(handle)

        # First connected line automatically becomes the default outbound and re-syncs PUT.
        tested = self.api('POST', f'{LINES}/{self.line.id}/test')
        self.assertEqual(tested.status_code, 200, tested.text)
        body = tested.json()
        self.assertEqual(set(body), LINE_SHAPE)
        self.assertEqual((body['state'], body['stateDetail'], body['isDefaultOutbound']), ('connected', 'Registered with provider', True))
        self.assertIsNotNone(body['lastTestedAt'])
        self.assertTrue(body['lastTestedAt'].endswith('Z'))
        self.assertEqual([c[:2] for c in calls], [
            ('PUT', f'{AGENT_URL}/lines/{self.line.id}'),
            ('POST', f'{AGENT_URL}/lines/{self.line.id}/test'),
            ('PUT', f'{AGENT_URL}/lines/{self.line.id}'),
        ])
        self.assertIs(calls[0][2]['is_default_outbound'], False)
        self.assertEqual(calls[1][2], {'database': self.env.cr.dbname})
        self.assertIs(calls[2][2]['is_default_outbound'], True)
        # Only the test action's own push forces a gateway reload; the follow-up sync does not.
        self.assertIs(calls[0][2]['reload_gateway'], True)
        self.assertNotIn('reload_gateway', calls[2][2])

        # Second line passing test does NOT steal default outbound (no second PUT).
        second = self.env['liwan.telephony.line'].create({'name': 'Backup trunk', 'kind': 'sip_trunk'})
        calls.clear()
        second_test = self.api('POST', f'{LINES}/{second.id}/test')
        self.assertEqual(second_test.status_code, 200, second_test.text)
        self.assertEqual((second_test.json()['state'], second_test.json()['isDefaultOutbound']), ('connected', False))
        self.assertEqual([c[:2] for c in calls], [
            ('PUT', f'{AGENT_URL}/lines/{second.id}'),
            ('POST', f'{AGENT_URL}/lines/{second.id}/test'),
        ])

        # Default outbound can be explicitly switched between connected lines via PATCH.
        switched = self.api('PATCH', f'{LINES}/{second.id}', json={'isDefaultOutbound': True})
        self.assertEqual((switched.status_code, switched.json()['isDefaultOutbound']), (200, True))
        self.assertFalse(self.line.is_default_outbound)
        self.assertTrue(second.is_default_outbound)

        # Failing test on the default outbound line clears isDefaultOutbound, truncates long detail, and re-syncs.
        calls.clear()
        response_plan.update({'state': 'failed', 'detail': 'E' * 300})
        failed = self.api('POST', f'{LINES}/{second.id}/test')
        self.assertEqual(failed.status_code, 200, failed.text)
        self.assertEqual((failed.json()['state'], failed.json()['isDefaultOutbound']), ('failed', False))
        self.assertEqual(len(failed.json()['stateDetail']), 255)
        self.assertEqual([c[:2] for c in calls], [
            ('PUT', f'{AGENT_URL}/lines/{second.id}'),
            ('POST', f'{AGENT_URL}/lines/{second.id}/test'),
            ('PUT', f'{AGENT_URL}/lines/{second.id}'),
        ])
        self.assertIs(calls[2][2]['is_default_outbound'], False)

        # Unregistered state also works.
        response_plan.update({'state': 'unregistered', 'detail': None})
        unreg = self.api('POST', f'{LINES}/{second.id}/test')
        self.assertEqual((unreg.status_code, unreg.json()['state'], unreg.json()['stateDetail']), (200, 'unregistered', None))

        # Invalid agent answers return 502.
        for bad in ({'state': 'bogus'}, {'state': 'connected', 'detail': 42}):
            response_plan.clear()
            response_plan.update(bad)
            assert_refused(self, self.api('POST', f'{LINES}/{second.id}/test'), 502, 'bad_gateway')

    def test_line_test_does_not_read_the_gateway_while_its_reload_is_pending(self):
        self.set_agent()
        calls = []
        sync_answer = {'synced': True, 'gateway_reload_pending': True}

        def handle(method, url, payload, headers):
            calls.append((method, url))
            if url.endswith('/test'):
                return {'state': 'connected', 'detail': 'Registered with provider'}
            return dict(sync_answer)

        self.patch_agent(handle)
        self.line.write({'state': 'connected', 'state_detail': 'Registered with provider'})

        # The agent is still reloading the trunk: no test is sent, the line is not registered yet and never the default.
        pending = self.api('POST', f'{LINES}/{self.line.id}/test')
        self.assertEqual(pending.status_code, 200, pending.text)
        body = pending.json()
        self.assertEqual((body['state'], body['isDefaultOutbound']), ('unregistered', False))
        self.assertEqual(body['stateDetail'], 'The trunk is still being reloaded. Test the line again in a few moments.')
        self.assertIsNotNone(body['lastTestedAt'])
        self.assertEqual(calls, [('PUT', f'{AGENT_URL}/lines/{self.line.id}')])
        self.assertFalse(self.env['liwan.telephony.line'].search_count([('is_default_outbound', '=', True)]))

        # A reload that finished answers pending false: the test runs as before.
        sync_answer['gateway_reload_pending'] = False
        calls.clear()
        done = self.api('POST', f'{LINES}/{self.line.id}/test')
        self.assertEqual((done.status_code, done.json()['state'], done.json()['isDefaultOutbound']), (200, 'connected', True))
        self.assertEqual([c[0] for c in calls], ['PUT', 'POST', 'PUT'])

    def test_connection_field_changes_reset_state_and_default_outbound(self):
        self.line.write({'state': 'connected', 'state_detail': 'OK', 'is_default_outbound': True})

        # Saving identical connection fields does NOT reset connected state.
        same = self.api('PATCH', f'{LINES}/{self.line.id}', json={
            'name': 'Still connected',
            'providerHost': 'sip.provider.test',
            'providerPort': 5060,
        })
        self.assertEqual(
            (same.status_code, same.json()['state'], same.json()['isDefaultOutbound']),
            (200, 'connected', True),
        )

        # Changing a connection field while also asking isDefaultOutbound=True is refused.
        assert_refused(
            self,
            self.api('PATCH', f'{LINES}/{self.line.id}', json={'providerPort': 5062, 'isDefaultOutbound': True}),
            422, 'invalid', 'isDefaultOutbound',
        )
        self.assertEqual((self.line.state, self.line.is_default_outbound), ('connected', True))

        # Changing a connection field resets state to untested and clears default outbound.
        changed = self.api('PATCH', f'{LINES}/{self.line.id}', json={'providerPort': 5062})
        self.assertEqual(
            (changed.status_code, changed.json()['state'], changed.json()['stateDetail'], changed.json()['isDefaultOutbound']),
            (200, 'untested', None, False),
        )

    def test_patch_refuses_mode_flip_but_allows_gateway_kind_switch(self):
        assert_refused(
            self, self.api('PATCH', f'{LINES}/{self.line.id}', json={'kind': 'mobile_gateway'}),
            422, 'invalid', 'kind',
        )
        assert_refused(
            self, self.api('PATCH', f'{LINES}/{self.line.id}', json={'kind': 'analog_gateway'}),
            422, 'invalid', 'kind',
        )
        gateway = self.env['liwan.telephony.line'].create({'name': 'Site gateway', 'kind': 'mobile_gateway'})
        assert_refused(
            self, self.api('PATCH', f'{LINES}/{gateway.id}', json={'kind': 'sip_trunk'}),
            422, 'invalid', 'kind',
        )
        switched = self.api('PATCH', f'{LINES}/{gateway.id}', json={'kind': 'analog_gateway'})
        self.assertEqual((switched.status_code, switched.json()['kind'], switched.json()['mode']), (200, 'analog_gateway', 'b'))

    def test_rotate_credentials_for_gateway_lines(self):
        # Mode a (SIP trunk) is refused 422 with field='mode'.
        assert_refused(self, self.api('POST', f'{LINES}/{self.line.id}/rotate-credentials'), 422, 'invalid', 'mode')

        gateway = self.env['liwan.telephony.line'].create({
            'name': 'FXO gateway',
            'kind': 'analog_gateway',
            'auth_username': 'old_user',
            'state': 'connected',
            'state_detail': 'Registered',
            'is_default_outbound': True,
        })
        # Unconfigured agent -> 503 and state rolled back.
        assert_refused(self, self.api('POST', f'{LINES}/{gateway.id}/rotate-credentials'), 503, 'unavailable')
        self.assertEqual((gateway.auth_username, gateway.state, gateway.is_default_outbound), ('old_user', 'connected', True))

        self.set_agent()
        # Bad or incomplete agent provisioning answers return 502 and roll back state.
        for bad_answer in (
            {'ok': True},
            {'device_username': 'gw_1', 'device_password': 'secret', 'sip_port': 5060},
            {'device_username': 'gw_1', 'device_password': 'secret', 'sip_host': '   ', 'sip_port': 5060},
            {'device_username': 'gw_1', 'device_password': 'secret', 'sip_host': 'pbx.liwan.test', 'sip_port': 0},
            {'device_username': 'gw_1', 'device_password': 'secret', 'sip_host': 'pbx.liwan.test', 'sip_port': True},
            {'device_username': 'u' * 81, 'device_password': 'secret', 'sip_host': 'pbx.liwan.test', 'sip_port': 5060},
            {'device_username': 'gw_1', 'device_password': 'p' * 129, 'sip_host': 'pbx.liwan.test', 'sip_port': 5060},
        ):
            self.patch_agent(lambda method, url, payload, headers, ans=bad_answer: ans)
            assert_refused(self, self.api('POST', f'{LINES}/{gateway.id}/rotate-credentials'), 502, 'bad_gateway')
            self.assertEqual((gateway.auth_username, gateway.state, gateway.is_default_outbound), ('old_user', 'connected', True))

        # Valid rotation updates username, resets state/default, and returns one-time provisioning.
        sent = []

        def rotate(method, url, payload, headers):
            sent.append((method, url, json.loads(payload)))
            return {
                'device_username': 'gw_rotated',
                'device_password': 'fresh-secret-password',
                'sip_host': 'pbx.liwan.test',
                'sip_port': 5061,
            }

        self.patch_agent(rotate)
        rotated = self.api('POST', f'{LINES}/{gateway.id}/rotate-credentials')
        self.assertEqual(rotated.status_code, 200, rotated.text)
        body = rotated.json()
        self.assertEqual(set(body), LINE_WRITE_SHAPE)
        self.assertEqual(
            (body['authUsername'], body['state'], body['stateDetail'], body['isDefaultOutbound']),
            ('gw_rotated', 'untested', None, False),
        )
        self.assertEqual(body['provisioning'], {
            'deviceUsername': 'gw_rotated',
            'devicePassword': 'fresh-secret-password',
            'sipHost': 'pbx.liwan.test',
            'sipPort': 5061,
        })
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0][0], sent[0][1]), ('PUT', f'{AGENT_URL}/lines/{gateway.id}'))
        self.assertIs(sent[0][2]['generate_credentials'], True)
        self.assertIs(sent[0][2]['is_default_outbound'], False)

    def test_host_info_reports_agent_status_and_handles_offline_agent(self):
        # Unconfigured agent returns agentConfigured=False without calling agent.
        unconfigured = self.api('GET', HOST_INFO)
        self.assertEqual((unconfigured.status_code, unconfigured.json()), (200, {
            'agentConfigured': False, 'staticAddress': None, 'sipHost': None, 'sipPort': None,
        }))

        # Configured and reachable agent returns validated host info.
        self.set_agent()
        self.patch_agent(lambda method, url, payload, headers: {
            'static_address': '203.0.113.10', 'sip_host': 'sip.liwan.test', 'sip_port': 5060,
        })
        reachable = self.api('GET', HOST_INFO)
        self.assertEqual((reachable.status_code, reachable.json()), (200, {
            'agentConfigured': True, 'staticAddress': '203.0.113.10', 'sipHost': 'sip.liwan.test', 'sipPort': 5060,
        }))

        # Configured but unreachable agent degrades cleanly with a warning.
        def fail(method, url, payload, headers):
            reason = 'agent down'
            raise urllib.error.URLError(reason)

        self.patch_agent(fail)
        with self.assertLogs(LINE_CONTROLLER_LOGGER, level='WARNING') as logs:
            degraded = self.api('GET', HOST_INFO)
        self.assertEqual((degraded.status_code, degraded.json()), (200, {
            'agentConfigured': True, 'staticAddress': None, 'sipHost': None, 'sipPort': None,
        }))
        self.assertIn(self.env.cr.dbname, logs.output[0])

    def test_another_companys_line_answers_not_found(self):
        branch = self.env['res.company'].create({'name': 'Lines branch', 'parent_id': self.company.id})
        line = self.env['liwan.telephony.line'].create({'name': 'Branch line', 'kind': 'mobile_gateway', 'company_id': branch.id})
        for method, path, body in (
            ('GET', f'{LINES}/{line.id}', None),
            ('PATCH', f'{LINES}/{line.id}', {'name': 'Taken'}),
            ('DELETE', f'{LINES}/{line.id}', None),
            ('POST', f'{LINES}/{line.id}/test', {}),
            ('POST', f'{LINES}/{line.id}/rotate-credentials', {}),
        ):
            missing_path = path.replace(f'/{line.id}', '/999999999')
            result = self.api(method, path, json=body)
            reference = self.api(method, missing_path, json=body)
            self.assertEqual((result.status_code, result.content), (404, reference.content), f'{method} {path}')

    def test_only_managers_write_and_operate_lines(self):
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        self.assertEqual(self.api('GET', LINES).status_code, 200)
        self.assertEqual(self.api('GET', f'{LINES}/{self.line.id}').status_code, 200)
        assert_refused(self, self.api('GET', HOST_INFO), 403, 'forbidden')
        assert_refused(self, self.api('POST', LINES, json=NEW_LINE), 403, 'forbidden')
        assert_refused(self, self.api('PATCH', f'{LINES}/{self.line.id}', json={'name': 'Taken'}), 403, 'forbidden')
        assert_refused(self, self.api('DELETE', f'{LINES}/{self.line.id}'), 403, 'forbidden')
        assert_refused(self, self.api('POST', f'{LINES}/{self.line.id}/test'), 403, 'forbidden')
        assert_refused(self, self.api('POST', f'{LINES}/{self.line.id}/rotate-credentials'), 403, 'forbidden')


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyLineBusinessHoursFeature(LiwanTelephonyCase):
    """The IVR feature is needed to turn a number's business-hours opt-in on, never to keep or clear it."""

    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        set_feature(self, IVR_FEATURE)
        self.env['liwan.telephony.business.hours'].create({'closed_type': 'hangup'})
        self.followed = self.line.number_ids[0]
        self.followed.follow_business_hours = True
        self.sign_in(self.manager, MANAGER_PASSWORD)
        self.path = f'{LINES}/{self.line.id}'

    def numbers(self, *, follow, extra=None):
        """The line's two numbers, the first one carrying ``follow``, plus ``extra`` entries."""
        return [
            {'number': LINE_NUMBERS[0], 'followBusinessHours': follow, 'destination': to_extension(self.extension.id)},
            {'number': LINE_NUMBERS[1], 'destination': None},
            *(extra or []),
        ]

    def patch_numbers(self, numbers):
        return self.api('PATCH', self.path, json={'numbers': numbers})

    def record_agent(self):
        """Configure the agent and return the list its requests are appended to."""
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append(
            (method, url, json.loads(payload) if payload else None),
        ) or {'ok': True})
        return sent

    def line_routes(self, sent):
        """The routes of the last line PUT, after the save committed; the line is pushed once more from here because the
        request's own push waits for a commit the test never reaches."""
        self.line.invalidate_recordset()
        self.line._liwan_queue_agent_push()
        self.env.cr.postcommit.run()
        puts = [body for method, url, body in sent if method == 'PUT' and url == f'{AGENT_URL}/lines/{self.line.id}']
        self.assertTrue(puts, sent)
        return puts[-1]['routes']

    def test_a_followed_number_is_kept_while_the_feature_is_withdrawn_and_the_cell_gets_false(self):
        set_feature(self, IVR_FEATURE, False)
        sent = self.record_agent()
        response = self.patch_numbers(self.numbers(follow=True))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['numbers'][0]['followBusinessHours'])
        self.assertTrue(self.line.number_ids.filtered(lambda row: row.number == LINE_NUMBERS[0]).follow_business_hours)
        self.assertEqual(
            self.line_routes(sent),
            [{'did': LINE_NUMBERS[0], 'target_type': 'extension', 'target': '1001', 'follow_business_hours': False}],
        )
        self.assertEqual([url for _method, url, _body in sent if '/routing/hours/' in url or '/extensions/' in url], [])

    def test_clearing_the_opt_in_needs_no_feature(self):
        set_feature(self, IVR_FEATURE, False)
        response = self.patch_numbers(self.numbers(follow=False))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()['numbers'][0]['followBusinessHours'])

    def test_turning_the_opt_in_on_needs_the_feature(self):
        self.followed.follow_business_hours = False
        set_feature(self, IVR_FEATURE, False)
        body = assert_refused(self, self.patch_numbers(self.numbers(follow=True)), 403, 'feature_not_included')
        self.assertEqual(body['details'], {'reason': 'feature', 'feature': IVR_FEATURE})
        self.assertFalse(self.followed.follow_business_hours)

    def test_a_new_number_with_the_opt_in_needs_the_feature(self):
        set_feature(self, IVR_FEATURE, False)
        added = {'number': '+966500000020', 'followBusinessHours': True, 'destination': to_extension(self.extension.id)}
        assert_refused(
            self, self.patch_numbers(self.numbers(follow=True, extra=[added])), 403, 'feature_not_included',
        )
        self.assertEqual(len(self.line.number_ids), 2)

    def test_creating_a_line_with_the_opt_in_needs_the_feature(self):
        number = {'number': '+966500000020', 'followBusinessHours': True, 'destination': to_extension(self.extension.id)}
        created = self.api('POST', LINES, json={**NEW_LINE, 'name': 'Opted in', 'numbers': [number]})
        self.assertEqual(created.status_code, 200, created.text)
        set_feature(self, IVR_FEATURE, False)
        assert_refused(
            self, self.api('POST', LINES, json={**NEW_LINE, 'name': 'Refused', 'numbers': [number]}),
            403, 'feature_not_included',
        )
        self.assertFalse(self.env['liwan.telephony.line'].search([('name', '=', 'Refused')]))

    def test_the_feature_back_makes_the_cell_receive_true_again(self):
        set_feature(self, IVR_FEATURE, False)
        self.assertEqual(self.patch_numbers(self.numbers(follow=True)).status_code, 200)
        set_feature(self, IVR_FEATURE)
        sent = self.record_agent()
        response = self.patch_numbers(self.numbers(follow=True))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            self.line_routes(sent),
            [{'did': LINE_NUMBERS[0], 'target_type': 'extension', 'target': '1001', 'follow_business_hours': True}],
        )


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyExtensions(LiwanTelephonyCase):

    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        self.sign_in(self.manager, MANAGER_PASSWORD)

    def create(self, **payload):
        return self.api('POST', EXTENSIONS, json=payload)

    def test_the_list_is_the_target_shape_with_and_without_a_user(self):
        listed = self.api('GET', EXTENSIONS).json()
        self.assertEqual(listed, {'total': 2, 'items': [
            {'id': self.extension.id, 'number': '1001', 'user': {'id': self.manager.id, 'name': self.manager.name}, 'active': True},
            {'id': self.spare_extension.id, 'number': '1002', 'user': None, 'active': True},
        ]})
        # Disabled extensions remain visible in Settings so managers can re-enable them.
        self.spare_extension.active = False
        listed_with_inactive = self.api('GET', EXTENSIONS).json()
        self.assertEqual(listed_with_inactive, {'total': 2, 'items': [
            {'id': self.extension.id, 'number': '1001', 'user': {'id': self.manager.id, 'name': self.manager.name}, 'active': True},
            {'id': self.spare_extension.id, 'number': '1002', 'user': None, 'active': False},
        ]})

    def test_creating_an_extension_colliding_with_another_branch_answers_422(self):
        branch = self.env['res.company'].create({'name': 'Collision branch', 'parent_id': self.company.id})
        self.env['liwan.telephony.extension'].create({'number': '2055', 'company_id': branch.id})
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append((method, url)) or {'ok': True})
        with mute_logger('odoo.sql_db'):
            refused = self.create(number='2055')
        assert_refused(self, refused, 422, 'invalid', 'number')
        self.assertEqual(sent, [])

    def test_an_extension_is_created_with_or_without_a_user(self):
        with_user = self.create(number='1003', userId=self.manager.id)
        self.assertEqual((with_user.status_code, with_user.json()), (200, {
            'id': with_user.json()['id'], 'number': '1003', 'user': {'id': self.manager.id, 'name': self.manager.name},
            'active': True,
        }))
        without = self.create(number='1004')
        self.assertEqual((without.status_code, without.json()['number'], without.json()['user']), (200, '1004', None))
        explicit_null = self.create(number='1005', userId=None)
        self.assertEqual(
            (explicit_null.status_code, explicit_null.json()['number'], explicit_null.json()['user']),
            (200, '1005', None),
        )
        self.assertEqual(self.api('GET', EXTENSIONS).json()['total'], 5)

    def test_a_wrong_number_user_or_key_answers_422(self):
        branch = self.env['res.company'].create({'name': 'Extensions branch', 'parent_id': self.company.id})
        elsewhere = new_test_user(
            self.env, login='telephony_elsewhere', password='telephony_elsewhere_pass_123', name='Elsewhere',
            groups='liwan_core.group_employee', company_id=branch.id, company_ids=[Command.set([branch.id])],
        )
        gone = new_test_user(self.env, login='telephony_gone', password='telephony_gone_pass_123', name='Gone',
                             groups='liwan_core.group_employee')
        gone.active = False
        portal = new_test_user(self.env, login='telephony_portal', password='telephony_portal_pass_123', name='Portal',
                               groups='base.group_portal')
        for payload, field in (
            ({}, 'number'),
            ({'number': '1'}, 'number'),
            ({'number': '12345678901'}, 'number'),
            ({'number': '10a1'}, 'number'),
            ({'number': ' 101'}, 'number'),
            ({'number': 1001}, 'number'),
            ({'number': '1001'}, 'number'),
            ({'number': '1003', 'userId': 0}, 'userId'),
            ({'number': '1003', 'userId': '3'}, 'userId'),
            ({'number': '1003', 'userId': True}, 'userId'),
            ({'number': '1003', 'userId': elsewhere.id}, 'userId'),
            ({'number': '1003', 'userId': gone.id}, 'userId'),
            ({'number': '1003', 'userId': portal.id}, 'userId'),
            ({'number': '1003', 'password': 'x'}, 'password'),
        ):
            assert_refused(self, self.create(**payload), 422, 'invalid', field)
        self.assertEqual(self.api('GET', EXTENSIONS).json()['total'], 2)

    def test_the_sixth_extension_is_refused_when_the_limit_is_five(self):
        """The limit is claimed under the tenant profile lock, the way every plan limit of the platform is."""
        set_feature(self, EXTENSIONS_LIMIT, 5)
        for number in ('1003', '1004', '1005'):
            self.assertEqual(self.create(number=number).status_code, 200)
        sixth = self.create(number='1006')
        self.assertEqual((sixth.status_code, sixth.json()), (403, {
            'code': 'feature_not_included', 'message': 'this limit has been reached',
            'details': {'reason': 'limit', 'limit_key': 'telephony.extensions'},
        }))
        self.assertEqual(self.api('GET', EXTENSIONS).json()['total'], 5)
        set_feature(self, EXTENSIONS_LIMIT, 6)
        self.assertEqual(self.create(number='1006').status_code, 200)

    def test_an_unlimited_plan_accepts_the_extension(self):
        set_feature(self, EXTENSIONS_LIMIT, None)
        self.assertEqual(self.create(number='1003').status_code, 200)

    def test_only_managers_create_extensions(self):
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        self.assertEqual(self.api('GET', EXTENSIONS).status_code, 200)
        assert_refused(self, self.create(number='1003'), 403, 'forbidden')

    def test_creating_an_extension_notifies_the_agent_when_configured_and_rolls_back_on_failure(self):
        self.set_agent()
        sent = []

        def record(method, url, payload, headers):
            sent.append((method, url, payload, headers))
            return {'ok': True}

        self.patch_agent(record)
        created = self.create(number='1007')
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(len(sent), 1)
        method, url, payload, headers = sent[0]
        self.assertEqual((method, url), ('PUT', f'{AGENT_URL}/extensions/1007'))
        self.assertEqual(json.loads(payload), {'database': self.env.cr.dbname, 'company_id': self.company.id, 'active': True})
        self.assertEqual(headers[DATABASE_HEADER], self.env.cr.dbname)
        self.assertEqual(
            headers[SIGNATURE_HEADER],
            _liwan_sign_reverse(AGENT_KEY, headers[TIMESTAMP_HEADER], 'PUT', '/extensions/1007', payload),
        )

        def fail(method, url, payload, headers):
            reason = 'agent down'
            raise urllib.error.URLError(reason)

        self.patch_agent(fail)
        refused = self.create(number='1008')
        assert_refused(self, refused, 503, 'unavailable')
        self.assertFalse(self.env['liwan.telephony.extension'].search([('number', '=', '1008')]))

    def test_toggling_extension_active_re_syncs_routed_lines(self):
        self.set_agent()
        self.patch_agent(lambda method, url, payload, headers: {'ok': True})
        unrouted = self.env['liwan.telephony.line'].create({'name': 'Unrouted trunk', 'kind': 'sip_trunk'})
        queued_lines = []
        self.patch(
            type(self.env['liwan.telephony.line']),
            '_liwan_queue_agent_push',
            lambda line: queued_lines.append(line.id),
        )

        # Changing userId without toggling active does not re-sync lines.
        user_change = self.api('PATCH', f'{EXTENSIONS}/{self.extension.id}', json={'userId': self.phone_user.id})
        self.assertEqual(user_change.status_code, 200, user_change.text)
        self.assertEqual(queued_lines, [])

        # Disabling the extension queues a push for the line routing to it, omitting it from routes.
        disabled = self.api('PATCH', f'{EXTENSIONS}/{self.extension.id}', json={'active': False})
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertEqual(queued_lines, [self.line.id])
        self.assertNotIn(unrouted.id, queued_lines)
        self.assertEqual(self.line._liwan_agent_payload()['routes'], [])

        # Re-enabling queues a push again and restores the route.
        queued_lines.clear()
        enabled = self.api('PATCH', f'{EXTENSIONS}/{self.extension.id}', json={'active': True})
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertEqual(queued_lines, [self.line.id])
        self.assertEqual(
            self.line._liwan_agent_payload()['routes'],
            [{'did': LINE_NUMBERS[0], 'target_type': 'extension', 'target': '1001', 'follow_business_hours': False}],
        )
