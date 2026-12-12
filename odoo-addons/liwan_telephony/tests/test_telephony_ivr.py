# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Company audio, immutable drafts, optimistic revisions and recoverable IVR delivery."""
import base64
import copy
import io
import json
import struct
import subprocess
import urllib.error
import wave
from unittest.mock import patch

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.exceptions import AccessError, LockError
from odoo.tests import TransactionCase, mute_logger, tagged

from .common import (
    AGENT_KEY,
    LINE_NUMBERS,
    MANAGER_PASSWORD,
    PHONE_USER_PASSWORD,
    set_feature,
    wav_content,
)
from .test_telephony_calls import assert_refused
from .test_telephony_queue_api import LiwanTelephonyQueueApiCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.tests.common import MembershipCase
from odoo.addons.liwan_telephony.models.agent_client import _liwan_sign_reverse
from odoo.addons.liwan_telephony.models.telephony_ivr import _IVR_TOKEN, EMPTY_CONFIG

IVR = '/api/v1/telephony/ivr'
PROMPTS = '/api/v1/telephony/prompts'


@tagged('post_install', '-at_install', 'liwan', 'liwan_ivr')
class TestTelephonyIvr(LiwanTelephonyQueueApiCase):
    def setUp(self):
        super().setUp()
        set_feature(self, 'telephony.ivr')

    def upload(self, **values):
        return self.ok('POST', PROMPTS, {'name': ' Welcome ', 'filename': 'welcome.wav', 'contentBase64': wav_content(), **values})

    def config(self, prompt_id):
        return {
            'menus': [{'key': 'main', 'name': 'Main', 'promptId': prompt_id, 'timeoutSeconds': 5, 'attempts': 2,
                       'options': [{'digit': '1', 'destination': {'type': 'queue', 'queueId': self.queue.id}},
                                   {'digit': '2', 'destination': {'type': 'extension', 'extensionId': self.extension.id}}],
                       'fallback': {'type': 'hangup'}}],
            'bindings': [{'lineId': self.line.id, 'number': LINE_NUMBERS[0], 'menuKey': 'main'}],
            'closedPromptId': prompt_id,
        }

    def publication(self):
        return self.env['liwan.telephony.ivr'].search([('company_id', '=', self.company.id)], limit=1)

    def stage(self, config=None):
        if config is None:
            config = self.config(self.upload()['id'])
        revision = self.ok('GET', IVR)['revision']
        saved = self.ok('PUT', IVR, {'revision': revision, 'draft': config})
        return self.ok('POST', IVR + '/activate', {'revision': saved['revision']})

    def acknowledge(self, *, applied=True, revision_delta=0, company_delta=0):
        self.set_agent()
        sent = []

        def answer(method, url, body, headers):
            payload = json.loads(body)
            sent.append((method, url, payload, headers))
            return {'applied': applied, 'revision': payload['revision'] + revision_delta, 'company_id': self.company.id + company_delta}

        self.patch_agent(answer)
        self.publication()._liwan_sync()
        return sent

    def nested_config(self, prompt_id, count=5):
        config = self.config(prompt_id)
        template = config['menus'][0]
        config['menus'] = []
        for index in range(count):
            menu = copy.deepcopy(template)
            menu['key'] = 'main' if index == 0 else f'level{index}'
            menu['options'] = [{'digit': '1', 'destination': (
                {'type': 'menu', 'menuKey': f'level{index + 1}'} if index < count - 1
                else {'type': 'extension', 'extensionId': self.extension.id}
            )}]
            config['menus'].append(menu)
        return config

    def test_nested_menus_roundtrip_signed_activation_and_reference_protection(self):
        config = self.nested_config(self.upload()['id'])
        config['menus'][-1]['promptId'] = self.upload(name='Inner menu')['id']
        staged = self.stage(config)
        self.assertEqual(staged['draft'], config)
        snapshot = self.publication().pending_id
        first = snapshot.menu_ids.filtered(lambda row: row.key == 'main')
        self.assertEqual(first.option_ids.target_menu_id.key, 'level1')
        self.assertEqual(first.option_ids.target_menu_id.snapshot_id, snapshot)
        sent = self.acknowledge()
        self.assertEqual(sent[0][2]['menus'][0]['options'][0]['destination'], {'type': 'menu', 'target': 'level1'})
        self.assertEqual(self.ok('GET', IVR)['active'], config)
        assert_refused(self, self.api('DELETE', f"{PROMPTS}/{config['menus'][-1]['promptId']}"), 422, 'invalid', 'draft')
        with self.assertRaises(ApiError):
            first.option_ids.write({'target_menu_id': first.id})
        # A saved reference cannot become a cross-snapshot target through public ORM mutation.
        saved = self.ok('PUT', IVR, {'revision': self.ok('GET', IVR)['revision'], 'draft': EMPTY_CONFIG})
        self.assertEqual(saved['active'], config)

    def test_nested_menu_graph_rejects_cycles_missing_targets_and_excess_depth(self):
        prompt_id = self.upload()['id']
        config = self.nested_config(prompt_id)
        cases = [self.nested_config(prompt_id, 6)]
        for target in ('main', 'missing'):
            changed = copy.deepcopy(config)
            changed['menus'][0]['options'][0]['destination']['menuKey'] = target
            cases.append(changed)
        changed = copy.deepcopy(config)
        changed['menus'][-1]['options'][0]['destination'] = {'type': 'menu', 'menuKey': 'main'}
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['menus'][0]['fallback'] = {'type': 'menu', 'menuKey': 'level1'}
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['menus'][0]['options'][0]['destination']['extensionId'] = self.extension.id
        cases.append(changed)
        for changed in cases:
            changed['bindings'] = []  # Validation covers disconnected menus too.
            assert_refused(self, self.api('PUT', IVR, json={'revision': 0, 'draft': changed}), 422, 'invalid', 'draft')

    def test_nested_menu_dag_checks_longest_path_and_revalidates_activation(self):
        config = self.nested_config(self.upload()['id'])
        short = copy.deepcopy(config['menus'][0])
        short['key'] = 'short'
        short['options'][0]['destination']['menuKey'] = 'level4'
        config['menus'] = [short, *reversed(config['menus'])]
        saved = self.ok('PUT', IVR, {'revision': 0, 'draft': config})
        self.assertEqual(saved['draft'], config)
        # A different snapshot cannot supply the absent key to the next save.
        missing = copy.deepcopy(config)
        missing['menus'] = [short]
        missing['bindings'] = []
        assert_refused(self, self.api('PUT', IVR, json={'revision': saved['revision'], 'draft': missing}), 422, 'invalid', 'draft')
        extra = copy.deepcopy(short)
        extra['key'] = 'extra'
        extra['options'][0]['destination']['menuKey'] = 'main'
        excessive = copy.deepcopy(config)
        excessive['menus'].append(extra)
        assert_refused(self, self.api('PUT', IVR, json={'revision': saved['revision'], 'draft': excessive}), 422, 'invalid', 'draft')
        # Deep terminal references retain the same capability/feature revalidation as root menus.
        invalid_queue = copy.deepcopy(config)
        invalid_queue['menus'][1]['options'][0]['destination'] = {'type': 'queue', 'queueId': self.queue.id}
        saved = self.ok('PUT', IVR, {'revision': saved['revision'], 'draft': invalid_queue})
        set_feature(self, 'telephony.queues', False)
        assert_refused(self, self.api('POST', IVR + '/activate', json={'revision': saved['revision']}), 422, 'invalid', 'draft')
        set_feature(self, 'telephony.queues')
        self.ok('POST', IVR + '/activate', {'revision': saved['revision']})

    def test_audio_is_normalized_private_and_immutable(self):
        prompt = self.upload(contentBase64=wav_content(rate=44100, channels=2))
        self.assertEqual(prompt, {'id': prompt['id'], 'name': 'Welcome', 'durationMs': 1000})
        listed = self.ok('GET', PROMPTS)
        self.assertEqual(listed, {'items': [prompt], 'total': 1})
        content = self.ok('GET', f"{PROMPTS}/{prompt['id']}/preview")['contentBase64']
        with wave.open(io.BytesIO(base64.b64decode(content)), 'rb') as audio:
            self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes()), (1, 2, 8000, 8000))
        row = self.env['liwan.telephony.prompt'].browse(prompt['id'])
        self.assertFalse(row._fields['content'].attachment)
        with self.assertRaises(ApiError):
            row.write({'name': 'Changed'})
        self.assertEqual(self.ok('DELETE', f"{PROMPTS}/{prompt['id']}"), {'id': prompt['id'], 'deleted': True})
        assert_refused(self, self.api('GET', f"{PROMPTS}/{prompt['id']}/preview"), 404, 'not_found')

    def test_mp3_upload_is_converted_locally(self):
        converted = subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-f', 'wav', '-i', 'pipe:0', '-f', 'mp3', 'pipe:1'],
                                   input=base64.b64decode(wav_content()), check=True, capture_output=True, timeout=10)
        prompt = self.upload(filename='welcome.mp3', contentBase64=base64.b64encode(converted.stdout).decode())
        self.assertGreaterEqual(prompt['durationMs'], 1000)
        self.assertLess(prompt['durationMs'], 1500)
        encoded = self.ok('GET', f"{PROMPTS}/{prompt['id']}/preview")['contentBase64']
        self.assertEqual(base64.b64decode(encoded)[:4], b'RIFF')

    def test_invalid_audio_size_duration_filename_and_converter(self):
        original = base64.b64decode(wav_content(seconds=121, rate=1000))
        title = b'A' * 65535 + b'\0'
        metadata = b'INFOINAM' + struct.pack('<I', len(title)) + title
        chunk = b'LIST' + struct.pack('<I', len(metadata)) + metadata
        long_with_metadata = original[:4] + struct.pack('<I', len(original) + len(chunk) - 8) + original[8:12] + chunk + original[12:]
        for values in (
            {'contentBase64': 'not base64!'}, {'contentBase64': base64.b64encode(b'not audio').decode()},
            {'filename': 'welcome.m3u'}, {'name': '   '}, {'name': 'a' * 81},
            {'contentBase64': wav_content(seconds=121, rate=1000)},
            {'contentBase64': base64.b64encode(long_with_metadata).decode()},
            {'contentBase64': base64.b64encode(b'a' * (5 * 1024 * 1024 + 1)).decode()},
        ):
            with self.subTest(values=list(values)):
                assert_refused(self, self.api('POST', PROMPTS, json={'name': 'Welcome', 'filename': 'welcome.wav', 'contentBase64': wav_content(), **values}), 422, 'invalid', next(iter(values)))
        with patch('odoo.addons.liwan_telephony.models.telephony_prompt.subprocess.run', side_effect=FileNotFoundError):
            assert_refused(self, self.api('POST', PROMPTS, json={'name': 'Welcome', 'filename': 'welcome.wav', 'contentBase64': wav_content()}), 503, 'unavailable')

    def test_permission_feature_and_company_filters(self):
        prompt = self.upload()
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        for method, path, body in (
            ('GET', PROMPTS, None), ('POST', PROMPTS, {}), ('GET', f"{PROMPTS}/{prompt['id']}/preview", None),
            ('DELETE', f"{PROMPTS}/{prompt['id']}", None), ('GET', IVR, None), ('PUT', IVR, {}), ('POST', IVR + '/activate', {}),
        ):
            assert_refused(self, self.api(method, path, json=body), 403, 'forbidden')
        with self.assertRaises(AccessError):
            self.env['liwan.telephony.prompt'].with_user(self.phone_user).browse(prompt['id']).read(['content'])
        self.sign_in_branch_manager()
        self.assertEqual(self.ok('GET', PROMPTS), {'items': [], 'total': 0})
        self.assertEqual(self.ok('GET', IVR)['revision'], 0)
        assert_refused(self, self.api('GET', f"{PROMPTS}/{prompt['id']}/preview"), 404, 'not_found')
        assert_refused(self, self.api('DELETE', f"{PROMPTS}/{prompt['id']}"), 404, 'not_found')
        self.sign_in(self.manager, MANAGER_PASSWORD)
        set_feature(self, 'telephony.ivr', False)
        assert_refused(self, self.api('GET', PROMPTS), 403, 'feature_not_included')
        assert_refused(self, self.api('GET', IVR), 403, 'feature_not_included')

    def test_draft_roundtrip_optimistic_revision_and_internal_mutation_boundary(self):
        initial = self.ok('GET', IVR)
        self.assertEqual(initial, {'revision': 0, 'draft': EMPTY_CONFIG, 'active': EMPTY_CONFIG, 'pending': False})
        config = self.config(self.upload()['id'])
        saved = self.ok('PUT', IVR, {'revision': 0, 'draft': config})
        self.assertEqual(saved, {'revision': 1, 'draft': config, 'active': EMPTY_CONFIG, 'pending': False})
        assert_refused(self, self.api('PUT', IVR, json={'revision': 0, 'draft': EMPTY_CONFIG}), 409, 'conflict', 'revision')
        assert_refused(self, self.api('POST', IVR + '/activate', json={'revision': True}), 422, 'invalid', 'revision')
        with self.assertRaises(ApiError):
            self.publication().draft_id.menu_ids.write({'name': 'Tampered'})
        with self.assertRaises(ApiError):
            self.env['liwan.telephony.ivr.snapshot'].create({'company_id': self.company.id, 'ivr_id': self.publication().id})

    def test_invalid_configs_and_foreign_references(self):
        prompt = self.upload()
        branch, foreign_extension, _queue = self.make_branch()
        foreign_prompt = self.env['liwan.telephony.prompt'].with_company(branch)._liwan_upload('Other', 'other.wav', wav_content())
        config = self.config(prompt['id'])
        cases = []
        changed = copy.deepcopy(config)
        changed['menus'][0]['promptId'] = foreign_prompt.id
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['menus'][0]['options'][0]['destination'] = {'type': 'extension', 'extensionId': foreign_extension.id}
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['menus'][0]['options'] *= 2
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['menus'] *= 2
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['bindings'] *= 2
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['bindings'][0]['menuKey'] = 'missing'
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['bindings'][0]['number'] = LINE_NUMBERS[1]
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['menus'][0]['attempts'] = True
        cases.append(changed)
        changed = copy.deepcopy(config)
        changed['menus'][0]['options'][0]['destination'] = {'type': 'external', 'number': '+966511111111'}
        cases.append(changed)
        for changed in cases:
            assert_refused(self, self.api('PUT', IVR, json={'revision': 0, 'draft': changed}), 422, 'invalid', 'draft')

    def test_activation_is_after_commit_signed_and_acknowledged(self):
        queued = self.record_calls('liwan.telephony.ivr', '_liwan_queue_sync')
        config = self.config(self.upload()['id'])
        staged = self.stage(config)
        self.assertTrue(staged['pending'])
        self.assertEqual(staged['active'], EMPTY_CONFIG)
        self.assertEqual(queued, [self.publication().id])
        sent = self.acknowledge()
        self.assertEqual(len(sent), 1)
        method, url, payload, headers = sent[0]
        self.assertTrue(url.endswith(f'/routing/ivr/{self.company.id}'))
        self.assertEqual(payload['database'], self.env.cr.dbname)
        self.assertEqual(payload['menus'][0]['options'][0]['destination'], {'type': 'queue', 'target': str(self.queue.id)})
        self.assertEqual(payload['bindings'][0], {'line_id': self.line.id, 'did': LINE_NUMBERS[0], 'menu_key': 'main'})
        encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
        self.assertEqual(headers['X-Liwan-Telephony-Signature'], _liwan_sign_reverse(AGENT_KEY, headers['X-Liwan-Telephony-Timestamp'], method, f'/routing/ivr/{self.company.id}', encoded))
        status = self.ok('GET', IVR)
        self.assertFalse(status['pending'])
        self.assertEqual(status['active'], config)

    def test_failed_sync_and_lost_ack_retry_keep_the_previous_active(self):
        config = self.config(self.upload()['id'])
        self.stage(config)
        self.acknowledge()
        replacement = self.config(self.upload(name='Replacement')['id'])
        staged = self.stage(replacement)
        self.assertEqual(staged['active'], config)
        root = self.publication()
        cell_revision = root.cell_revision
        with patch.object(type(self.env['liwan.telephony.agent']), '_liwan_request', side_effect=ApiError(503, 'unavailable', 'offline')):
            root._liwan_sync()
        self.assertTrue(root.pending_id)
        retried = self.ok('POST', IVR + '/activate', {'revision': root.revision})
        self.assertTrue(retried['pending'])
        self.assertEqual(root.cell_revision, cell_revision)
        self.acknowledge(applied=False)
        self.assertEqual(root._liwan_status()['active'], replacement)
        self.assertFalse(root.pending_id)

    def test_newer_or_wrong_company_ack_never_publishes(self):
        self.stage()
        self.acknowledge(revision_delta=1)
        self.assertTrue(self.publication().pending_id)
        self.assertFalse(self.publication().active_id)
        self.acknowledge(company_delta=1)
        self.assertTrue(self.publication().pending_id)
        self.acknowledge(applied=False)
        self.assertFalse(self.publication().pending_id)

    def test_uncertain_history_is_bounded_but_retry_and_empty_withdrawal_still_work(self):
        prompt = self.upload()
        with patch('odoo.addons.liwan_telephony.models.telephony_ivr.MAX_PENDING_ACTIVATIONS', 2):
            config = self.config(prompt['id'])
            self.stage(config)
            config['menus'][0]['name'] = 'Changed'
            self.stage(config)
            root = self.publication()
            previous_cell_revision = root.cell_revision
            config['menus'][0]['name'] = 'Third'
            assert_refused(self, self.api('PUT', IVR, json={'revision': root.revision, 'draft': config}), 422, 'invalid', 'draft')
            self.ok('POST', IVR + '/activate', {'revision': root.revision})
            self.assertEqual(root.cell_revision, previous_cell_revision)
            self.stage(EMPTY_CONFIG)
            self.acknowledge()
            self.assertEqual(root._liwan_unconfirmed_count(), 0)
            self.assertEqual(root._liwan_status()['active'], EMPTY_CONFIG)

    def test_references_survive_pending_supersession_until_latest_ack(self):
        first = self.upload()
        self.stage(self.config(first['id']))
        root = self.publication()
        old_revision = int(root.cell_revision)
        second = self.upload(name='New')
        self.stage(self.config(second['id']))
        self.assertGreater(int(root.cell_revision), old_revision)
        assert_refused(self, self.api('DELETE', f"{PROMPTS}/{first['id']}"), 422, 'invalid', 'draft')
        self.acknowledge()
        self.assertEqual(self.ok('DELETE', f"{PROMPTS}/{first['id']}"), {'deleted': True, 'id': first['id']})

    def test_active_pending_and_draft_destinations_cannot_be_disabled_or_removed(self):
        prompt = self.upload()
        self.stage(self.config(prompt['id']))
        for model, record, vals in (
            ('liwan.telephony.extension', self.extension, {'active': False}),
            ('liwan.telephony.queue', self.queue, {'active': False}),
            ('liwan.telephony.line', self.line, {'active': False}),
            ('liwan.telephony.line.number', self.line.number_ids[0], {'number': '+966511111119'}),
        ):
            with self.subTest(model=model), self.assertRaises(ApiError):
                record.write(vals)
            with self.subTest(unlink=model), self.assertRaises(ApiError):
                record.unlink()
        assert_refused(self, self.api('DELETE', f"{PROMPTS}/{prompt['id']}"), 422, 'invalid', 'draft')
        self.acknowledge()
        self.stage(EMPTY_CONFIG)
        assert_refused(self, self.api('DELETE', f"{PROMPTS}/{prompt['id']}"), 422, 'invalid', 'draft')
        self.acknowledge()
        self.ok('DELETE', f"{PROMPTS}/{prompt['id']}")
        self.extension.write({'active': False})

    def test_existing_number_identity_survives_hours_flag_edits(self):
        self.stage()
        number = self.line.number_ids[0]
        original_id = number.id
        self.ok('PUT', '/api/v1/telephony/business-hours', {'timezone': 'Asia/Riyadh', 'weekly': [], 'exceptions': [], 'closedDestination': {'type': 'hangup'}})
        self.ok('PATCH', f'/api/v1/telephony/lines/{self.line.id}', {
            'numbers': [{'number': LINE_NUMBERS[0], 'destination': {'type': 'extension', 'extensionId': self.extension.id}, 'followBusinessHours': True},
                        {'number': LINE_NUMBERS[1], 'destination': None}],
        })
        self.assertEqual(self.publication().draft_id.binding_ids.number_id.id, original_id)
        self.assertTrue(number.follow_business_hours)
        self.ok('PATCH', f'/api/v1/telephony/lines/{self.line.id}', {
            'numbers': [{'number': LINE_NUMBERS[0], 'destination': {'type': 'extension', 'extensionId': self.spare_extension.id}}],
        })
        self.assertEqual(number.extension_id, self.spare_extension)
        assert_refused(self, self.api('PATCH', f'/api/v1/telephony/lines/{self.line.id}', json={
            'numbers': [{'number': LINE_NUMBERS[0], 'destination': None}],
        }), 422, 'invalid', 'draft')

    def test_active_snapshot_replay_repairs_cell_without_changing_draft_revision(self):
        self.stage()
        self.acknowledge()
        root = self.publication()
        revision, cell_revision, active_id = root.revision, root.cell_revision, root.active_id.id
        sent = self.acknowledge(applied=False)
        self.assertEqual(len(sent), 1)
        self.assertEqual((root.revision, root.cell_revision, root.active_id.id), (revision, cell_revision, active_id))
        self.assertFalse(root.pending_id)

    def test_feature_withdrawal_sends_empty_snapshot_and_preserves_saved_draft(self):
        config = self.config(self.upload()['id'])
        self.stage(config)
        self.acknowledge()
        set_feature(self, 'telephony.ivr', False)
        self.env['liwan.telephony.ivr']._liwan_resync()
        root = self.publication()
        self.assertTrue(root.pending_id)
        sent = self.acknowledge()
        self.assertEqual(sent[0][2]['menus'], [])
        self.assertEqual(sent[0][2]['bindings'], [])
        self.assertEqual(sent[0][2]['prompts'], [])
        self.assertEqual(root._liwan_status()['draft'], config)
        self.assertEqual(root._liwan_status()['active'], EMPTY_CONFIG)

    def test_upload_draft_activation_and_preview_in_both_hosting_modes(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                MembershipCase.set_mode(self, mode)
                prompt = self.upload(name=mode)
                config = self.config(prompt['id'])
                self.stage(config)
                self.acknowledge()
                self.assertEqual(self.ok('GET', IVR)['active'], config)
                self.assertTrue(self.ok('GET', f"{PROMPTS}/{prompt['id']}/preview")['contentBase64'])

    def test_feature_withdrawn_after_staging_replaces_pending_before_delivery(self):
        config = self.config(self.upload()['id'])
        self.stage(config)
        previous_revision = int(self.publication().cell_revision)
        set_feature(self, 'telephony.ivr', False)
        sent = self.acknowledge()
        self.assertEqual(sent[0][2]['menus'], [])
        self.assertGreater(sent[0][2]['revision'], previous_revision)
        self.assertEqual(self.publication()._liwan_status()['draft'], config)
        self.assertFalse(self.publication().pending_id)

    def test_the_same_menu_can_bind_provider_and_gateway_numbers(self):
        gateway = self.env['liwan.telephony.line'].create({
            'name': 'Office gateway', 'kind': 'analog_gateway',
            'number_ids': [(0, 0, {'number': '+966511112222', 'destination_type': 'extension', 'extension_id': self.extension.id})],
        })
        config = self.config(self.upload()['id'])
        config['bindings'].append({'lineId': gateway.id, 'number': '+966511112222', 'menuKey': 'main'})
        self.stage(config)
        sent = self.acknowledge()
        self.assertEqual(len(sent[0][2]['bindings']), 2)
        self.assertEqual(gateway.mode, 'b')
        self.assertEqual(self.line.mode, 'a')

    def test_reference_locks_refuse_concurrent_target_edits_before_draft_save(self):
        config = self.config(self.upload()['id'])
        with patch.object(type(self.extension), 'lock_for_update', side_effect=LockError('busy')):
            assert_refused(self, self.api('PUT', IVR, json={'revision': 0, 'draft': config}), 409, 'conflict')
        self.assertEqual(self.ok('GET', IVR)['draft'], EMPTY_CONFIG)
        self.stage(config)
        with patch.object(type(self.extension), 'lock_for_update', side_effect=LockError('busy')):
            assert_refused(self, self.api('PATCH', f'/api/v1/telephony/lines/{self.line.id}', json={
                'numbers': [{'number': LINE_NUMBERS[0], 'destination': {'type': 'extension', 'extensionId': self.spare_extension.id}}],
            }), 409, 'conflict')
        self.assertEqual(self.line.number_ids[0].extension_id, self.extension)

    def test_queue_withdrawal_withdraws_ivr_and_refuses_new_queue_assignments(self):
        config = self.config(self.upload()['id'])
        self.stage(config)
        self.acknowledge()
        set_feature(self, 'telephony.queues', False)
        sent = self.acknowledge()
        self.assertEqual(sent[0][2]['menus'], [])
        self.assertEqual(self.ok('GET', IVR)['active'], EMPTY_CONFIG)
        assert_refused(self, self.api('PATCH', f'/api/v1/telephony/lines/{self.line.id}', json={
            'numbers': [{'number': LINE_NUMBERS[0], 'destination': {'type': 'queue', 'queueId': self.queue.id}}],
        }), 403, 'feature_not_included')
        assert_refused(self, self.api('POST', IVR + '/activate', json={'revision': self.publication().revision}), 422, 'invalid', 'draft')

    def test_withdrawn_queue_direct_route_cannot_underpin_an_extension_only_menu(self):
        self.ok('PATCH', f'/api/v1/telephony/lines/{self.line.id}', {
            'numbers': [{'number': LINE_NUMBERS[0], 'destination': {'type': 'queue', 'queueId': self.queue.id}}],
        })
        config = self.config(self.upload()['id'])
        config['menus'][0]['options'] = [config['menus'][0]['options'][1]]
        self.stage(config)
        self.acknowledge()
        set_feature(self, 'telephony.queues', False)
        sent = self.acknowledge()
        self.assertEqual(sent[0][2]['menus'], [])
        assert_refused(self, self.api('PUT', IVR, json={'revision': self.publication().revision, 'draft': config}), 422, 'invalid', 'draft')

    def test_background_dependency_repair_seeds_old_company_ownership_without_hours(self):
        self.stage()
        self.set_agent()
        root = self.publication()
        sent = []
        missing = {f'/extensions/{self.extension.number}', f'/extensions/{self.spare_extension.number}', f'/queues/{self.queue.id}', f'/lines/{self.line.id}'}

        def answer(_method, url, encoded, _headers):
            path = '/' + url.split('/', 3)[3]
            body = json.loads(encoded)
            sent.append((path, body))
            if path.startswith('/routing/ivr/'):
                if missing:
                    raise urllib.error.HTTPError(url, 422, 'ownership missing', {}, None)
                return {'applied': True, 'revision': body['revision'], 'company_id': self.company.id}
            missing.discard(path)
            return {'applied': True}

        self.patch_agent(answer)
        root._liwan_sync()
        self.assertTrue(root.repair_dependencies)
        self.assertEqual(len(sent), 1)  # UI attempt does no dependency fan-out.
        with patch('odoo.addons.liwan_telephony.models.telephony_ivr.DEPENDENCY_BATCH_SIZE', 2):
            for attempt in range(5):
                root._liwan_sync(seed_dependencies=True)
                if attempt == 0:
                    checkpoint = root.dependency_cursor
                    root._liwan_sync()
                    self.assertEqual(root.dependency_cursor, checkpoint)
                if not root.pending_id:
                    break
        self.assertFalse(root.pending_id)
        self.assertFalse(missing)
        seeded = [path for path, _body in sent if not path.startswith('/routing/ivr/')]
        self.assertEqual(len(seeded), len(set(seeded)))
        line = next(body for path, body in sent if path.startswith('/lines/'))
        self.assertIsNone(line['auth_password'])
        self.assertFalse(line['generate_credentials'])

    def test_branch_manager_can_mutate_only_own_technical_fence(self):
        parent_generation = self.env['liwan.telephony.routing.fence'].search([('company_id', '=', self.company.id)]).generation
        self.sign_in_branch_manager()
        saved = self.ok('PUT', IVR, {'revision': 0, 'draft': EMPTY_CONFIG})
        self.assertEqual(saved['draft'], EMPTY_CONFIG)
        parent_fence = self.env['liwan.telephony.routing.fence'].search([('company_id', '=', self.company.id)])
        self.assertEqual(parent_fence.generation, parent_generation)
        with self.assertRaises(ApiError):
            parent_fence.write({'generation': 999})
        manager = self.env['res.users'].search([('login', '=', 'telephony_queue_branch_manager')])
        branch = manager.company_id.with_user(manager).with_context(allowed_company_ids=[manager.company_id.id])
        fences = self.env['liwan.telephony.routing.fence'].with_user(manager).with_context(allowed_company_ids=[branch.id])
        own = fences.search([('company_id', '=', branch.id)])
        fences._liwan_acquire(branch)
        with self.assertRaises(ApiError):
            own.write({'generation': 999})
        self.assertFalse(fences.search([('company_id', '=', self.company.id)]))
        with self.assertRaises(AccessError):
            branch.write({'name': 'Arbitrary company edit'})
        with self.assertRaises(ApiError):
            fences._liwan_initialize()

    def test_activation_payload_size_and_distinct_prompt_limits(self):
        config = self.config(self.upload()['id'])
        prompt_ids = [config['closedPromptId']] + [self.upload(name=f'Recording {i}')['id'] for i in range(8)]
        config['menus'] = [{**config['menus'][0], 'key': f'menu_{index}', 'promptId': prompt_id} for index, prompt_id in enumerate(prompt_ids)]
        assert_refused(self, self.api('PUT', IVR, json={'revision': 0, 'draft': config}), 422, 'invalid', 'draft')
        config = self.config(prompt_ids[0])
        self.ok('PUT', IVR, {'revision': 0, 'draft': config})
        with patch('odoo.addons.liwan_telephony.models.telephony_ivr.MAX_PAYLOAD_BYTES', 100):
            assert_refused(self, self.api('POST', IVR + '/activate', json={'revision': 1}), 422, 'invalid', 'draft')
        self.assertFalse(self.publication().pending_id)


@tagged('post_install', '-at_install', 'liwan', 'liwan_ivr')
class TestTelephonyRoutingConcurrency(TransactionCase):
    def test_committed_fence_retries_first_publication_and_hours_reference_phantoms(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'))
        company_id = self.env.ref('base.main_company').id
        context = {'allowed_company_ids': [company_id]}

        def environment(cursor):
            return api.Environment(cursor, SUPERUSER_ID, context)

        with self.registry.cursor() as setup:
            env = environment(setup)
            self.assertFalse(env['liwan.telephony.ivr'].search([('company_id', '=', company_id)]))
            self.assertFalse(env['liwan.telephony.business.hours'].search([('company_id', '=', company_id)]))
            first = env['liwan.telephony.extension'].create({'number': '84910001'})
            closed = env['liwan.telephony.extension'].create({'number': '84910002'})
            prompt = env['liwan.telephony.prompt']._liwan_upload('Concurrency fixture', 'fixture.wav', wav_content())
            first_id, closed_id, prompt_id = first.id, closed.id, prompt.id
            setup.commit()
        try:
            with self.registry.cursor() as stale_disable, self.registry.cursor() as stale_create:
                stale_disable.execute('SELECT 1')
                stale_create.execute('SELECT 1')
                with self.registry.cursor() as publishing:
                    env = environment(publishing)
                    publication = env['liwan.telephony.ivr']._liwan_current(create=True)
                    publication._liwan_save(0, {
                        'menus': [{'key': 'main', 'name': 'Main', 'promptId': prompt_id, 'timeoutSeconds': 5, 'attempts': 1,
                                   'options': [{'digit': '1', 'destination': {'type': 'extension', 'extensionId': first_id}}],
                                   'fallback': {'type': 'hangup'}}], 'bindings': [], 'closedPromptId': None,
                    })
                    publication_id = publication.id
                    publishing.commit()
                with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                    environment(stale_disable)['liwan.telephony.extension'].browse(first_id).write({'active': False})
                with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                    environment(stale_create)['liwan.telephony.ivr']._liwan_current(create=True)
            with self.registry.cursor() as retry:
                env = environment(retry)
                self.assertEqual(env['liwan.telephony.ivr']._liwan_current(create=True).id, publication_id)
                with self.assertRaises(ApiError):
                    env['liwan.telephony.extension'].browse(first_id).write({'active': False})
            with self.registry.cursor() as stale_closed:
                stale_closed.execute('SELECT 1')
                with self.registry.cursor() as saving_hours:
                    env = environment(saving_hours)
                    hours = env['liwan.telephony.business.hours'].create({
                        'closed_type': 'extension', 'closed_extension_id': closed_id,
                    })
                    hours_id = hours.id
                    saving_hours.commit()
                with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                    environment(stale_closed)['liwan.telephony.extension'].browse(closed_id).write({'active': False})
            with self.registry.cursor() as clear_hours:
                environment(clear_hours)['liwan.telephony.business.hours'].browse(hours_id).write({
                    'closed_type': 'hangup', 'closed_extension_id': False,
                })
                clear_hours.commit()
            with self.registry.cursor() as stale_hours:
                env = environment(stale_hours)
                self.assertTrue(env['liwan.telephony.extension'].browse(closed_id).active)
                with self.registry.cursor() as archiving:
                    environment(archiving)['liwan.telephony.extension'].browse(closed_id).write({'active': False})
                    archiving.commit()
                with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                    env['liwan.telephony.business.hours'].browse(hours_id).write({
                        'closed_type': 'extension', 'closed_extension_id': closed_id,
                    })
            with self.registry.cursor() as retry:
                with self.assertRaises(ApiError):
                    environment(retry)['liwan.telephony.business.hours'].browse(hours_id).write({
                        'closed_type': 'extension', 'closed_extension_id': closed_id,
                    })
        finally:
            with self.registry.cursor() as cleanup:
                env = environment(cleanup)
                publication = env['liwan.telephony.ivr'].with_context(_liwan_ivr_mutation=_IVR_TOKEN).search([('company_id', '=', company_id)])
                publication.write({'draft_id': False, 'pending_id': False, 'active_id': False})
                publication.unlink()
                env['liwan.telephony.business.hours'].search([('company_id', '=', company_id)]).unlink()
                env['liwan.telephony.extension'].browse([first_id, closed_id]).unlink()
                env['liwan.telephony.prompt'].browse(prompt_id).unlink()
                cleanup.commit()
