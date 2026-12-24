"""A locale in which shell ranges widen, for tests that prove a shell check ignores the caller's locale.

A range such as [a-z] or [0-9] in bash `=~`, `case` or `grep -E` can widen past ASCII under en_US.UTF-8. Such a test passes
without the fix where nothing widens, so it must not run there. When the installed locale widens nothing, one is built into a
temporary directory with `localedef` (nothing is installed). Where that is impossible too the test is skipped with the
reason, or fails when LIWAN_REQUIRE_UTF8_LOCALE is set (deploy/ci/static.sh sets it on CI).
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UTF8 = 'en_US.UTF-8'
REQUIRED_VARIABLE = 'LIWAN_REQUIRE_UTF8_LOCALE'
BASH_REGEX = ['bash', '-c', '[[ \u00e9 =~ ^[a-z]$ ]]']
# bash `case` widens letters on macOS and only digits on glibc.
BASH_CASE = ['bash', '-c', 'case B in [a-f]) exit 0;; esac; case \u0665 in [0-9]) exit 0;; esac; exit 1']
BASH_CASE_DIGITS = ['bash', '-c', 'case \u0665 in [0-9]) exit 0;; esac; exit 1']
GREP = ['sh', '-c', "printf '\u00e9' | grep -Eqx '[a-z]'"]


def _widens(command, locale_env):
    return subprocess.run(command, env={**os.environ, **locale_env}, capture_output=True, check=False).returncode == 0


def _build():
    """The environment of an en_US.UTF-8 built for this process only, or None when this system cannot build one."""
    if not (Path('/usr/share/i18n').is_dir() and shutil.which('localedef')):
        return None
    directory = tempfile.mkdtemp(prefix='liwan-locale-')
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    subprocess.run(['localedef', '-i', 'en_US', '-f', 'UTF-8', f'{directory}/{UTF8}'], capture_output=True, check=False)
    return {'LC_ALL': UTF8, 'LOCPATH': directory}


def _locale_env():
    """What a test puts in the environment of the script it runs, reported once in the output."""
    listed = subprocess.run(['locale', '-a'], capture_output=True, text=True, errors='replace', check=False).stdout.split()
    env, used = {'LC_ALL': UTF8}, 'the installed one'
    if not any(_widens(command, env) for command in (BASH_REGEX, BASH_CASE)):
        built = _build()
        if built and _widens(BASH_REGEX, built):
            env, used = built, f'one built in {built["LOCPATH"]}'
        else:
            used = 'none that widens a shell range'
    installed = ', '.join(name for name in listed if name.lower().startswith('en_us')) or 'no en_US locale'
    print(f'utf8_locale: this system lists {installed}; {UTF8} used: {used}', file=sys.stderr)
    return env


UTF8_ENV = _locale_env()


def _needs(command, what):
    if _widens(command, UTF8_ENV):
        return lambda test: test
    reason = f'{what} does not widen under {UTF8} here (locale or C library without it)'
    if not os.environ.get(REQUIRED_VARIABLE):
        return unittest.skip(reason)

    def fail(case):
        case.fail(f'{reason}; {REQUIRED_VARIABLE} is set, so this test must run')

    def refuse(test):
        if isinstance(test, type):
            test.setUp = fail
            return test
        return fail

    return refuse


needs_widening_bash = _needs(BASH_REGEX, 'bash =~')
needs_widening_case = _needs(BASH_CASE, 'a bash case range')
needs_widening_case_digits = _needs(BASH_CASE_DIGITS, 'a bash case digit range')
needs_widening_grep = _needs(GREP, 'grep -E')
