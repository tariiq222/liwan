"""Tests for the deletion ledger: settings, the record, trust on read, the decision and the atomic write."""
from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

from tools.shared_saas_lifecycle import deletion_ledger as ledger

REQUEST_ID = '687674dc-5789-4a99-b151-12d69f010cc3'
OTHER_REQUEST_ID = '1b4e28ba-2fa1-41d2-883f-0016d3cca427'
CONTROL_TENANT_ID = '3f2b8c1e-5d4a-4e6f-9a7b-0c1d2e3f4a5b'
BINDING = {'tenantId': 'acme', 'requestId': REQUEST_ID, 'controlTenantId': CONTROL_TENANT_ID, 'database': 'liwan_acme', 'offsitePrefix': 'acme'}
HOUR = 3600
NOW = 1_800_000_000
CONFIG = ledger.Settings(arm_hours=72, ttl_hours=72 + 14 * 24, max_armed=3)


class Case(unittest.TestCase):
    def setUp(self):
        self.state = Path(os.path.realpath(tempfile.mkdtemp(prefix='liwan-ledger-test-')))
        self.addCleanup(shutil.rmtree, self.state, ignore_errors=True)
        self.euid = os.geteuid()
        self.directory = self.state / ledger.LEDGER_DIRECTORY

    def put(self, binding=BINDING, armed_at=NOW):
        self.directory.mkdir(mode=0o700, exist_ok=True)
        ledger.write(str(self.state), ledger.new_entry(binding, armed_at))

    def code(self, call, *args):
        with self.assertRaises(ledger.LedgerError) as raised:
            call(*args)
        return raised.exception.code


class SettingsTests(unittest.TestCase):
    def test_the_defaults_are_seventy_two_hours_three_entries_and_the_delay_plus_fourteen_days(self):
        self.assertEqual(ledger.Settings(72, 72 + 336, 3), ledger.settings({}))

    def test_the_ttl_default_follows_the_delay(self):
        self.assertEqual(ledger.Settings(24, 24 + 336, 3), ledger.settings({ledger.ARM_HOURS_ENV: '24'}))

    def test_every_value_can_be_set(self):
        env = {ledger.ARM_HOURS_ENV: '5', ledger.ARM_TTL_HOURS_ENV: '50', ledger.MAX_ARMED_ENV: '9'}
        self.assertEqual(ledger.Settings(5, 50, 9), ledger.settings(env))

    def test_a_malformed_value_is_a_named_refusal_and_never_a_default(self):
        for name in ledger.SETTINGS_ENV:
            for value in ('', ' ', 'x', '0', '-1', '01', '1.5', '1e3', ' 5', '5 ', '١٢', '100000', '5\n'):
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ledger.LedgerError) as raised:
                        ledger.settings({name: value})
                    self.assertEqual('deletion_arm_settings_invalid', raised.exception.code)

    def test_a_ttl_that_does_not_exceed_the_delay_is_refused(self):
        for env in ({ledger.ARM_TTL_HOURS_ENV: '72'}, {ledger.ARM_HOURS_ENV: '10', ledger.ARM_TTL_HOURS_ENV: '9'},
                    {ledger.ARM_HOURS_ENV: '10', ledger.ARM_TTL_HOURS_ENV: '10'}):
            with self.subTest(env=env):
                with self.assertRaises(ledger.LedgerError) as raised:
                    ledger.settings(env)
                self.assertEqual('deletion_arm_settings_invalid', raised.exception.code)


