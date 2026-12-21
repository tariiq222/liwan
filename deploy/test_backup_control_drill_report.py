# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The control rehearsal and restore tool share the same cross-process evidence lock."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from deploy.backup import control_drill_report, reports
from deploy.backup.errors import BackupError


class TestControlExercise(unittest.TestCase):
    def test_control_report_is_invalidated_and_locked_until_exercise_finishes(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            environ = {reports.REPORT_DIR_ENV: str(directory)}
            path = directory / 'control-plane.drill.json'
            path.write_text('{"verified":true}', encoding='utf-8')
            captured = datetime.now(timezone.utc) - timedelta(minutes=1)
            script = (
                'import fcntl, os, sys\n'
                'fd = os.open(sys.argv[1], os.O_RDONLY)\n'
                'try:\n'
                '    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n'
                'except BlockingIOError:\n'
                '    sys.exit(3)\n'
            )

            def check_lock():
                return subprocess.run([sys.executable, '-c', script, str(directory / '.control-plane.drill.lock')],
                                      capture_output=True, check=False, timeout=5).returncode

            with mock.patch.object(control_drill_report, 'alert_drill_failure') as alert:
                with control_drill_report.control_exercise(environ, enabled=True) as exercise:
                    self.assertFalse(path.exists())
                    self.assertEqual(check_lock(), 3)
                    exercise.captured_at = captured
                    exercise.verified = True
                alert.assert_not_called()
                self.assertEqual(check_lock(), 0)
            report = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual((report['verified'], report['binding_sha256']), (True, None))

    def test_raised_control_exercise_publishes_failure_and_preserves_the_error(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            environ = {reports.REPORT_DIR_ENV: str(directory)}
            path = directory / 'control-plane.drill.json'
            original = BackupError('exercise failed')
            with mock.patch.object(control_drill_report, 'alert_drill_failure') as alert:
                with self.assertRaises(BackupError) as raised:
                    with control_drill_report.control_exercise(environ, enabled=True):
                        raise original
            self.assertIs(raised.exception, original)
            self.assertFalse(json.loads(path.read_text(encoding='utf-8'))['verified'])
            alert.assert_called_once_with('control-plane', control_drill_report.REASON_UNVERIFIED, environ)
