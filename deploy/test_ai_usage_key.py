"""The AI usage root secret: how it is generated and stored, and which services receive it."""
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy.utf8_locale import UTF8_ENV, needs_widening_case  # noqa: E402 (the path is set just above)

DEPLOY = Path(__file__).resolve().parent
STACK = DEPLOY / 'stack' / 'compose.yml'
KEY = 'ab12' * 10


def write_secret(env_file, value, name='LIWAN_AI_USAGE_KEY', shell='sh', env=None):
    return subprocess.run([shell, str(DEPLOY / 'ai' / 'write_env_secret.sh'), str(env_file), name], input=value, text=True, encoding='utf-8',
                          env={**os.environ, **(env or {})}, capture_output=True, check=False)


class WriteEnvSecretTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.env_file = Path(self.dir.name) / '.env'

    def test_appends_when_absent_and_replaces_in_place_when_present(self):
        self.env_file.write_text('A=1\nLIWAN_AI_USAGE_KEY=\nB=2\n')
        self.assertEqual(write_secret(self.env_file, KEY).returncode, 0)
        self.assertEqual(self.env_file.read_text(), f'A=1\nLIWAN_AI_USAGE_KEY={KEY}\nB=2\n')
        rotated = 'cd34' * 10
        write_secret(self.env_file, rotated)
        self.assertEqual(self.env_file.read_text(), f'A=1\nLIWAN_AI_USAGE_KEY={rotated}\nB=2\n')
        other = Path(self.dir.name) / 'other.env'
        other.write_text('A=1\n')
        write_secret(other, KEY)
        self.assertEqual(other.read_text(), f'A=1\nLIWAN_AI_USAGE_KEY={KEY}\n')

    def test_duplicate_assignments_collapse_to_one(self):
        self.env_file.write_text('LIWAN_AI_USAGE_KEY=old\nX=1\nLIWAN_AI_USAGE_KEY=older\n')
        write_secret(self.env_file, KEY)
        self.assertEqual(self.env_file.read_text(), f'LIWAN_AI_USAGE_KEY={KEY}\nX=1\n')

    def test_the_file_is_owner_only_and_nothing_is_printed(self):
        self.env_file.write_text('A=1\n')
        os.chmod(self.env_file, 0o644)
        done = write_secret(self.env_file, KEY)
        self.assertEqual(stat.S_IMODE(self.env_file.stat().st_mode), 0o600)
        self.assertNotIn(KEY, done.stdout + done.stderr)
        self.assertFalse((Path(self.dir.name) / '.env.tmp').exists())

    def test_refuses_a_value_that_is_not_a_hex_key_and_a_bad_name_without_touching_the_file(self):
        self.env_file.write_text('A=1\n')
        for value in ('', 'not hex', 'AB12', f'{KEY}\nINJECTED=1', 'x;rm -rf'):
            with self.subTest(value=value):
                done = write_secret(self.env_file, value)
                self.assertNotEqual(done.returncode, 0)
                self.assertNotIn(value.strip() or 'never', done.stdout + done.stderr) if value.strip() else None
        self.assertNotEqual(write_secret(self.env_file, KEY, name='bad name').returncode, 0)
        self.assertNotEqual(write_secret(Path(self.dir.name) / 'missing.env', KEY).returncode, 0)
        self.assertEqual(self.env_file.read_text(), 'A=1\n')

    # Run with bash: `sh` is dash on Debian and Ubuntu, which widens nothing.
    @needs_widening_case
    def test_a_utf8_locale_does_not_widen_the_value_check(self):
        self.env_file.write_text('A=1\n')
        for value in ('AB12', 'ab\u00e912', 'ab\u0665'):
            with self.subTest(value=value):
                self.assertNotEqual(write_secret(self.env_file, value, shell='bash', env=UTF8_ENV).returncode, 0)
        self.assertEqual(self.env_file.read_text(), 'A=1\n')

    @needs_widening_case
    def test_a_utf8_locale_does_not_widen_the_name_check(self):
        self.env_file.write_text('A=1\n')
        for name in ('LIWAN_key', 'LIWAN_\u00c9', 'LIWAN_\u0665'):  # not 'a': it sorts before 'A', so no collation puts it in [A-Z]
            with self.subTest(name=name):
                self.assertNotEqual(write_secret(self.env_file, KEY, name=name, shell='bash', env=UTF8_ENV).returncode, 0)
        self.assertEqual(self.env_file.read_text(), 'A=1\n')


class ComposeDeliveryTest(unittest.TestCase):
    """The root reaches web and odoo and no other service of the stack, and no other compose file names it."""

    @staticmethod
    def holders(path):
        holder, found = None, []
        for line in path.read_text().splitlines():
            service = re.match(r'^  ([a-z0-9-]+):\s*$', line)
            if service:
                holder = service.group(1)
            elif line.strip().startswith('LIWAN_AI_USAGE_KEY:') and holder not in found:
                found.append(holder)
        return found

    def test_only_web_and_odoo_receive_the_root(self):
        self.assertEqual(sorted(self.holders(STACK)), ['odoo', 'web'])

    def test_no_other_compose_file_names_the_root(self):
        others = [path for path in sorted(DEPLOY.glob('*/*compose*.yml')) if path != STACK]
        self.assertTrue(others)
        for path in others:
            with self.subTest(path=str(path.relative_to(DEPLOY))):
                self.assertNotIn('LIWAN_AI_USAGE_KEY', path.read_text())


if __name__ == '__main__':
    unittest.main()