class DecisionTests(unittest.TestCase):
    def entry(self, **over):
        return ledger.new_entry({**BINDING, **over}, NOW)

    def check(self, entry, binding=BINDING, now=NOW + 80 * HOUR, config=CONFIG):
        try:
            ledger.check(entry, binding, now, config)
        except ledger.LedgerError as error:
            return error.code
        return None

    def test_no_entry_is_unarmed(self):
        self.assertEqual('deletion_unarmed', self.check(None))

    def test_a_matured_entry_with_matching_bindings_passes(self):
        self.assertIsNone(self.check(self.entry()))

    def test_the_delay_is_inclusive_at_its_end(self):
        self.assertEqual('deletion_arm_maturing', self.check(self.entry(), now=NOW + 72 * HOUR - 1))
        self.assertIsNone(self.check(self.entry(), now=NOW + 72 * HOUR))

    def test_the_ttl_is_exclusive_at_its_end(self):
        ttl = (72 + 336) * HOUR
        self.assertIsNone(self.check(self.entry(), now=NOW + ttl - 1))
        self.assertEqual('deletion_unarmed', self.check(self.entry(), now=NOW + ttl))

    def test_an_entry_from_the_future_has_not_matured(self):
        self.assertEqual('deletion_arm_maturing', self.check(self.entry(), now=NOW - HOUR))

    def test_any_bound_key_that_differs_is_a_mismatch(self):
        for key, value in (('requestId', OTHER_REQUEST_ID), ('controlTenantId', OTHER_REQUEST_ID), ('database', 'liwan_other'), ('offsitePrefix', 'other')):
            with self.subTest(key=key):
                self.assertEqual('deletion_binding_mismatch', self.check(self.entry(), {**BINDING, key: value}))

    def test_a_binding_value_that_is_missing_is_a_mismatch(self):
        self.assertEqual('deletion_binding_mismatch', self.check(self.entry(), {'tenantId': 'acme', 'database': None}))

    def test_only_the_bound_keys_are_compared(self):
        self.assertIsNone(self.check(self.entry(), {'tenantId': 'acme', 'database': 'liwan_acme'}))

    def test_a_dead_entry_is_unarmed_before_it_is_a_mismatch_and_a_mismatch_comes_before_maturing(self):
        wrong = {**BINDING, 'requestId': OTHER_REQUEST_ID}
        self.assertEqual('deletion_unarmed', self.check(self.entry(), wrong, now=NOW + 1000 * HOUR))
        self.assertEqual('deletion_binding_mismatch', self.check(self.entry(), wrong, now=NOW + HOUR))


class ReadTests(Case):
    def test_a_missing_entry_or_directory_is_none(self):
        self.assertIsNone(ledger.read(str(self.state), 'acme', self.euid))
        self.directory.mkdir(mode=0o700)
        self.assertIsNone(ledger.read(str(self.state), 'acme', self.euid))

    def test_a_tenant_id_that_is_not_an_identifier_is_none_and_never_a_path(self):
        for tenant_id in ('', '../acme', 'a/b', 'Acme', None, 5, '.', 'acme.json', 'a' * 64):
            with self.subTest(tenant_id=tenant_id):
                self.assertIsNone(ledger.read(str(self.state), tenant_id, self.euid))

    def test_a_written_entry_reads_back_whole(self):
        self.put()
        self.assertEqual(ledger.new_entry(BINDING, NOW), ledger.read(str(self.state), 'acme', self.euid))

    def test_a_foreign_owner_is_untrusted(self):
        self.put()
        self.assertEqual('runtime_untrusted', self.code(ledger.read, str(self.state), 'acme', self.euid + 1))

    def test_a_group_or_other_writable_file_is_untrusted(self):
        self.put()
        for mode in (0o620, 0o602, 0o666):
            with self.subTest(mode=oct(mode)):
                os.chmod(self.directory / 'acme.json', mode)
                self.assertEqual('runtime_untrusted', self.code(ledger.read, str(self.state), 'acme', self.euid))

    def test_a_link_is_untrusted_even_to_a_good_entry(self):
        self.put()
        os.rename(self.directory / 'acme.json', self.state / 'elsewhere.json')
        os.symlink(self.state / 'elsewhere.json', self.directory / 'acme.json')
        self.assertEqual('runtime_untrusted', self.code(ledger.read, str(self.state), 'acme', self.euid))

    def test_a_directory_in_place_of_the_file_is_untrusted(self):
        self.directory.mkdir(mode=0o700)
        (self.directory / 'acme.json').mkdir()
        self.assertEqual('runtime_untrusted', self.code(ledger.read, str(self.state), 'acme', self.euid))

    def test_a_body_that_does_not_fit_is_untrusted(self):
        self.directory.mkdir(mode=0o700)
        good = ledger.new_entry(BINDING, NOW)
        bad_bodies = [b'', b'not json', b'[]', b'{}', json.dumps({**good, 'extra': 1}).encode(), b'x' * (ledger.MAX_ENTRY + 1),
                      json.dumps({**good, 'armedAt': '1'}).encode(), json.dumps({**good, 'armedAt': True}).encode(), json.dumps({**good, 'armedAt': -1}).encode(),
                      json.dumps({**good, 'schemaVersion': 2}).encode(), json.dumps({**good, 'requestId': 'x'}).encode(),
                      json.dumps({**good, 'database': 'Liwan'}).encode(), json.dumps({**good, 'offsitePrefix': '../x'}).encode(),
                      json.dumps({k: v for k, v in good.items() if k != 'database'}).encode(), b'[' * 100000]
        for body in bad_bodies:
            with self.subTest(body=body[:40]):
                path = self.directory / 'acme.json'
                path.write_bytes(body)
                os.chmod(path, 0o600)
                self.assertEqual('runtime_untrusted', self.code(ledger.read, str(self.state), 'acme', self.euid))

    def test_an_entry_filed_under_another_tenants_name_is_untrusted(self):
        self.put()
        os.rename(self.directory / 'acme.json', self.directory / 'victim.json')
        self.assertEqual('runtime_untrusted', self.code(ledger.read, str(self.state), 'victim', self.euid))


