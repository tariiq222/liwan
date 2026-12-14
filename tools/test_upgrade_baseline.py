# Part of Odoo. See LICENSE file for full copyright and licensing details.
import unittest
from unittest.mock import patch

import upgrade_baseline


class UpgradeBaselineTest(unittest.TestCase):
    def test_pre_namespace_releases_are_not_upgrade_sources(self):
        def git(*arguments):
            return 'release/19.0.1.0.0' if arguments[0] == 'tag' else ''

        with patch.object(upgrade_baseline, 'git', side_effect=git):
            self.assertEqual(upgrade_baseline.compatible_release(), '')

    def test_selects_newest_compatible_release_without_requiring_future_addons(self):
        def git(*arguments):
            if arguments[0] == 'tag':
                return 'release/19.0.4.0.0\nrelease/19.0.3.0.0\nrelease/19.0.2.0.0'
            return upgrade_baseline.FOUNDATION_MANIFEST if arguments[3] != 'release/19.0.4.0.0' else ''

        with patch.object(upgrade_baseline, 'git', side_effect=git):
            self.assertEqual(upgrade_baseline.compatible_release(), 'release/19.0.3.0.0')

    def test_ci_selects_compatible_source_before_creating_runtime_resources(self):
        source = (upgrade_baseline.ROOT / 'deploy/ci/upgrade.sh').read_text()
        selector = 'BASE_TAG="$(python3 -B tools/upgrade_baseline.py)"'
        self.assertIn(selector, source)
        self.assertLess(source.index(selector), source.index('SCRATCH_DB="liwan_ci_upgrade_scratch"'))
        self.assertIn('no LiwanOS-namespace release baseline: the upgrade gate cannot run" >&2; exit 1', source)

    def test_secret_fixture_runs_on_each_side_of_the_upgrade(self):
        source = (upgrade_baseline.ROOT / 'deploy/ci/upgrade.sh').read_text()

        def function_body(name):
            start = source.index(f'{name}() {{')
            return source[start:source.index('\n}', start)]

        seed = source.index('LIWAN_UPGRADE_BOX_STAGE=seed')
        upgrade = source.index('-u base -i "$MODULES"')
        check = source.index('box_stage check SECRET_UPGRADE_FIXTURE_OK')
        self.assertLess(source.index(' -i "$MODULES" --without-demo=all'), seed)
        self.assertIn('baseline_id=k1', source[:seed])
        self.assertIn('current_id=k2', source[:seed])
        self.assertIn('LIWAN_INBOX_SECRET_KEY="$legacy_master" LIWAN_SECRET_KEY_ID="$baseline_id"', source[:seed])
        self.assertIn('$SCRATCH_ROOT/baseline/odoo-addons', source[seed:upgrade])
        self.assertIn('export LIWAN_SECRET_KEY_ID="$current_id"', source[seed:upgrade])
        self.assertLess(upgrade, check)
        # The check call pipes the fixture through box_stage into tenant_shell, the upgraded checkout's shell.
        stage = function_body('box_stage')
        self.assertIn('LIWAN_UPGRADE_BOX_STAGE="$1" LIWAN_UPGRADE_BOX_FIXTURE="$box_fixture"', stage)
        self.assertIn('tenant_shell "box-$1" < deploy/ci/upgrade_secret_box_fixture.py', stage)
        self.assertIn('grep -Fxq "$2" "$SCRATCH_ROOT/box-$1.log"', stage)
        self.assertIn('$PWD/odoo-addons', function_body('tenant_shell'))

    def test_lagging_stock_and_oca_modules_are_seeded_before_the_upgrade_that_must_raise_them(self):
        source = (upgrade_baseline.ROOT / 'deploy/ci/upgrade.sh').read_text()
        seed = source.index('< deploy/ci/upgrade_lagging_modules_fixture.py')
        self.assertLess(source.index(' -i "$MODULES" --without-demo=all'), seed)
        self.assertLess(seed, source.index('-u base -i "$MODULES"'))
        self.assertIn('$SCRATCH_ROOT/baseline/odoo-addons', source[:seed][source.rindex('odoo-bin" shell', 0, seed):])
        self.assertNotIn('-u "$MODULES"', source)
