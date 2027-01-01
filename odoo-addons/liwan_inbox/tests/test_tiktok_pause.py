# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""TikTok's own automatic messages stop with the `inbox.tiktok` module and come back with it."""
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import mute_logger

from . import tiktok_payloads as tt
from .common import LiwanInboxCase, tiktok_grant
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.adapters import errors, tiktok
from odoo.addons.liwan_inbox.models.constants import (
    AUTOMATION_FEATURE,
    BACKOFF_MINUTES,
    INBOX_FEATURE,
    MAX_ATTEMPTS,
    TIKTOK_FEATURE,
    TIKTOK_PAUSE_CRON,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

WELCOME, QUESTION, PROMPT = 'WELCOME_MESSAGE', 'SUGGESTED_QUESTION', 'CHAT_PROMPT'
PAUSE_LOGGER = 'odoo.addons.liwan_inbox.models.tiktok_pause'
BATCH_LOGGER = 'odoo.addons.liwan_inbox.models.batch'


def refusal():
    return errors.ProviderError('auto message refused', retryable=False, code=40001)


def outage():
    return errors.ProviderError('provider unreachable: ConnectTimeout', retryable=True)


def unconfirmed():
    return errors.ProviderError('provider did not confirm the send', retryable=False, unconfirmed=True)


class FakeTikTok:
    """The operation status of each automatic message type, which only a status call changes."""

    def __init__(self):
        self.on = {WELCOME: True, QUESTION: True, PROMPT: True}
        self.calls = []
        self.fail = {}  # {(type, enabled): (error, whether TikTok carried the call out all the same)}

    def set_status(self, _credentials, auto_type, enabled):
        self.calls.append((auto_type, enabled))
        error, carried_out = self.fail.get((auto_type, enabled), (None, True))
        if carried_out:
            self.on[auto_type] = enabled
        if error:
            raise error

    def read(self, _credentials, auto_type):
        return 'ENABLE' if self.on[auto_type] else 'DISABLE', []

    @contextmanager
    def patched(self):
        with patch.object(tiktok, 'set_auto_message_status', side_effect=self.set_status), \
                patch.object(tiktok, 'get_auto_messages', side_effect=self.read), \
                patch.object(tiktok, 'update_auto_message'), mute_logger(PAUSE_LOGGER, BATCH_LOGGER):
            yield


class TikTokPauseCase(LiwanInboxCase):

    def setUp(self):
        super().setUp()
        for key in (INBOX_FEATURE, TIKTOK_FEATURE, AUTOMATION_FEATURE):
            set_probe_feature(self, key=key, enabled=True)
        self.fake = FakeTikTok()
        self.tiktok = self.make_tiktok_channel(
            welcome_enabled=True, tiktok_welcome_id='am-welcome', tiktok_questions_enabled=True, tiktok_prompts_enabled=True,
        )
        self.question = self.env['liwan.inbox.tiktok.shortcut'].create({
            'channel_id': self.tiktok.id, 'kind': 'question', 'question': 'Open?', 'answer': 'Yes',
            'provider_id': 'am-question', 'audit': 'approved',
        })

    def module(self, enabled):
        set_probe_feature(self, key=TIKTOK_FEATURE, enabled=enabled, retained=not enabled)

    def run_cron(self):
        """One cron run; returns the status calls it made."""
        made = len(self.fake.calls)
        with self.fake.patched():
            self.env['liwan.inbox.tiktok.pause']._liwan_run_pauses()
        self.env.invalidate_all()
        return self.fake.calls[made:]

    def pauses(self):
        self.env.invalidate_all()
        return {pause.auto_type: pause for pause in self.tiktok.tiktok_pause_ids}

    def states(self):
        return {auto_type: pause.state for auto_type, pause in self.pauses().items()}

    def due(self):
        self.tiktok.tiktok_pause_ids.write({'next_attempt_at': fields.Datetime.now() - timedelta(minutes=1)})

    def stop(self):
        self.module(False)
        self.run_cron()

    def triggers(self):
        return self.env['ir.cron.trigger'].search_count([('cron_id', '=', self.env.ref(TIKTOK_PAUSE_CRON).id)])

    def make_demo(self):
        self.set_mode('saas')
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'is_demo': True})

    def switches(self):
        self.env.invalidate_all()
        return self.tiktok.welcome_enabled, self.tiktok.tiktok_questions_enabled, self.tiktok.tiktok_prompts_enabled


