"""Isolated checks of the deletion arm effect: a temporary state directory, a fake clock, no gate and no network."""
from __future__ import annotations

import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.shared_saas_lifecycle import deletion_ledger as ledger
from tools.shared_saas_lifecycle import tenant_deletion_arm_effect as effect
from tools.shared_saas_lifecycle.odoo_effect import EffectError

REQUEST_ID = '687674dc-5789-4a99-b151-12d69f010cc3'
OTHER_REQUEST_ID = '1b4e28ba-2fa1-41d2-883f-0016d3cca427'
CONTROL_TENANT_ID = '3f2b8c1e-5d4a-4e6f-9a7b-0c1d2e3f4a5b'
HOUR = 3600
NOW = 1_800_000_000


class Case(unittest.TestCase):
    def setUp(self):
        self.state = Path(os.path.realpath(tempfile.mkdtemp(prefix='liwan-arm-test-')))
        self.addCleanup(shutil.rmtree, self.state, ignore_errors=True)
        self.now = NOW
        self.environ = {}

    def request(self, operation='arm', tenant='acme', **over):
        body = {'schemaVersion': 1, 'operation': operation, 'tenantId': tenant, 'requestId': REQUEST_ID, 'config': {'stateDir': str(self.state)}}
        if operation != 'disarm':
            body.update({'controlTenantId': CONTROL_TENANT_ID, 'database': 'liwan_' + tenant.replace('-', '_'), 'offsitePrefix': tenant})
        body.update(over)
        return body

    def run_effect(self, request):
        return effect.execute(request, clock=lambda: self.now, environ=self.environ)

    def arm(self, tenant='acme', **over):
        return self.run_effect(self.request('arm', tenant, **over))

    def status(self, tenant='acme', **over):
        return self.run_effect(self.request('status', tenant, **over))

    def code(self, request):
        with self.assertRaises(EffectError) as raised:
            self.run_effect(request)
        return str(raised.exception)

    def stored(self, tenant='acme'):
        return ledger.read(str(self.state), tenant, os.geteuid())


class ArmTests(Case):
    def test_it_writes_the_entry_with_the_gates_own_clock_and_answers_the_three_times(self):
        result = self.arm()
        self.assertEqual({'state': 'armed', 'armedAt': NOW, 'matureAt': NOW + 72 * HOUR, 'expiresAt': NOW + (72 + 336) * HOUR}, result)
        self.assertEqual({'schemaVersion': 1, 'requestId': REQUEST_ID, 'controlTenantId': CONTROL_TENANT_ID, 'tenantId': 'acme', 'database': 'liwan_acme',
                          'offsitePrefix': 'acme', 'armedAt': NOW}, self.stored())
        self.assertEqual(0o600, stat.S_IMODE(os.lstat(self.state / 'deletion-ledger' / 'acme.json').st_mode))

    def test_the_request_cannot_set_the_time(self):
        self.assertEqual('request_invalid', self.code(self.request('arm', armedAt=1)))
        self.assertEqual(NOW, self.arm()['armedAt'])

    def test_the_same_request_again_changes_nothing_and_does_not_restart_the_clock(self):
        self.arm()
        self.now += 10 * HOUR
        self.assertEqual({'state': 'already_armed', 'armedAt': NOW, 'matureAt': NOW + 72 * HOUR, 'expiresAt': NOW + (72 + 336) * HOUR}, self.arm())
        self.assertEqual(NOW, self.stored()['armedAt'])

    def test_another_request_id_replaces_the_entry_and_restarts_the_clock(self):
        self.arm()
        self.now += 10 * HOUR
        result = self.arm(requestId=OTHER_REQUEST_ID)
        self.assertEqual(('armed', NOW + 10 * HOUR), (result['state'], result['armedAt']))
        self.assertEqual(OTHER_REQUEST_ID, self.stored()['requestId'])

    def test_other_bindings_for_the_same_request_replace_the_entry_and_restart_the_clock(self):
        self.arm()
        self.now += HOUR
        self.assertEqual('armed', self.arm(database='liwan_other')['state'])
        self.assertEqual(('liwan_other', NOW + HOUR), (self.stored()['database'], self.stored()['armedAt']))

    def test_an_entry_past_its_ttl_is_replaced_even_for_the_same_request(self):
        self.arm()
        self.now += (72 + 336) * HOUR
        self.assertEqual(('armed', self.now), tuple(self.arm()[key] for key in ('state', 'armedAt')))

    def test_the_cap_refuses_the_next_tenant_and_not_a_tenant_already_armed(self):
        for tenant in ('one', 'two', 'three'):
            self.arm(tenant)
        self.assertEqual('deletion_arm_limit', self.code(self.request('arm', 'four')))
        self.assertIsNone(self.stored('four'))
        self.assertEqual('already_armed', self.arm('one')['state'])
        self.assertEqual('armed', self.arm('one', requestId=OTHER_REQUEST_ID)['state'])  # a re-arm of a counted tenant needs no new slot

    def test_a_disarm_frees_a_slot_and_so_does_an_entry_past_its_ttl(self):
        for tenant in ('one', 'two', 'three'):
            self.arm(tenant)
        self.run_effect(self.request('disarm', 'two'))
        self.assertEqual('armed', self.arm('four')['state'])
        self.now += (72 + 336) * HOUR  # all four are dead now
        self.assertEqual('armed', self.arm('five')['state'])
        self.assertEqual(['five'], sorted(entry['tenantId'] for entry in ledger.read_all(str(self.state), os.geteuid())))

    def test_the_cap_is_a_setting(self):
        self.environ[ledger.MAX_ARMED_ENV] = '1'
        self.arm('one')
        self.assertEqual('deletion_arm_limit', self.code(self.request('arm', 'two')))
        self.environ[ledger.MAX_ARMED_ENV] = '2'
        self.assertEqual('armed', self.arm('two')['state'])

    def test_the_delay_and_the_ttl_are_settings(self):
        self.environ.update({ledger.ARM_HOURS_ENV: '5', ledger.ARM_TTL_HOURS_ENV: '9'})
        self.assertEqual((NOW + 5 * HOUR, NOW + 9 * HOUR), (self.arm()['matureAt'], self.arm()['expiresAt']))

    def test_it_works_with_no_deletion_flag_and_never_asks_for_a_permit(self):
        # the effect has no permit seam at all and reads nothing but its three settings
        self.assertEqual('armed', self.arm()['state'])
        self.assertFalse(hasattr(effect, 'permit'))


