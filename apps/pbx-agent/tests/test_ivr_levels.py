"""Multilevel IVR validates every path and keeps calls on their original activation."""
import base64
import copy
import json
import os
import unittest

import test_ivr as ivr_tests
from pydantic import ValidationError
from test_ivr import ivr_payload, seed


def nested_payload(count=5):
    menus = []
    for index in range(count):
        menu = copy.deepcopy(ivr_payload()['menus'][0])
        menu.update(key=f'level_{index}', timeout_seconds=2 + index, attempts=1 + index % 3)
        if index + 1 < count:
            menu['options'][0]['destination'] = {'type': 'menu', 'target': f'level_{index + 1}'}
        menus.append(menu)
    return ivr_payload(menus=menus, bindings=[{'line_id': 9, 'did': '+966112223333', 'menu_key': 'level_0'}])


class IvrGraphTest(unittest.TestCase):
    def test_five_levels_and_shared_dag_are_valid(self):
        from pbx_agent.ivr import IvrRequest
        payload = nested_payload()
        payload['menus'][0]['options'].append({'digit': '2', 'destination': {'type': 'menu', 'target': 'level_3'}})
        self.assertEqual(len(IvrRequest.model_validate(payload).menus), 5)

    def test_unknown_cycles_unbound_deep_paths_and_menu_fallback_fail(self):
        from pbx_agent.ivr import IvrRequest
        cases = [nested_payload(6)]
        for target in ('missing', 'level_0', 'level_1'):
            payload = nested_payload(3)
            payload['menus'][2]['options'][0]['destination'] = {'type': 'menu', 'target': target}
            cases.append(payload)
        unbound = nested_payload(6)
        unbound['bindings'] = []
        cases.append(unbound)
        fallback = nested_payload(2)
        fallback['menus'][0]['fallback'] = {'type': 'menu', 'target': 'level_1'}
        cases.append(fallback)
        # Sharing a tail must still check the longer incoming path.
        shared = nested_payload(6)
        shared['menus'][0]['options'].insert(0, {'digit': '2', 'destination': {'type': 'menu', 'target': 'level_4'}})
        cases.append(shared)
        for payload in cases:
            with self.subTest(menus=len(payload['menus'])), self.assertRaises(ValidationError):
                IvrRequest.model_validate(payload)


class IvrLevelsRouteTest(unittest.TestCase):
    setUp = ivr_tests.IvrRoutesTest.setUp
    put = ivr_tests.IvrRoutesTest.put

    def test_signed_nested_snapshot_checks_leaf_company_and_accepts_internal_menu_keys(self):
        seed(self.store)
        self.assertEqual(self.put(nested_payload()).status_code, 200)
        self.store.set_extension_active('acme', extension='1001', active=True, company_id=2)
        self.assertEqual(self.put(nested_payload()).status_code, 422)