@tagged('post_install', '-at_install', 'liwan')
class TestTikTokPause(TikTokPauseCase):

    def test_the_module_stops_and_restores_what_tiktok_sends(self):
        self.assertEqual(self.run_cron(), [], 'nothing to do while the module is on')
        self.module(False)
        self.assertEqual(self.run_cron(), [(WELCOME, False), (QUESTION, False), (PROMPT, False)])
        self.assertEqual(self.states(), dict.fromkeys(('welcome', 'question', 'prompt'), 'stopped'))
        self.assertEqual(self.switches(), (True, True, True), "the switches stay the tenant's choice")
        self.assertEqual(self.run_cron(), [], 'a stopped type is not called for again')
        self.module(True)
        self.assertEqual(self.run_cron(), [(WELCOME, True), (QUESTION, True), (PROMPT, True)])
        self.assertEqual((self.states(), self.switches()), ({}, (True, True, True)))
        # Enabling the kind disabled its items, so each is created again.
        self.assertEqual((self.question.provider_id, self.question.audit), (False, 'draft'))

    def test_a_move_to_the_reply_package_stops_the_messages(self):
        """The package leaves automation out together with TikTok: the stop needs neither module."""
        definitions = {item['key']: item for item in self.env['liwan.feature.registry']._liwan_feature_definitions()}
        packages = {package['id']: package['features'] for package in definitions[INBOX_FEATURE]['presets']}
        modules = [key for key, item in definitions.items() if item.get('parent') == INBOX_FEATURE]
        profile = self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True})

        def move(package):
            profile.write({'features': {**profile.features, **{key: key in packages[package] for key in modules}}})

        for package in ('selling', 'full'):
            with self.subTest(package=package):
                move(package)
                self.run_cron()
                self.assertEqual((self.states(), self.fake.on[WELCOME]), ({}, True))
                move('reply')
                self.assertFalse(profile.features[AUTOMATION_FEATURE] or profile.features[TIKTOK_FEATURE])
                self.run_cron()
                self.assertEqual((self.states()['welcome'], self.fake.on[WELCOME]), ('stopped', False))

    def test_only_what_tiktok_may_send_is_stopped(self):
        self.tiktok.write({'tiktok_prompts_enabled': False})
        self.env.cr.execute('UPDATE liwan_inbox_channel SET welcome_enabled = false WHERE id = %s', [self.tiktok.id])
        self.env.invalidate_all()
        self.module(False)
        self.assertEqual(self.run_cron(), [(QUESTION, False)])

    def test_items_of_a_kind_the_tenant_has_off_are_stopped_once_and_never_restored(self):
        self.tiktok.write({'tiktok_questions_enabled': False, 'tiktok_prompts_enabled': False})
        self.module(False)
        self.assertEqual(self.run_cron(), [(WELCOME, False), (QUESTION, False)])
        self.assertEqual(self.run_cron(), [])
        self.assertEqual([pause.auto_type for pause in self.tiktok._liwan_tiktok_shown_pauses()], ['welcome'])
        self.module(True)
        self.assertEqual(self.run_cron(), [(WELCOME, True)])
        self.assertEqual((self.states(), self.question.provider_id), ({}, 'am-question'))

    def test_an_unpaid_tenant_keeps_its_messages(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.set_mode('saas')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        self.assertEqual((self.run_cron(), self.states()), ([], {}))

    def test_a_restore_waits_for_an_active_tenant(self):
        self.stop()
        self.module(True)
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', return_value=False):
            self.assertEqual(self.run_cron(), [])
        self.assertEqual(set(self.states().values()), {'restoring'})
        self.assertEqual(len(self.run_cron()), 3)

    def test_a_demo_calls_nobody(self):
        self.module(False)
        self.make_demo()
        with patch.object(requests, 'request') as request:
            self.env['liwan.inbox.tiktok.pause']._liwan_run_pauses()
        request.assert_not_called()
        self.assertEqual(self.states(), {})

    def test_a_failed_stop_is_retried_quickly_then_daily(self):
        self.fake.fail[WELCOME, False] = (refusal(), False)
        self.module(False)
        self.assertEqual(len(self.run_cron()), 3, 'one refusal does not hold the others back')
        self.assertEqual(self.states(), {'welcome': 'stopping', 'question': 'stopped', 'prompt': 'stopped'})
        for attempt in range(1, MAX_ATTEMPTS + 2):
            pause = self.pauses()['welcome']
            self.assertEqual((pause.attempts, pause.error), (attempt, 'auto message refused'))
            delay = timedelta(minutes=BACKOFF_MINUTES[attempt - 1]) if attempt < MAX_ATTEMPTS else timedelta(days=1)
            self.assertAlmostEqual(pause.next_attempt_at, fields.Datetime.now() + delay, delta=timedelta(seconds=30))
            self.assertEqual(self.run_cron(), [], 'the next attempt is not due yet')
            self.due()
            self.assertEqual(self.run_cron(), [(WELCOME, False)])
        self.fake.fail.clear()
        self.due()
        self.run_cron()
        pause = self.pauses()['welcome']
        self.assertEqual((pause.state, pause.attempts, pause.error, pause.next_attempt_at), ('stopped', 0, False, False))

    def test_connecting_the_account_again_retries_at_once(self):
        now, connection = fields.Datetime.now(), self.tiktok.connection_id
        self.module(False)
        self.fake.fail = {(auto_type, False): (refusal(), False) for auto_type in (WELCOME, QUESTION, PROMPT)}
        self.run_cron()
        connection.last_checked = now - timedelta(hours=2)
        # The last attempt failed an hour ago and the daily one is next.
        self.tiktok.tiktok_pause_ids.write({'attempts': MAX_ATTEMPTS, 'next_attempt_at': now + timedelta(hours=23)})
        self.assertEqual(self.run_cron(), [])
        connection._liwan_oauth_store(tiktok_grant())
        self.fake.fail.clear()
        self.assertEqual(self.run_cron(), [(WELCOME, False), (QUESTION, False), (PROMPT, False)])

    def test_a_lost_connection_is_shown_on_the_row(self):
        self.tiktok.connection_id.write({'state': 'disabled'})
        self.module(False)
        self.assertEqual(self.run_cron(), [])
        self.assertIn('disabled', self.pauses()['welcome'].error)

    def test_a_stop_that_never_passed_is_dropped_when_the_module_is_back(self):
        self.fake.fail = {(auto_type, False): (outage(), False) for auto_type in (WELCOME, QUESTION, PROMPT)}
        self.stop()
        self.assertEqual(set(self.states().values()), {'stopping'})
        self.module(True)
        self.assertEqual(self.run_cron(), [], 'TikTok still has every type on')
        self.assertEqual((self.states(), self.question.provider_id), ({}, 'am-question'))

    def test_a_module_switched_off_again_overtakes_the_restore(self):
        self.stop()
        self.module(True)
        self.fake.fail[WELCOME, True] = (refusal(), False)
        self.run_cron()
        self.assertEqual(self.states(), {'welcome': 'restoring'})
        self.assertEqual(self.pauses()['welcome'].error, 'auto message refused')
        self.module(False)
        self.assertEqual(self.run_cron(), [(WELCOME, False), (QUESTION, False), (PROMPT, False)])
        self.assertEqual(set(self.states().values()), {'stopped'})

    def test_a_module_switched_back_on_during_the_run_stops_the_run(self):
        self.module(False)
        status = self.fake.set_status

        def switch_on(*args):
            status(*args)
            self.module(True)

        with patch.object(self.fake, 'set_status', switch_on):
            self.assertEqual(self.run_cron(), [(WELCOME, False)])
        self.assertEqual(self.states(), {'welcome': 'stopped', 'question': 'stopping', 'prompt': 'stopping'})

    def test_an_enable_without_an_answer_still_creates_the_items_again(self):
        """TikTok enabled the kind, which disabled its items, but the answer was lost: the next run finds it enabled."""
        self.stop()
        self.module(True)
        self.fake.fail[QUESTION, True] = (unconfirmed(), True)
        self.run_cron()
        self.assertEqual(self.states(), {'question': 'restoring'})
        self.assertEqual((self.question.provider_id, self.question.audit), (False, 'draft'))
        self.due()
        self.assertEqual((self.run_cron(), self.states()), ([], {}))

    def test_a_refused_enable_keeps_the_items(self):
        self.stop()
        self.module(True)
        self.fake.fail[QUESTION, True] = (refusal(), False)
        self.run_cron()
        self.assertEqual((self.question.provider_id, self.question.audit), ('am-question', 'approved'))

    def test_tiktoks_status_of_a_paused_type_never_replaces_the_switch(self):
        self.stop()
        self.module(True)
        with self.fake.patched():
            self.tiktok._liwan_tiktok_refresh_audit()
            self.assertEqual(self.switches(), (True, True, True))
            self.tiktok.tiktok_pause_ids.unlink()
            self.tiktok._liwan_tiktok_refresh_audit()
        self.assertEqual(self.switches(), (True, False, False))

    def test_a_change_of_the_features_wakes_the_cron(self):
        profile = self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True})
        before = self.triggers()
        with patch.object(requests, 'request') as request:
            self.module(False)
        request.assert_not_called()
        self.assertEqual(self.triggers(), before + 1)
        profile.write({'terminology': {}})
        self.assertEqual(self.triggers(), before + 1)


