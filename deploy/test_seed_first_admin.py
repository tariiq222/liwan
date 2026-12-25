# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shell script around liwan.first.administrator: its commits, its wait for the email and its output, without Odoo."""
import contextlib
import io
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent / 'seed_first_admin.py'


class FakeUserError(Exception):
    """Stands for odoo.exceptions.UserError."""


def run(step):
    """Execute the script as ``odoo shell`` does: ``(exit message or None, stdout, cursor)``."""
    env = mock.MagicMock()
    env.__getitem__.return_value = step
    modules = {'odoo': types.ModuleType('odoo'), 'odoo.exceptions': types.ModuleType('odoo.exceptions')}
    modules['odoo.exceptions'].UserError = FakeUserError
    output, stopped = io.StringIO(), None
    with mock.patch.dict(sys.modules, modules), mock.patch('time.sleep'), \
            mock.patch('time.monotonic', side_effect=range(0, 10000, 50)), contextlib.redirect_stdout(output):
        try:
            exec(compile(SCRIPT.read_text(encoding='utf-8'), str(SCRIPT), 'exec'), {'env': env, '__name__': '__main__'})  # noqa: S102
        except SystemExit as stop:
            stopped = stop.code
    env.__getitem__.assert_called_once_with('liwan.first.administrator')
    return stopped, output.getvalue(), env.cr


class TestSeedFirstAdmin(unittest.TestCase):

    def step(self, user, message, *deliveries):
        step = mock.Mock()
        step._liwan_invite.return_value = (user, message)
        step._liwan_delivery.side_effect = deliveries
        return step

    def test_it_waits_for_the_email_before_the_shell_exits(self):
        step = self.step(mock.sentinel.user, 'invitation sent', 'pending', 'sent')
        stopped, output, cursor = run(step)
        self.assertIsNone(stopped)
        self.assertIn('invitation sent', output)
        step._liwan_invite.assert_called_once_with(os.environ)
        step._liwan_withdraw.assert_not_called()
        self.assertEqual([call[0] for call in cursor.method_calls], ['commit', 'rollback'])

    def test_an_undelivered_or_late_email_withdraws_the_invitation_and_fails(self):
        for deliveries in (('failed',), ('pending',) * 10):
            with self.subTest(deliveries=deliveries):
                step = self.step(mock.sentinel.user, 'invitation sent', *deliveries)
                stopped, output, cursor = run(step)
                self.assertIn('not delivered', stopped)
                self.assertEqual(output, '')
                step._liwan_withdraw.assert_called_once_with(mock.sentinel.user)
                self.assertEqual(cursor.method_calls[-1][0], 'commit')

    def test_an_interrupted_wait_withdraws_the_invitation_and_fails(self):
        step = self.step(mock.sentinel.user, 'invitation sent', 'pending', KeyboardInterrupt)
        stopped, output, cursor = run(step)
        self.assertIn('not delivered', stopped)
        self.assertEqual(output, '')
        step._liwan_withdraw.assert_called_once_with(mock.sentinel.user)
        self.assertEqual([call[0] for call in cursor.method_calls[-2:]], ['rollback', 'commit'])

    def test_nothing_to_do_says_so_and_waits_for_nothing(self):
        step = self.step(None, 'an invitation is pending until 2026-12-27T09:00:00Z; nobody was invited')
        stopped, output, _cursor = run(step)
        self.assertIsNone(stopped)
        self.assertEqual(output, 'first administrator: an invitation is pending until 2026-12-27T09:00:00Z; nobody was invited\n')
        step._liwan_delivery.assert_not_called()

    def test_a_refusal_fails_with_its_reason_and_commits_nothing(self):
        step = mock.Mock()
        step._liwan_invite.side_effect = FakeUserError('set FIRST_ADMIN_EMAIL')
        stopped, output, cursor = run(step)
        self.assertIn('set FIRST_ADMIN_EMAIL', stopped)
        self.assertEqual(output, '')
        cursor.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