class IvrLevelsIngressTest(unittest.TestCase):
    setUp = ivr_tests.IvrIngressTest.setUp
    activate = ivr_tests.IvrIngressTest.activate
    render = ivr_tests.IvrIngressTest.render
    continuation = ivr_tests.IvrIngressTest.continuation

    def start(self):
        seed(self.store)
        payload = nested_payload()
        self.activate(**{key: value for key, value in payload.items() if key not in ('database', 'revision')})
        return self.render()

    def test_all_five_prompts_keep_original_revision_retry_settings_and_compact_tokens(self):
        actions = self.start()
        self.activate(revision=2, menus=[], bindings=[], prompts=[])
        for index in range(5):
            collect = next(data for app, data in actions if app == 'play_and_get_digits')
            self.assertTrue(collect.startswith(f'1 1 {1 + index % 3} {(2 + index) * 1000} # '))
            token = next(data.split('=', 1)[1] for app, data in actions if data.startswith('liwan_ivr_token='))
            self.assertLess(len(token), 1024)
            body = json.loads(base64.urlsafe_b64decode(token.split('.')[0] + '=' * (-len(token.split('.')[0]) % 4)))
            self.assertEqual(body['revision'], 1)
            self.assertEqual(body['depth'], index + 1)
            self.assertEqual(body['exp'], 1700003600)
            self.now += 450
            actions = self.continuation(actions)
            self.assertIn(('sched_cancel', 'liwan_ivr_${uuid}'), actions)
            if index < 4:
                self.assertFalse(any(app in {'bridge', 'record_session', 'answer'} for app, _ in actions))
        self.assertIn(('bridge', 'user/1001@acme.example.test'), actions)
        self.assertIn(('export', 'liwan_direction=in'), actions)

    def test_invalid_digit_and_missing_submenu_audio_use_that_menus_fallback(self):
        actions = self.start()
        self.assertIn(('hangup', 'NORMAL_CLEARING'), self.continuation(actions, '9'))
        for path in self.settings.ivr_media_dir.rglob('*.wav'):
            path.unlink()
        self.assertIn(('hangup', 'NORMAL_CLEARING'), self.continuation(actions))

    def test_existing_active_snapshot_without_metadata_is_upgraded_from_validated_database_row(self):
        from pbx_agent.ivr import PromptMedia
        seed(self.store)
        self.activate()
        for path in self.settings.ivr_media_dir.rglob('*.json'):
            path.unlink()
        actions = self.render()
        self.assertTrue(any(app == 'play_and_get_digits' for app, _ in actions))
        self.assertIn(('bridge', 'user/1001@acme.example.test'), self.continuation(actions))
        row = self.store.get_ivr('acme', company_id=1)
        media = PromptMedia(self.settings.ivr_media_dir)
        for path in self.settings.ivr_media_dir.rglob('*.json'):
            path.unlink()
        self.assertIsNone(media.retain(row, now=self.now, is_purged=lambda _: True))
        self.assertEqual(list(self.settings.ivr_media_dir.rglob('*.json')), [])
        media.purge('acme')
        self.assertIsNone(media.retain(row, now=self.now))
        self.assertFalse((self.settings.ivr_media_dir / 'acme').exists())

    def test_expired_or_modified_depth_and_lost_retained_snapshot_fail_closed(self):
        actions = self.start()
        token = next(data.split('=', 1)[1] for app, data in actions if data.startswith('liwan_ivr_token='))
        encoded, signature = token.split('.')
        body = json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
        body['depth'] = 1
        body['menu'] = 'level_4'
        tampered = base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip('=') + '.' + signature
        self.assertEqual(self.continuation(actions, variable_liwan_ivr_token=tampered), [])
        self.now += 3600
        self.assertEqual(self.continuation(actions), [])
        self.now -= 3600
        snapshots = list(self.settings.ivr_media_dir.rglob('*.json'))
        self.assertTrue(snapshots)
        for path in snapshots:
            path.unlink()
        self.assertEqual(self.continuation(actions), [])

    def test_retained_graph_and_its_audio_are_collected_after_fixed_call_lifetime(self):
        from pbx_agent.ivr import PromptMedia
        actions = self.start()
        self.activate(revision=2, menus=[], bindings=[], prompts=[])
        for path in self.settings.ivr_media_dir.rglob('*'):
            if path.is_file():
                os.utime(path, (self.now, self.now))
        media = PromptMedia(self.settings.ivr_media_dir)
        media.sweep(self.store, 'acme', now=self.now + 3599)
        self.now += 3599
        self.assertTrue(any(app == 'play_and_get_digits' for app, _ in self.continuation(actions)))
        media.sweep(self.store, 'acme', now=self.now + 2)
        self.assertEqual(list(self.settings.ivr_media_dir.rglob('*.wav')), [])
        remaining = list(self.settings.ivr_media_dir.rglob('*.json'))
        self.assertEqual(len(remaining), 1)
        self.assertEqual(json.loads(remaining[0].read_text())['revision'], 2)