@tagged('post_install', '-at_install', 'liwan')
class TestTikTokPauseRequests(TikTokPauseCase):

    def setUp(self):
        super().setUp()
        self.login(self.manager)
        self.path = f'/api/v1/inbox/channels/{self.tiktok.id}'

    def test_the_channel_names_its_pauses(self):
        self.assertEqual(self.get(self.path).json()['tiktok_pauses'], [])
        self.assertEqual(self.get(f'/api/v1/inbox/channels/{self.channel.id}').json()['tiktok_pauses'], [])
        self.fake.fail[QUESTION, False] = (refusal(), False)
        self.stop()
        self.assertEqual(self.get(self.path).json()['tiktok_pauses'], [
            {'type': 'welcome', 'state': 'stopped', 'error': None},
            {'type': 'question', 'state': 'stopping', 'error': 'auto message refused'},
            {'type': 'prompt', 'state': 'stopped', 'error': None},
        ])

    def test_a_manual_switch_off_ends_the_pause(self):
        self.stop()
        # Automation alone does not read the account's token, so this user holds the templates capability too, never channels.
        automation = self._capability_user('inbox_automation_only', 'inbox.automation.manage')
        self.env['liwan.access.service']._liwan_replace_assignments(automation, [
            {'role_id': role.id, 'company_id': self.env.company.id}
            for role in (automation | self.templates_only).liwan_access_assignment_ids.role_id
        ])
        with self.fake.patched():
            response = self.api('POST', f'{self.path}/tiktok/shortcuts/enable', {'kind': 'prompt', 'enabled': False})
            self.assertEqual(response.status_code, 200, response.text)
            self.login(automation)
            response = self.api('PATCH', f'{self.path}/automation', {'welcome': {'enabled': False}})
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.states(), {'question': 'stopped'})
        self.module(True)
        self.assertEqual(self.run_cron(), [(QUESTION, True)], 'what the tenant switched off does not come back')

    def test_a_refused_manual_switch_off_keeps_the_pause(self):
        self.stop()
        self.fake.fail[PROMPT, False] = (refusal(), False)
        with self.fake.patched():
            response = self.api('POST', f'{self.path}/tiktok/shortcuts/enable', {'kind': 'prompt', 'enabled': False})
        self.assertError(response, 422, 'invalid')
        self.assertEqual(self.states()['prompt'], 'stopped')

    def save_welcome(self, **block):
        with self.fake.patched():
            return self.api('PATCH', f'{self.path}/automation', {'welcome': block})

    def switch_welcome_off(self):
        self.env['liwan.inbox.auto.message'].create({'purpose': 'welcome', 'channel_id': self.tiktok.id, 'body': 'Welcome'})
        self.assertEqual(self.save_welcome(enabled=False).status_code, 200)
        self.assertEqual((self.switches()[0], self.fake.on[WELCOME], self.states()), (False, False, {}))

    def test_a_welcome_switched_off_and_on_is_sent_again(self):
        """TikTok keeps the type as the last status call left it: updating the item alone would leave the welcome off."""
        self.switch_welcome_off()
        calls = len(self.fake.calls)
        response = self.save_welcome(enabled=True, content={'body': 'Hello'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.fake.calls[calls:], [], 'the type is switched on after the change is stored')
        self.assertEqual((self.switches()[0], self.states()), (True, {'welcome': 'restoring'}))
        self.assertEqual(self.run_cron(), [(WELCOME, True)])
        self.assertEqual((self.states(), self.fake.on[WELCOME]), ({}, True))

    def test_a_refused_text_leaves_the_welcome_off_on_both_sides(self):
        self.switch_welcome_off()
        with self.fake.patched(), patch.object(tiktok, 'update_auto_message', side_effect=refusal()):
            response = self.api('PATCH', f'{self.path}/automation', {'welcome': {'enabled': True, 'content': {'body': 'Hello'}}})
        self.assertError(response, 422, 'invalid')
        self.run_cron()
        self.assertEqual((self.switches()[0], self.fake.on[WELCOME], self.states()), (False, False, {}))

    def test_a_switch_on_without_an_answer_ends_on_on_both_sides(self):
        self.switch_welcome_off()
        self.fake.fail[WELCOME, True] = (unconfirmed(), True)
        response = self.save_welcome(enabled=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.run_cron()
        self.assertEqual(self.pauses()['welcome'].error, 'provider did not confirm the send')
        self.fake.fail.clear()
        self.due()
        self.run_cron()
        self.assertEqual((self.switches()[0], self.fake.on[WELCOME], self.states()), (True, True, {}))

    def test_a_demo_switches_the_welcome_without_calling_anybody(self):
        self.make_demo()
        with patch.object(requests, 'request') as request:
            for enabled in (False, True):
                self.tiktok.welcome_enabled = enabled
                self.env['liwan.inbox.tiktok.pause']._liwan_run_pauses()
                self.assertEqual((self.switches()[0], self.states()), (enabled, {}))
        request.assert_not_called()

    def test_a_deletion_tiktok_refuses_halfway_restores_the_rest(self):
        self.fake.fail[QUESTION, False] = (refusal(), False)
        before = self.triggers()
        with self.fake.patched():
            response = self.api('DELETE', self.path)
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json()['details'], {'reason': 'inbox_tiktok_auto_message_refused'})
        self.assertEqual((self.states(), self.fake.on[WELCOME]), ({'welcome': 'stopped'}, False))
        self.assertEqual(self.triggers(), before + 1, 'the cron restores it at once')
        self.run_cron()
        self.assertEqual((self.states(), self.fake.on[WELCOME]), ({}, True))

    def test_a_deletion_refused_halfway_with_the_module_off_keeps_one_row_a_type(self):
        self.stop()
        self.fake.fail[PROMPT, False] = (outage(), False)
        with self.fake.patched():
            self.assertError(self.api('DELETE', self.path), 422, 'invalid')
        # Whether TikTok took the last call is unknown, so the cron makes it again.
        self.assertEqual(self.states(), {'welcome': 'stopped', 'question': 'stopped', 'prompt': 'restoring'})
        self.fake.fail.clear()
        self.assertEqual(self.run_cron(), [(PROMPT, False)])
        self.assertEqual(self.states(), dict.fromkeys(('welcome', 'question', 'prompt'), 'stopped'))

    def test_a_deletion_takes_the_pauses_with_it(self):
        self.stop()
        pauses = self.tiktok.tiktok_pause_ids
        self.assertEqual(len(pauses), 3)
        with self.fake.patched():
            self.assertEqual(self.api('DELETE', self.path).status_code, 204)
        self.env.invalidate_all()
        self.assertFalse(self.tiktok.exists() or pauses.exists())

    def test_a_deletion_without_an_answer_restores_what_tiktok_switched_off(self):
        self.fake.fail[WELCOME, False] = (unconfirmed(), True)
        with self.fake.patched():
            self.assertError(self.api('DELETE', self.path), 422, 'invalid')
        self.assertEqual((self.states(), self.switches()[0], self.fake.on[WELCOME]), ({'welcome': 'restoring'}, True, False))
        self.run_cron()
        self.assertEqual((self.states(), self.fake.on[WELCOME]), ({}, True))

    def test_only_a_definite_refusal_lets_a_marked_account_go(self):
        self.tiktok.connection_id.write({'state': 'error'})
        for failure in (outage(), unconfirmed()):
            self.fake.fail[WELCOME, False] = (failure, False)
            with self.subTest(failure=str(failure)), self.fake.patched():
                self.assertError(self.api('DELETE', self.path), 422, 'invalid')
                self.env.invalidate_all()
                self.assertTrue(self.tiktok.exists())
        self.fake.fail[WELCOME, False] = (refusal(), False)
        with self.fake.patched():
            self.assertEqual(self.api('DELETE', self.path).status_code, 204)
        self.assertFalse(self.tiktok.exists())

    def test_the_rows_stay_in_their_company(self):
        other = self.env['res.company'].create({'name': 'Other tenant'})
        channel = self.make_tiktok_channel(f'{tt.BUSINESS_ID}-other', owner_company_id=other.id, tiktok_prompts_enabled=True)
        self.stop()
        Pause = self.env['liwan.inbox.tiktok.pause']
        self.assertEqual(Pause.search([('channel_id', '=', channel.id)]).company_id, other)
        self.assertEqual(Pause.with_user(self.manager).search([]), self.tiktok.tiktok_pause_ids)
        with self.assertRaises(AccessError):
            Pause.with_user(self.reader_only).search([])
