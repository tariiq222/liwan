"""The release tests run under their canonical package name, and the guard regressions after the npm install."""
import unittest

from deploy.test_ci_stages import commands


class ReleasePipelineTests(unittest.TestCase):
    def test_static_installs_dependencies_before_canonical_release_discovery(self):
        script = commands('static')
        release = "python3 -B -m unittest discover -s deploy/release -t . -p 'test_*.py'"
        self.assertIn(release, script)
        self.assertIn('DEPLOY_TESTS=(deploy/test_*.py)', script)
        for files in ('DEPLOY_TESTS', 'DEPLOY_RESTORE_TESTS', 'DEPLOY_RESTORE_UPGRADE_TESTS', 'DEPLOY_SLOW_TESTS'):
            self.assertIn(f'PYTHONPATH=deploy python3 -B -m unittest "${{{files}[@]}}"', script)
        self.assertLess(script.index('npm ci --ignore-scripts'), script.index('deploy/shared/*.test.mjs'))
        self.assertNotIn("discover -s deploy -p 'test_*.py'", script)

    def test_static_keeps_dedicated_and_shared_guard_regressions(self):
        script = commands('static')
        # The glob picks up release-guard, release-assets, release-routes and every later deploy/shared test.
        self.assertIn('deploy/shared/*.test.mjs', script)  # includes dedicated_guard.test.mjs


if __name__ == '__main__':
    unittest.main()