class ReadAllTests(Case):
    def test_it_lists_every_entry_and_skips_the_dot_files_of_its_own(self):
        self.assertEqual([], ledger.read_all(str(self.state), self.euid))
        self.put()
        self.put({**BINDING, 'tenantId': 'beta', 'offsitePrefix': 'beta'})
        (self.directory / '.acme.json.tmp').write_text('half a write')
        (self.directory / ledger.LOCK_NAME).write_text('')
        self.assertEqual(['acme', 'beta'], [entry['tenantId'] for entry in ledger.read_all(str(self.state), self.euid)])

    def test_a_name_that_is_not_an_entry_is_untrusted(self):
        self.put()
        for name in ('notes.txt', 'ACME.json', 'acme.json.bak', 'a b.json'):
            with self.subTest(name=name):
                (self.directory / name).write_text('')
                self.assertEqual('runtime_untrusted', self.code(ledger.read_all, str(self.state), self.euid))
                (self.directory / name).unlink()

    def test_a_tampered_entry_among_good_ones_is_untrusted(self):
        self.put()
        os.chmod(self.directory / 'acme.json', 0o666)
        self.assertEqual('runtime_untrusted', self.code(ledger.read_all, str(self.state), self.euid))


class WriteTests(Case):
    def test_an_entry_is_written_0600_and_leaves_no_temporary(self):
        self.put()
        info = os.lstat(self.directory / 'acme.json')
        self.assertEqual(0o600, stat.S_IMODE(info.st_mode))
        self.assertEqual(['acme.json'], sorted(os.listdir(self.directory)))

    def test_a_second_write_replaces_the_first_whole(self):
        self.put()
        self.put({**BINDING, 'requestId': OTHER_REQUEST_ID}, armed_at=NOW + 5)
        entry = ledger.read(str(self.state), 'acme', self.euid)
        self.assertEqual((OTHER_REQUEST_ID, NOW + 5), (entry['requestId'], entry['armedAt']))

    def test_a_directory_that_is_a_link_is_refused(self):
        real = self.state / 'real'
        real.mkdir(mode=0o700)
        os.symlink(real, self.directory)
        self.assertEqual('runtime_invalid', self.code(ledger.write, str(self.state), ledger.new_entry(BINDING, NOW)))
        self.assertEqual([], os.listdir(real))

    def test_a_missing_directory_is_a_refusal_not_a_crash(self):
        self.assertEqual('runtime_invalid', self.code(ledger.write, str(self.state), ledger.new_entry(BINDING, NOW)))

    def test_remove_deletes_the_entry_and_a_missing_one_is_fine(self):
        self.put()
        ledger.remove(str(self.state), 'acme')
        self.assertIsNone(ledger.read(str(self.state), 'acme', self.euid))
        ledger.remove(str(self.state), 'acme')

    def test_the_lock_creates_the_directory_0700_and_refuses_a_link(self):
        with ledger.locked(str(self.state)):
            self.assertEqual(0o700, stat.S_IMODE(os.lstat(self.directory).st_mode))
        shutil.rmtree(self.directory)
        real = self.state / 'real'
        real.mkdir(mode=0o700)
        os.symlink(real, self.directory)
        with self.assertRaises(ledger.LedgerError) as raised, ledger.locked(str(self.state)):
            pass
        self.assertEqual('runtime_invalid', raised.exception.code)


if __name__ == '__main__':
    unittest.main()
