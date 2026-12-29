"""The protected x86 staging proof root, using the release tests' fake host only."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest import mock

from deploy.release import pools, proof, release, test_rebuild, test_release
from deploy.release.test_release import AMD64, CUSTOMER_REFERENCES, NEW, OLD, REGISTRY


ROOT_KEY = 'LIWAN_RELEASE_STAGING_ROOT'


def configure_root(case):
    case.drop_config(release.UPSTREAM_PROOF_URL_KEY, release.UPSTREAM_PROOF_PUBLIC_KEY_KEY)
    case.sign_proof()
    case.add_config(f'{ROOT_KEY}=1\n')


class StagingRootTest(unittest.TestCase):
    def setUp(self):
        self.case = self.fake_host()

    def fake_host(self):
        case = test_release.ReleaseTest()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def assert_refused_before_activity(self, reason='invalid_config', *argv):
        case = self.case
        case.runner.calls.clear()
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('a proof was fetched')):
            self.assertEqual(case.main(*argv), release.EXIT_REFUSED)
        self.assertEqual(case.result(), f'refused {reason}')
        self.assertEqual(case.runner.calls, [])
        case.assert_nothing_changed()

    def test_staging_root_signs_customer_images_without_an_upstream_with_and_without_vendor_twins(self):
        case = self.case
        configure_root(case)
        for vendor_twins in (True, False):
            with self.subTest(vendor_twins=vendor_twins):
                if not vendor_twins:
                    case.drop_vendor_builds()
                recorded = []
                case.on_command = lambda argv, stdin: recorded.append(case.phase_record().copy())
                with mock.patch.object(proof, 'https_get', side_effect=AssertionError('a proof was fetched')):
                    self.assertEqual(case.main(), release.EXIT_OK)
                self.assertEqual(case.served(), NEW)
                self.assertEqual(case.product_pulls(), [f'{REGISTRY}/{name}@{AMD64}' for name in CUSTOMER_REFERENCES])
                self.assertTrue(any(run.get('phase') == 'verified' and run.get('stagingRoot') is True
                                    and run.get('imageSet') == 'customer' for run in recorded))
                signed = release.read_json(case.proof_dir / f'{NEW}.json')
                self.assertEqual(signed['payload']['environment'], 'staging')
                self.assertEqual(signed['payload']['releaseDocumentDigest'], proof.document_digest(
                    json.dumps(case.document).encode()))
                pulled = release.read_json(case.state / f'releases/{NEW}.json')['images']
                self.assertFalse(any('-vendor' in image for image in pulled))
                case.runner.calls.clear()
                case.serve(OLD)

    def test_staging_root_requires_a_nonempty_signing_pair(self):
        case = self.case
        configure_root(case)
        config = case.paths.config_root / 'staging.env'
        full = config.read_text()
        for keys in ((release.PROOF_KEY_FILE_KEY,), (release.PROOF_DIR_KEY,),
                     (release.PROOF_KEY_FILE_KEY, release.PROOF_DIR_KEY)):
            with self.subTest(missing=keys):
                config.write_text(full)
                case.drop_config(*keys)
                self.assert_refused_before_activity()
        for key in (release.PROOF_KEY_FILE_KEY, release.PROOF_DIR_KEY):
            with self.subTest(empty=key):
                config.write_text(full)
                case.drop_config(key)
                case.add_config(f'{key}=\n')
                self.assert_refused_before_activity()

    def test_staging_root_accepts_only_the_exact_opt_in_value(self):
        case = self.case
        configure_root(case)
        for value in ('', '0', 'true', 'yes', '01', '2'):
            with self.subTest(value=value):
                case.drop_config(ROOT_KEY)
                case.add_config(f'{ROOT_KEY}={value}\n')
                self.assert_refused_before_activity()

    def test_staging_root_rejects_each_incoming_proof_key_even_when_the_pair_is_incomplete(self):
        case = self.case
        configure_root(case)
        for gate in (release.STAGING_GATE, release.UPSTREAM_GATE):
            for keys in ((gate.url_key,), (gate.public_key_key,), (gate.url_key, gate.public_key_key)):
                for value in ('https://other.example/proof', ''):
                    with self.subTest(keys=keys, value=value):
                        for key in keys:
                            case.add_config(f'{key}={value}\n')
                        self.assert_refused_before_activity()
                        case.drop_config(*keys)

    def test_staging_root_rejects_vendor_pool_and_arm64_before_activity(self):
        case = self.case
        configure_root(case)
        case.add_config(f'{pools.IMAGE_SETS_KEY}=default:vendor\n')
        self.assert_refused_before_activity()
        case.drop_config(pools.IMAGE_SETS_KEY)
        case.machine = 'aarch64'
        self.assert_refused_before_activity()

    def test_staging_root_rejects_explicit_policy_and_production_environment(self):
        case = self.case
        configure_root(case)
        shared = case.root / 'shared.env'
        shared.write_text(shared.read_text().replace('LIWAN_RELEASE_TAG_POLICY=highest', 'LIWAN_RELEASE_TAG_POLICY=explicit'))
        self.assert_refused_before_activity('invalid_config', 'run', '--environment', 'staging', '--tag', case.tag)
        shared.write_text(shared.read_text().replace('LIWAN_RELEASE_TAG_POLICY=explicit', 'LIWAN_RELEASE_TAG_POLICY=highest'))
        case.use_environment('production', OLD, [1, 0, 6])
        # Keep every other root condition valid: even a production config pointing at highest may not become a root.
        (case.paths.config_root / 'production.env').write_text((case.paths.config_root / 'staging.env').read_text())
        self.assert_refused_before_activity('invalid_config', 'run', '--environment', 'production')

    def test_staging_root_does_not_accept_an_explicit_run_tag_or_a_cli_opt_in(self):
        case = self.case
        configure_root(case)
        self.assert_refused_before_activity('tag_not_allowed', 'run', '--environment', 'staging', '--tag', case.tag)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            case.main('run', '--environment', 'staging', '--staging-root')

    def test_staging_root_cannot_be_selected_by_runtime_or_shared_environment(self):
        case = self.case
        case.drop_config(release.UPSTREAM_PROOF_URL_KEY, release.UPSTREAM_PROOF_PUBLIC_KEY_KEY)
        case.sign_proof()
        shared = case.root / 'shared.env'
        shared.write_text(shared.read_text() + f'{ROOT_KEY}=1\n')
        self.assertEqual(case.main(environ={**case.environ, ROOT_KEY: '1'}), release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused upstream_proof_not_configured')
        self.assertEqual(case.pulls(), [])
        case.assert_nothing_changed()

    def interrupted_root(self, phase, *, recorded=True):
        case = self.case
        configure_root(case)
        case.interrupted(phase)
        run = case.phase_record()
        run.update(stagingRoot=recorded, releaseDocumentDigest=proof.document_digest(json.dumps(case.document).encode()))
        release.write_json(case.state / 'run.json', run)

    def test_staging_root_resume_keeps_its_verified_role_and_signs_without_fetching_again(self):
        self.interrupted_root('captured')
        case = self.case
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('a proof was fetched')):
            self.assertEqual(case.main(), release.EXIT_OK)
        self.assertEqual(case.served(), NEW)
        self.assertTrue((case.proof_dir / f'{NEW}.json').exists())

    def test_staging_root_cannot_be_added_to_a_verified_legacy_run(self):
        self.interrupted_root('verified', recorded=False)
        case = self.case
        run = case.phase_record()
        del run['stagingRoot']
        release.write_json(case.state / 'run.json', run)
        case.runner.calls.clear()
        self.assertEqual(case.main(), release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused staging_root_changed')
        self.assertEqual(case.product_pulls(), [])
        self.assertFalse((case.state / 'run.json').exists())
        self.assertEqual(case.served(), OLD)

    def test_staging_root_role_removal_cancels_before_the_upgrade_and_rolls_back_after_snapshots(self):
        for phase, exit_code, result in (
                ('verified', release.EXIT_REFUSED, 'refused staging_root_changed'),
                ('captured', release.EXIT_REFUSED, 'refused staging_root_changed'),
                ('snapshotted', release.EXIT_FAILED, 'rolled back staging_root_changed'),
                ('opening', release.EXIT_FAILED, 'rolled back staging_root_changed')):
            with self.subTest(phase=phase):
                if phase != 'verified':
                    self.case = self.fake_host()
                self.interrupted_root(phase)
                case = self.case
                case.drop_config(ROOT_KEY)
                case.runner.calls.clear()
                self.assertEqual(case.main(), exit_code)
                self.assertEqual(case.result(), result)
                self.assertEqual(case.product_pulls(), [])
                self.assertEqual(case.served(), OLD)
                self.assertFalse((case.proof_dir / f'{NEW}.json').exists())

    def test_staging_root_role_removal_after_open_never_signs_or_restarts_forward_work(self):
        for phase in ('opened', 'committed', 'cleanup'):
            with self.subTest(phase=phase):
                if phase != 'opened':
                    self.case = self.fake_host()
                self.interrupted_root(phase)
                case = self.case
                case.drop_config(ROOT_KEY)
                case.runner.calls.clear()
                self.assertEqual(case.main(), release.EXIT_FAILED)
                self.assertEqual(case.result(), f'incomplete {NEW} staging_root_changed')
                self.assertEqual(case.phase_record()['phase'], phase)
                self.assertFalse((case.proof_dir / f'{NEW}.json').exists())
                self.assertEqual(case.product_pulls(), [])
                self.assertEqual(case.worker_mutations(), [])

    def test_staging_root_role_removal_does_not_prevent_explicit_rollback(self):
        self.interrupted_root('snapshotted')
        case = self.case
        case.drop_config(ROOT_KEY)
        self.assertEqual(case.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(case.result(), 'rolled back operator_rollback')
        self.assertEqual(case.served(), OLD)
        self.assertFalse((case.state / 'run.json').exists())

    def test_staging_root_failed_upgrade_uses_ordinary_backups_and_rollback_without_signing(self):
        case = self.case
        configure_root(case)
        case.fail_upgrade_of = 'tenant_one'
        self.assertEqual(case.main(), release.EXIT_FAILED)
        self.assertEqual(case.result(), 'rolled back upgrade_failed')
        self.assertEqual(case.served(), OLD)
        captures = [call for call in case.runner.calls if call[:5] == ['python3', '-B', '-m', 'deploy.backup', 'capture']]
        self.assertEqual(len(captures), 2)  # tenant and control database
        self.assertFalse((case.proof_dir / f'{NEW}.json').exists())


class StagingRootRebuildTest(unittest.TestCase):
    def setUp(self):
        self.recovery = test_rebuild.RebuildTest()
        self.recovery.setUp()
        self.addCleanup(self.recovery.doCleanups)
        configure_root(self.recovery.case)

    def test_staging_root_rebuild_keeps_role_through_the_wait_and_preserves_restore_checks(self):
        recovery, case = self.recovery, self.recovery.case
        self.assertEqual(recovery.rebuild(), release.EXIT_HALTED)
        self.assertIs(case.phase_record()['stagingRoot'], True)
        recovery.refused('rebuild_no_tenants')
        recovery.restores()
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('a proof was fetched')):
            self.assertEqual(recovery.rebuild(), release.EXIT_OK)
        self.assertEqual(case.served(), NEW)
        self.assertTrue((case.proof_dir / f'{NEW}.json').exists())

    def test_staging_root_rebuild_rejects_role_mutation_without_touching_restores_and_can_resume_once_restored(self):
        recovery, case = self.recovery, self.recovery.case
        recovery.waiting()
        case.drop_config(ROOT_KEY)
        recovery.refused('staging_root_changed')
        case.add_config(f'{ROOT_KEY}=1\n')
        self.assertEqual(recovery.rebuild(), release.EXIT_OK)
        self.assertEqual(case.served(), NEW)

    def test_staging_root_cannot_be_added_to_a_rebuild_verified_for_the_legacy_chain(self):
        recovery, case = self.recovery, self.recovery.case
        case.drop_config(ROOT_KEY)
        case.add_config(f'{release.UPSTREAM_PROOF_URL_KEY}=https://liwan-host.example/_liwan/release-proof/\n'
                        f'{release.UPSTREAM_PROOF_PUBLIC_KEY_KEY}={case.upstream_public_key()}\n')
        recovery.waiting()
        case.drop_config(release.UPSTREAM_PROOF_URL_KEY, release.UPSTREAM_PROOF_PUBLIC_KEY_KEY)
        case.add_config(f'{ROOT_KEY}=1\n')
        recovery.refused('staging_root_changed')


if __name__ == '__main__':
    unittest.main()
