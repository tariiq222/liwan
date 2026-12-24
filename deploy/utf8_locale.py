"""Skip markers for tests that prove a shell check ignores the caller's locale.

A range such as [a-z] or [0-9] in bash `=~` or `grep -E` widens past ASCII only where a UTF-8 collation does so (glibc with
en_US.UTF-8 installed). Anywhere else such a test would pass without the fix, so it is skipped with the reason.
"""
import os
import subprocess
import unittest

UTF8 = 'en_US.UTF-8'


def _widens(command):
    return subprocess.run(command, env={**os.environ, 'LC_ALL': UTF8}, capture_output=True, check=False).returncode == 0


needs_widening_bash = unittest.skipUnless(
    _widens(['bash', '-c', '[[ \u00e9 =~ ^[a-z]$ ]]']), f'bash =~ does not widen [a-z] under {UTF8} here (locale or glibc absent)')
needs_widening_grep = unittest.skipUnless(
    _widens(['sh', '-c', "printf '\u00e9' | grep -Eqx '[a-z]'"]), f'grep -E does not widen [a-z] under {UTF8} here (locale or glibc absent)')