class DisarmTests(Case):
    def test_it_removes_the_entry_of_that_request(self):
        self.arm()
        self.assertEqual({'state': 'disarmed'}, self.run_effect(self.request('disarm')))
        self.assertIsNone(self.stored())
        self.assertEqual({'state': 'absent'}, self.run_effect(self.request('disarm')))

    def test_another_requests_entry_is_left_alone(self):
        self.arm(requestId=OTHER_REQUEST_ID)
        self.assertEqual({'state': 'absent'}, self.run_effect(self.request('disarm')))
        self.assertEqual(OTHER_REQUEST_ID, self.stored()['requestId'])

    def test_it_works_before_anything_was_ever_armed(self):
        self.assertEqual({'state': 'absent'}, self.run_effect(self.request('disarm')))

    def test_after_a_disarm_the_status_is_unarmed(self):
        self.arm()
        self.run_effect(self.request('disarm'))
        self.assertEqual({'state': 'unarmed'}, self.status())


class StatusTests(Case):
    def test_no_entry_is_unarmed_and_nothing_is_written(self):
        self.assertEqual({'state': 'unarmed'}, self.status())
        self.assertFalse((self.state / 'deletion-ledger').exists())

    def test_an_entry_that_has_not_matured_is_maturing_with_its_times(self):
        self.arm()
        self.now += 71 * HOUR
        self.assertEqual({'state': 'maturing', 'armedAt': NOW, 'matureAt': NOW + 72 * HOUR, 'expiresAt': NOW + (72 + 336) * HOUR}, self.status())

    def test_a_matured_entry_is_armed(self):
        self.arm()
        self.now += 72 * HOUR
        self.assertEqual({'state': 'armed', 'armedAt': NOW, 'matureAt': NOW + 72 * HOUR, 'expiresAt': NOW + (72 + 336) * HOUR}, self.status())

    def test_an_entry_past_its_ttl_is_unarmed_without_times(self):
        self.arm()
        self.now += (72 + 336) * HOUR
        self.assertEqual({'state': 'unarmed'}, self.status())

    def test_an_entry_that_differs_from_the_request_is_a_mismatch_with_its_times(self):
        self.arm()
        self.now += 80 * HOUR
        for key, value in (('requestId', OTHER_REQUEST_ID), ('database', 'liwan_other'), ('controlTenantId', OTHER_REQUEST_ID), ('offsitePrefix', 'other')):
            with self.subTest(key=key):
                self.assertEqual({'state': 'mismatch', 'armedAt': NOW, 'matureAt': NOW + 72 * HOUR, 'expiresAt': NOW + (72 + 336) * HOUR},
                                 self.status(**{key: value}))

    def test_it_answers_what_the_gate_would_decide(self):
        # the same decision function: a status of `armed` is a request the gate lets through
        self.arm()
        for hours, state in ((0, 'maturing'), (71, 'maturing'), (72, 'armed'), (407, 'armed'), (408, 'unarmed')):
            self.now = NOW + hours * HOUR
            with self.subTest(hours=hours):
                self.assertEqual(state, self.status()['state'])
                try:
                    ledger.check(self.stored(), {'tenantId': 'acme', 'database': 'liwan_acme'}, self.now, ledger.settings({}))
                    decided = 'armed'
                except ledger.LedgerError as error:
                    decided = {'deletion_unarmed': 'unarmed', 'deletion_arm_maturing': 'maturing'}[error.code]
                self.assertEqual(state, decided)


