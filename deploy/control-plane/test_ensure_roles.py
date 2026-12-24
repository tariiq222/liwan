#!/usr/bin/env python3
"""`ensure-roles.sh` password refusal, with a stand-in psql: no database is touched."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from deploy.utf8_locale import UTF8_ENV, needs_widening_bash  # noqa: E402 (the path is set just above)

SCRIPT = Path(__file__).with_name('ensure-roles.sh')


class EnsureRolesPasswords(unittest.TestCase):
    @needs_widening_bash
    def test_a_utf8_locale_does_not_widen_the_password_check(self):
        with tempfile.TemporaryDirectory(prefix='liwan-ensure-roles-') as tmp:
            password = Path(tmp) / 'password'
            password.write_text('p\u00e4sswordp\u00e4ssword12\n', encoding='utf-8')
            reached = Path(tmp) / 'psql-ran'
            env = {**os.environ, **UTF8_ENV, 'LIWAN_CONTROL_OWNER_PASSWORD_FILE': str(password),
                   'LIWAN_CONTROL_APP_PASSWORD_FILE': str(password)}
            done = subprocess.run(['bash', str(SCRIPT), '--', 'bash', '-c', 'cat >/dev/null; : > "$0"', str(reached)],
                                  env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 2, done.stderr)
            self.assertIn('must be 16 or more of', done.stderr)
            self.assertFalse(reached.exists())


if __name__ == '__main__':
    unittest.main()