class RefusalTests(Case):
    def test_a_malformed_setting_is_a_named_refusal_for_every_operation(self):
        self.arm()
        self.environ[ledger.ARM_HOURS_ENV] = 'soon'
        for operation in effect.OPERATIONS:
            with self.subTest(operation=operation):
                self.assertEqual('deletion_arm_settings_invalid', self.code(self.request(operation)))
        self.assertEqual(NOW, self.stored()['armedAt'])

    def test_a_tampered_entry_is_untrusted(self):
        self.arm()
        os.chmod(self.state / 'deletion-ledger' / 'acme.json', 0o666)
        for operation in effect.OPERATIONS:
            with self.subTest(operation=operation):
                self.assertEqual('runtime_untrusted', self.code(self.request(operation)))

    def test_a_tampered_entry_of_another_tenant_stops_the_arm_that_counts_it(self):
        self.arm('one')
        os.chmod(self.state / 'deletion-ledger' / 'one.json', 0o666)
        self.assertEqual('runtime_untrusted', self.code(self.request('arm', 'two')))
        self.assertIsNone(self.stored('two'))

    def test_a_stray_name_in_the_ledger_stops_the_arm(self):
        self.arm('one')
        (self.state / 'deletion-ledger' / 'notes.txt').write_text('')
        self.assertEqual('runtime_untrusted', self.code(self.request('arm', 'two')))

    def test_a_ledger_directory_that_is_a_link_is_refused(self):
        real = self.state / 'real'
        real.mkdir(mode=0o700)
        os.symlink(real, self.state / 'deletion-ledger')
        self.assertEqual('runtime_invalid', self.code(self.request('arm')))
        self.assertEqual([], os.listdir(real))

    def test_the_request_shape_is_strict(self):
        arm = self.request('arm')
        bad = [{**arm, 'extra': 1}, {**arm, 'operation': 'drop'}, {**arm, 'schemaVersion': 2}, {**arm, 'tenantId': '../acme'}, {**arm, 'tenantId': 'Acme'},
               {**arm, 'requestId': 'x'}, {**arm, 'controlTenantId': 'x'}, {**arm, 'database': 'Liwan'}, {**arm, 'offsitePrefix': 'a/b'}, {**arm, 'config': []},
               {**self.request('disarm'), 'database': 'liwan_acme'}, [], 'x', None]
        for key in ('tenantId', 'requestId', 'controlTenantId', 'database', 'offsitePrefix', 'operation', 'schemaVersion', 'config'):
            bad.append({k: v for k, v in arm.items() if k != key})
        for key in ('tenantId', 'requestId', 'operation', 'schemaVersion', 'config'):
            bad.append({k: v for k, v in self.request('disarm').items() if k != key})
        for request in bad:
            with self.subTest(request=request):
                self.assertEqual('request_invalid', self.code(request))
        self.assertFalse((self.state / 'deletion-ledger').exists())


class MainTests(Case):
    def call(self, raw):
        out = io.StringIO()
        status = effect.main(io.StringIO(raw), out)
        return status, json.loads(out.getvalue())

    def test_main_prints_one_result_line(self):
        with patch.dict(os.environ, {}, clear=True):
            status, body = self.call(json.dumps(self.request('arm')) + '\n')
        self.assertEqual((0, 'armed'), (status, body['result']['state']))

    def test_main_prints_only_a_code_for_a_refusal(self):
        with patch.dict(os.environ, {ledger.ARM_HOURS_ENV: 'soon'}, clear=True):
            self.assertEqual((1, {'error_code': 'deletion_arm_settings_invalid'}), self.call(json.dumps(self.request('arm')) + '\n'))
        for raw in ('{not json\n', '[]\n', json.dumps({**self.request('arm'), 'extra': 1}) + '\n', 'x' * (effect.MAX_OUTPUT + 2) + '\n'):
            self.assertEqual((1, {'error_code': 'request_invalid'}), self.call(raw))

    def test_an_unexpected_error_is_script_failed_without_detail(self):
        with patch.object(effect, 'execute', lambda *_a: (_ for _ in ()).throw(RuntimeError('leaky'))):
            status, body = self.call(json.dumps(self.request('arm')) + '\n')
        self.assertEqual((1, {'error_code': 'script_failed'}), (status, body))

    def test_an_unexpected_error_inside_execute_is_script_failed(self):
        with patch.object(effect.ledger, 'settings', lambda _env: (_ for _ in ()).throw(RuntimeError('leaky'))):
            self.assertEqual('script_failed', self.code(self.request('arm')))


if __name__ == '__main__':
    unittest.main()
