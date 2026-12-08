# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The telephony package renderer: what it writes, what it refuses, and what it must never print."""
from __future__ import annotations

import io
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from deploy.release.common import parse_env_text
from deploy.telephony import render

PACKAGE = Path(__file__).resolve().parents[1]
ENV_EXAMPLE = PACKAGE / 'env.example'
EXPECTED = [
    'asterisk/ari.conf',
    'asterisk/cel.conf',
    'asterisk/cel_custom.conf',
    'asterisk/extconfig.conf',
    'asterisk/extensions.conf',
    'asterisk/http.conf',
    'asterisk/logger.conf',
    'asterisk/modules.conf',
    'asterisk/pjsip.conf',
    'asterisk/res_pgsql.conf',
    'asterisk/rtp.conf',
    'asterisk/sorcery.conf',
    'compose.yml',
    'coturn/turnserver.conf',
    'logrotate/telephony-cel',
    'postgres/01-schema.sql',
    'postgres/02-seed.sql',
    'test-page/index.html',
]
# The agent's CEL columns, in its order (apps/pbx-agent/src/pbx_agent/cel.py, CEL_COLUMNS). The rendered
# cel_custom.conf must write one value per position; Asterisk names some values differently and has no CEL sequence
# column, so the mapping below is what the file must contain.
AGENT_CEL_COLUMNS = (
    'eventtype', 'eventtime', 'cidname', 'cidnum', 'cidani', 'cidrdnis', 'ciddnid', 'exten', 'context', 'channame',
    'appname', 'appdata', 'amaflags', 'accountcode', 'uniqueid', 'linkedid', 'userfield', 'peeraccount', 'sequence',
)
ASTERISK_CEL_FIELDS = (
    'eventtype', 'eventtime', 'name', 'num', 'ani', 'rdnis', 'dnid', 'exten', 'context', 'channame', 'appname',
    'appdata', 'amaflags', 'accountcode', 'uniqueid', 'linkedid', 'userfield', 'peeraccount', '"0"',
)
# The environment contract of the agent service, copied from apps/pbx-agent/src/pbx_agent/settings.py
# (Settings.from_env) when the 2026-11-25 brief fixed it. The rendered Compose file must set every one of these names,
# or the agent refuses to boot or silently loses a value.
SERVICE_ENVIRONMENT = (
    'PBX_ARI_URL',
    'PBX_ARI_USERNAME',
    'PBX_ARI_PASSWORD',
    'PBX_DATABASE',
    'PBX_EVENTS_KEY',
    'PBX_REVERSE_KEY',
    'PBX_KEYS_FILE',
    'PBX_ODOO_EVENTS_URL',
    'PBX_RECORDINGS_DIR',
    'PBX_RECORDINGS_MIN_FREE_BYTES',
    'PBX_QUEUE_PATH',
    'PBX_CEL_PATH',
    'PBX_PUBLIC_HOST',
    'PBX_LISTEN_HOST',
    'PBX_LISTEN_PORT',
    'PBX_RECONCILE_SECONDS',
    'PBX_LINE_ENDPOINT',
    'PBX_INBOUND_CONTEXT',
    'PBX_DB_URL',
    'PBX_PUBLIC_WS_URL',
    'PBX_STUN_URL',
    'PBX_TURN_URL',
    'PBX_TURN_SECRET',
    'PBX_SESSION_SECONDS',
    'PBX_SESSION_OVERLAP_SECONDS',
    'PBX_PJSIP_TRANSPORT',
    'PBX_PJSIP_CONTEXT',
    'PBX_SIP_HOST',
    'PBX_SIP_PORT',
    'PBX_STATIC_ADDRESS',
)
SECRETS = (
    'ari-secret-value',
    'pbx-db-secret-value',
    'secret-101-value',
    'secret-102-value',
    'secret-103-value',
    'trunk-secret-value',
    'turn-secret-value-that-is-long-enough-32',
    'events-key-value',
    'reverse-key-value',
)
FIXED = {
    'LIWAN_TELEPHONY_COMPANY_ID': 'acme',
    'LIWAN_TELEPHONY_HOST_NAME': 'acme.liwan.example',
    'LIWAN_TELEPHONY_SIP_DNS_NAME': 'sip.acme.liwan.example',
    'LIWAN_TELEPHONY_DATABASE': 'liwan_acme',
    'LIWAN_TELEPHONY_STATIC_ADDRESS': '192.0.2.10',
    'LIWAN_TELEPHONY_SIP_PORT': '5062',
    'LIWAN_TELEPHONY_RTP_START': '40100',
    'LIWAN_TELEPHONY_RTP_END': '40200',
    'LIWAN_TELEPHONY_TRUNK_AUTH': 'credentials',
    'LIWAN_TELEPHONY_MODE_B_DEVICES': 'false',
    'LIWAN_TELEPHONY_TRUNK_HOST': 'sip.provider.example',
    'LIWAN_TELEPHONY_TRUNK_PORT': '5060',
    'LIWAN_TELEPHONY_TRUNK_USERNAME': 'acme-trunk',
    'LIWAN_TELEPHONY_TRUNK_PASSWORD': 'trunk-secret-value',
    'LIWAN_TELEPHONY_TRUNK_FROM_USER': '966500000000',
    'LIWAN_TELEPHONY_TRUNK_CALLER_ID': '966500000000',
    'LIWAN_TELEPHONY_TRUNK_DIAL_PREFIX': '',
    'LIWAN_TELEPHONY_TRUNK_CODECS': 'ulaw,alaw',
    'LIWAN_TELEPHONY_ARI_USER': 'liwan-agent',
    'LIWAN_TELEPHONY_ARI_PASSWORD': 'ari-secret-value',
    'LIWAN_TELEPHONY_PBX_DB_PASSWORD': 'pbx-db-secret-value',
    'LIWAN_TELEPHONY_EXTENSION_101_PASSWORD': 'secret-101-value',
    'LIWAN_TELEPHONY_EXTENSION_102_PASSWORD': 'secret-102-value',
    'LIWAN_TELEPHONY_EXTENSION_103_PASSWORD': 'secret-103-value',
    'LIWAN_TELEPHONY_TURN_PUBLISHED': 'true',
    'LIWAN_TELEPHONY_ADDRESS_DEDICATED': 'true',
    'LIWAN_TELEPHONY_TURN_PORT': '3478',
    'LIWAN_TELEPHONY_TURN_MIN_PORT': '40201',
    'LIWAN_TELEPHONY_TURN_MAX_PORT': '40250',
    'LIWAN_TELEPHONY_TURN_SECRET': 'turn-secret-value-that-is-long-enough-32',
    'LIWAN_TELEPHONY_STUN_URL': 'stun:192.0.2.10:3478',
    'LIWAN_TELEPHONY_TURN_URL': 'turn:192.0.2.10:3478',
    'LIWAN_TELEPHONY_SESSION_SECONDS': '120',
    'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS': '30',
    'LIWAN_TELEPHONY_TURN_USER_QUOTA': '4',
    'LIWAN_TELEPHONY_TURN_TOTAL_QUOTA': '100',
    'LIWAN_TELEPHONY_TURN_MAX_BPS': '800000',
    'LIWAN_TELEPHONY_EVENTS_URL': 'https://acme.liwan.example/api/v1/telephony/events',
    'LIWAN_TELEPHONY_EVENTS_KEY': 'events-key-value',
    'LIWAN_TELEPHONY_REVERSE_KEY': 'reverse-key-value',
    'LIWAN_TELEPHONY_LINE_STATE': 'available',
    'LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND': 'liwan-recording-announcement',
    'LIWAN_TELEPHONY_RECORDINGS_MIN_FREE_BYTES': '536870912',
    'LIWAN_TELEPHONY_RECONCILE_SECONDS': '300',
    'LIWAN_TELEPHONY_UNAVAILABLE_SOUND': 'ss-noservice',
    'LIWAN_IMAGE_TAG': 'test-image-tag',
}


def pjsip_objects(text):
    """The pjsip.conf sections grouped by name, one dict of options per section. Asterisk keeps sections of different
    ``type`` apart, so the same name can hold an endpoint, an auth and an aor at once, as the extensions do. A section
    written as ``[name](parent)`` takes the options it does not set from every section called ``parent``."""
    objects = {}
    # Each entry is (name, parent, options); inheritance is resolved once the whole file is read.
    entries = []
    parts = re.split(r'^\[([^\]]+)\](?:\(([^)]*)\))?\s*$', text, flags=re.M)
    for name, parent, body in zip(parts[1::3], parts[2::3], parts[3::3]):
        options = {}
        for line in body.splitlines():
            line = line.split(';', 1)[0].strip()
            if line and '=' in line:
                key, value = line.split('=', 1)
                options[key.strip()] = value.strip()
        entries.append((name, parent, options))
    for name, parent, options in entries:
        if parent and parent != '!':
            for inherited in entries:
                if inherited[0] == parent:
                    options = {**inherited[2], **options}
        objects.setdefault(name, []).append(options)
    return objects


def types_of(objects, name):
    """The ``type`` of every section called ``name``; ``(!)`` templates carry their type the same way."""
    return {section.get('type') for section in objects.get(name, [])}


def asterisk_matches(pattern, extension):
    """A minimal matcher for the subset of Asterisk patterns this package writes: ``X``, ``Z``, ``N``, ``.`` and a
    character set."""
    body = pattern.removeprefix('_')
    pieces, index = [], 0
    while index < len(body):
        char = body[index]
        if char == '.':
            pieces.append('.+')
        elif char == 'X':
            pieces.append('[0-9]')
        elif char == 'Z':
            pieces.append('[1-9]')
        elif char == 'N':
            pieces.append('[2-9]')
        elif char == '[':
            end = body.index(']', index)
            pieces.append(body[index:end + 1])
            index = end
        else:
            pieces.append(re.escape(char))
        index += 1
    return re.fullmatch(''.join(pieces), extension) is not None


def pattern_rank(pattern):
    """Asterisk's order among matching patterns: position by position, the one whose character there admits fewer
    digits wins, and `.` (anything, one or more) admits the most. A plain extension ranks first."""
    if not pattern.startswith('_'):
        return ()
    sizes, body, index = [], pattern[1:], 0
    while index < len(body):
        char = body[index]
        if char == '[':
            end = body.index(']', index)
            sizes.append(len(body[index + 1:end]))
            index = end
        else:
            sizes.append({'X': 10, 'Z': 9, 'N': 8, '.': 100}.get(char, 1))
        index += 1
    return tuple(sizes)


def outbound_route(extensions, number):
    """The first application [outbound] runs for ``number``: the matching pattern Asterisk ranks first."""
    block = extensions.split('\n[outbound]\n', 1)[1].split('\n[dial-outbound]\n', 1)[0]
    entries = re.findall(r'^exten => ([^,]+),1,(.*)$', block, re.MULTILINE)
    matching = [(pattern, action) for pattern, action in entries
                if (pattern == number if not pattern.startswith('_') else asterisk_matches(pattern, number))]
    if not matching:
        return None
    return min(matching, key=lambda entry: pattern_rank(entry[0]))[1]


class ComposeLoader(yaml.SafeLoader):
    """A safe loader that understands the Compose `!override` tag the local overlay uses."""


ComposeLoader.add_constructor('!override', lambda loader, node: loader.construct_sequence(node))


def write_env(directory, values=None):
    path = Path(directory) / 'telephony.env'
    path.write_text(''.join(f'{name}={value}\n' for name, value in (values or FIXED).items()), encoding='utf-8')
    return path


def run(*arguments):
    with mock.patch('sys.stdout', new_callable=io.StringIO) as stdout, \
            mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
        code = render.main([str(argument) for argument in arguments])
    return code, stdout.getvalue(), stderr.getvalue()


class RenderedPackage(unittest.TestCase):
    def test_files_are_readable_inside_a_private_directory_and_every_secret_reaches_its_own_file(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            code, stdout, stderr = run('--env', write_env(directory), '--out', out)
            self.assertEqual((0, ''), (code, stderr))
            self.assertEqual(EXPECTED, sorted(path.relative_to(out).as_posix() for path in out.rglob('*') if path.is_file()))
            for path in out.rglob('*'):
                if path.is_file():
                    # The container's non-root Asterisk user reads its configuration; the 0700 directory is the boundary.
                    self.assertEqual(0o644, stat.S_IMODE(path.stat().st_mode), path)
            self.assertEqual(0o700, stat.S_IMODE(out.stat().st_mode))
            self.assertTrue(stdout.splitlines()[-1].startswith('render: 18 files written to '), stdout)
            self.assertIn('secret-101-value', (out / 'postgres/02-seed.sql').read_text())
            self.assertIn('secret-103-value', (out / 'asterisk/pjsip.conf').read_text())
            self.assertIn('pbx-db-secret-value', (out / 'asterisk/res_pgsql.conf').read_text())
            self.assertIn('turn-secret-value', (out / 'coturn/turnserver.conf').read_text())

    def test_an_existing_output_directory_is_tightened_to_private(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            out.mkdir()
            out.chmod(0o755)
            self.assertEqual(0, run('--env', write_env(directory), '--out', out)[0])
            self.assertEqual(0o700, stat.S_IMODE(out.stat().st_mode))

    def test_a_secret_never_appears_on_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            code, stdout, _ = run('--env', write_env(directory), '--out', Path(directory) / 'package')
            self.assertEqual(0, code)
            for secret in SECRETS:
                self.assertNotIn(secret, stdout)
            self.assertIn('render: wrote ', stdout)

    def test_every_shape_leaves_no_marker_and_no_unfilled_placeholder(self):
        for overrides in ({}, {'LIWAN_TELEPHONY_TRUNK_AUTH': 'ip'}, {'LIWAN_TELEPHONY_MODE_B_DEVICES': 'true'}):
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / 'package'
                self.assertEqual(0, run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)[0])
                for path in out.rglob('*'):
                    if path.is_file() and path.suffix != '.html':
                        text = path.read_text()
                        self.assertNotIn('# @if', text, path)
                        self.assertNotIn('# @endif', text, path)
                        self.assertNotIn('{{', text, path)

    def test_the_second_render_is_refused_without_the_flag_and_rewrites_with_it(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            env = write_env(directory)
            self.assertEqual(0, run('--env', env, '--out', out)[0])
            before = (out / 'postgres/02-seed.sql').read_text()
            code, _, error = run('--env', env, '--out', out)
            self.assertEqual(1, code)
            self.assertIn('not empty', error)
            self.assertEqual(before, (out / 'postgres/02-seed.sql').read_text())
            changed = write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_EXTENSION_101_PASSWORD': 'another-101-secret'})
            self.assertEqual(0, run('--env', changed, '--out', out, '--force')[0])
            after = (out / 'postgres/02-seed.sql').read_text()
            self.assertIn('another-101-secret', after)
            self.assertNotIn('secret-101-value', after)

    def test_a_missing_variable_is_refused_by_name_and_writes_nothing(self):
        lacking = {name: value for name, value in FIXED.items() if name != 'LIWAN_TELEPHONY_ARI_PASSWORD'}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            code, _, error = run('--env', write_env(directory, lacking), '--out', out)
            self.assertEqual(1, code)
            self.assertIn('LIWAN_TELEPHONY_ARI_PASSWORD', error)
            self.assertFalse(out.exists())

    def test_a_value_that_would_start_a_comment_is_refused_by_name_only(self):
        for name in ('LIWAN_TELEPHONY_ARI_PASSWORD', 'LIWAN_TELEPHONY_TURN_SECRET'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, name: 'value; not-a-password-really'}), '--out',
                                     Path(directory) / 'package')
                self.assertEqual(1, code)
                self.assertIn(name, error)
                self.assertNotIn('not-a-password-really', error)

    def test_an_overlapping_rtp_and_turn_range_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _, error = run('--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_TURN_MIN_PORT': '40150'}),
                                 '--out', Path(directory) / 'package')
            self.assertEqual(1, code)
            self.assertIn('LIWAN_TELEPHONY_TURN_MIN_PORT', error)

    def test_an_invalid_company_tag_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _, error = run('--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_COMPANY_ID': 'Acme; rm -rf'}),
                                 '--out', Path(directory) / 'package')
            self.assertEqual(1, code)
            self.assertIn('LIWAN_TELEPHONY_COMPANY_ID', error)

    def test_a_bad_database_or_interval_is_refused_by_name(self):
        for overrides, name in (
                ({'LIWAN_TELEPHONY_DATABASE': 'liwan-acme'}, 'LIWAN_TELEPHONY_DATABASE'),
                ({'LIWAN_TELEPHONY_RECONCILE_SECONDS': '10'}, 'LIWAN_TELEPHONY_RECONCILE_SECONDS')):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, **overrides}), '--out',
                                     Path(directory) / 'package')
                self.assertEqual(1, code)
                self.assertIn(name, error)

    def test_the_tracked_env_example_renders(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            code, stdout, error = run('--env', ENV_EXAMPLE, '--out', out)
            self.assertEqual((0, ''), (code, error))
            self.assertTrue(stdout.splitlines()[-1].startswith('render: 18 files written to '))

    def test_pbx_db_password_refuses_missing_and_non_uri_safe_characters_without_leaking(self):
        lacking = {name: value for name, value in FIXED.items() if name != 'LIWAN_TELEPHONY_PBX_DB_PASSWORD'}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            code, _, error = run('--env', write_env(directory, lacking), '--out', out)
            self.assertEqual(1, code)
            self.assertIn('LIWAN_TELEPHONY_PBX_DB_PASSWORD', error)
            self.assertFalse(out.exists())
            ok_out = Path(directory) / 'ok'
            self.assertEqual(
                0,
                run('--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_PBX_DB_PASSWORD': 'Abc019._~-'}),
                    '--out', ok_out)[0],
            )
        for bad in (
            'secret with space',
            'secret;drop',
            'secret#comment',
            "secret'quote",
            'secret/slash',
            'secret@at',
            'secret%pct',
            'secret?query',
            'secret[0]',
            'secret]1',
        ):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_PBX_DB_PASSWORD': bad}),
                                     '--out', Path(directory) / 'package')
                self.assertEqual(1, code)
                self.assertIn('LIWAN_TELEPHONY_PBX_DB_PASSWORD', error)
                self.assertNotIn(bad, error)

    def test_stun_and_turn_urls_are_optional_and_scheme_validated(self):
        omitted = {name: value for name, value in FIXED.items()
                   if name not in ('LIWAN_TELEPHONY_STUN_URL', 'LIWAN_TELEPHONY_TURN_URL')}
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(0, run('--env', write_env(directory, omitted), '--out', Path(directory) / 'p1')[0])
            empty = {**omitted, 'LIWAN_TELEPHONY_STUN_URL': '', 'LIWAN_TELEPHONY_TURN_URL': ''}
            self.assertEqual(0, run('--env', write_env(directory, empty), '--out', Path(directory) / 'p2')[0])
            tls = {**FIXED, 'LIWAN_TELEPHONY_STUN_URL': 'stuns:stun.acme.example:5349',
                   'LIWAN_TELEPHONY_TURN_URL': 'turns:turn.acme.example:5349'}
            self.assertEqual(0, run('--env', write_env(directory, tls), '--out', Path(directory) / 'p3')[0])
        for name, bad in (
            ('LIWAN_TELEPHONY_STUN_URL', 'http://stun.acme.example:3478'),
            ('LIWAN_TELEPHONY_STUN_URL', 'turn:192.0.2.10:3478'),
            ('LIWAN_TELEPHONY_STUN_URL', 'stun:'),
            ('LIWAN_TELEPHONY_STUN_URL', 'stun:host with space'),
            ('LIWAN_TELEPHONY_TURN_URL', 'https://turn.acme.example:3478'),
            ('LIWAN_TELEPHONY_TURN_URL', 'stun:192.0.2.10:3478'),
            ('LIWAN_TELEPHONY_TURN_URL', 'turn:'),
            ('LIWAN_TELEPHONY_TURN_URL', 'turn:host with space'),
        ):
            with self.subTest(name=name, bad=bad), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, name: bad}), '--out',
                                     Path(directory) / 'package')
                self.assertEqual(1, code)
                self.assertIn(name, error)

    def test_session_lifetime_and_overlap_defaults_and_bounds(self):
        omitted = {name: value for name, value in FIXED.items()
                   if name not in ('LIWAN_TELEPHONY_SESSION_SECONDS', 'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS')}
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(0, run('--env', write_env(directory, omitted), '--out', Path(directory) / 'p1')[0])
            edge = {**FIXED, 'LIWAN_TELEPHONY_SESSION_SECONDS': '30',
                    'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS': '0'}
            self.assertEqual(0, run('--env', write_env(directory, edge), '--out', Path(directory) / 'p2')[0])
        for overrides, expected_name in (
            ({'LIWAN_TELEPHONY_SESSION_SECONDS': '29'}, 'LIWAN_TELEPHONY_SESSION_SECONDS'),
            ({'LIWAN_TELEPHONY_SESSION_SECONDS': '121'}, 'LIWAN_TELEPHONY_SESSION_SECONDS'),
            ({'LIWAN_TELEPHONY_SESSION_SECONDS': 'abc'}, 'LIWAN_TELEPHONY_SESSION_SECONDS'),
            ({'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS': '61'}, 'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS'),
            ({'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS': '-1'}, 'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS'),
            ({'LIWAN_TELEPHONY_SESSION_SECONDS': '30', 'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS': '30'},
             'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS'),
            ({'LIWAN_TELEPHONY_SESSION_SECONDS': '40', 'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS': '50'},
             'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS'),
        ):
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, **overrides}), '--out',
                                     Path(directory) / 'package')
                self.assertEqual(1, code)
                self.assertIn(expected_name, error)

    def test_the_removed_recording_keys_are_ignored_and_leave_no_trace(self):
        """The policy and the retention period are company settings now. An env file that still carries them renders,
        and neither the keys nor their values reach a rendered file: the renderer validates only what it writes."""
        legacy = {**FIXED, 'LIWAN_TELEPHONY_RECORDING_POLICY': 'on_demand',
                  'LIWAN_TELEPHONY_RECORDING_RETENTION_DAYS': 'not-a-number'}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            code, _, error = run('--env', write_env(directory, legacy), '--out', out)
            self.assertEqual((0, ''), (code, error))
            texts = [path.read_text() for path in out.rglob('*') if path.is_file() and path.suffix != '.html']
        for text in texts:
            self.assertNotIn('RECORDING_POLICY', text)
            self.assertNotIn('RECORDING_RETENTION_DAYS', text)
            self.assertNotIn('on_demand', text)

    def test_the_announcement_sound_is_required_and_validated_like_its_sibling(self):
        lacking = {name: value for name, value in FIXED.items()
                   if name != 'LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND'}
        with tempfile.TemporaryDirectory() as directory:
            code, _, error = run('--env', write_env(directory, lacking), '--out', Path(directory) / 'package')
            self.assertEqual(1, code)
            self.assertIn('LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND', error)
        for bad in ('a sound with spaces', 'prompt; not-a-sound'):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as directory:
                code, _, error = run(
                    '--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND': bad}),
                    '--out', Path(directory) / 'package',
                )
                self.assertEqual(1, code)
                self.assertIn('LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND', error)


class ComposeShape(unittest.TestCase):
    def compose(self, directory, **overrides):
        out = Path(directory) / 'package'
        self.assertEqual(0, run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)[0])
        return yaml.safe_load((out / 'compose.yml').read_text())

    def test_the_rtp_block_is_published_in_every_mode_and_the_sip_port_only_for_ip_auth_or_mode_b(self):
        cases = (
            ({'LIWAN_TELEPHONY_TRUNK_AUTH': 'credentials', 'LIWAN_TELEPHONY_MODE_B_DEVICES': 'false'}, False),
            ({'LIWAN_TELEPHONY_TRUNK_AUTH': 'credentials', 'LIWAN_TELEPHONY_MODE_B_DEVICES': 'true'}, True),
            ({'LIWAN_TELEPHONY_TRUNK_AUTH': 'ip', 'LIWAN_TELEPHONY_MODE_B_DEVICES': 'false'}, True),
        )
        for overrides, sip in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                published = ' '.join(self.compose(directory, **overrides)['services']['asterisk']['ports'])
                # Design 12.3: the provider's media reaches the company's RTP block in the credentials mode too.
                self.assertIn('${LIWAN_TELEPHONY_RTP_START}', published)
                self.assertEqual(sip, '${LIWAN_TELEPHONY_SIP_PORT}' in published)

    def test_turn_is_published_only_where_this_package_is_the_turn_server(self):
        for value, published in (('true', True), ('false', False)):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                services = self.compose(directory, LIWAN_TELEPHONY_TURN_PUBLISHED=value)['services']
                self.assertEqual(published, 'ports' in services['coturn'])

    def test_the_agent_service_receives_every_variable_of_the_service_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            self.assertEqual(0, run('--env', write_env(directory), '--out', out)[0])
            service = yaml.safe_load((out / 'compose.yml').read_text())['services']['pbx-agent']
        environment = service['environment']
        missing = sorted(set(SERVICE_ENVIRONMENT) - set(environment))
        self.assertEqual([], missing, f'the agent service does not receive {missing}')
        self.assertEqual([], sorted(name for name in environment if name.startswith('PBX_AGENT_')))
        # settings.py refuses PBX_KEYS_FILE together with the two keys; the package passes the keys directly, so the
        # alternative is present but empty rather than left out of the contract.
        self.assertEqual('', environment['PBX_KEYS_FILE'])
        self.assertTrue(environment['PBX_EVENTS_KEY'] and environment['PBX_REVERSE_KEY'])
        self.assertEqual('/recordings/monitor', environment['PBX_RECORDINGS_DIR'])
        self.assertEqual('/var/lib/pbx-agent/queue.sqlite3', environment['PBX_QUEUE_PATH'])
        self.assertEqual('/var/log/asterisk/cel-custom.csv', environment['PBX_CEL_PATH'])
        # The rendered file keeps Compose's own interpolation, so these name the env file variable they take.
        self.assertEqual(
            'postgresql://telephony_pbx:${LIWAN_TELEPHONY_PBX_DB_PASSWORD}@pbx-db:5432/telephony_pbx',
            environment['PBX_DB_URL'],
        )
        self.assertEqual(
            {
                'volumes-init': {'condition': 'service_completed_successfully'},
                'pbx-db': {'condition': 'service_healthy'},
                'asterisk': {'condition': 'service_healthy'},
            },
            service['depends_on'],
        )
        self.assertEqual('${LIWAN_TELEPHONY_HOST_NAME:?}', environment['PBX_PUBLIC_HOST'])
        self.assertEqual('${LIWAN_TELEPHONY_SIP_DNS_NAME:?}', environment['PBX_SIP_HOST'])
        self.assertEqual('${LIWAN_TELEPHONY_SIP_PORT:?}', environment['PBX_SIP_PORT'])
        self.assertEqual('${LIWAN_TELEPHONY_STATIC_ADDRESS:?}', environment['PBX_STATIC_ADDRESS'])
        self.assertEqual('${LIWAN_TELEPHONY_DATABASE:?}', environment['PBX_DATABASE'])
        self.assertEqual('wss://${LIWAN_TELEPHONY_HOST_NAME:?}/ws', environment['PBX_PUBLIC_WS_URL'])
        self.assertEqual('${LIWAN_TELEPHONY_STUN_URL:-}', environment['PBX_STUN_URL'])
        self.assertEqual('${LIWAN_TELEPHONY_TURN_URL:-}', environment['PBX_TURN_URL'])
        self.assertEqual('${LIWAN_TELEPHONY_TURN_SECRET:?}', environment['PBX_TURN_SECRET'])
        self.assertEqual('${LIWAN_TELEPHONY_SESSION_SECONDS:-120}', environment['PBX_SESSION_SECONDS'])
        self.assertEqual('${LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS:-30}', environment['PBX_SESSION_OVERLAP_SECONDS'])
        self.assertEqual('transport-ws', environment['PBX_PJSIP_TRANSPORT'])
        self.assertEqual('from-extension', environment['PBX_PJSIP_CONTEXT'])
        # Static TURN credentials must not remain: pbx-agent mints per-session HMAC credentials from PBX_TURN_SECRET.
        self.assertNotIn('PBX_TURN_USER', environment)
        self.assertNotIn('PBX_TURN_CREDENTIAL', environment)

    def test_the_agent_contract_names_the_line_endpoint_and_the_inbound_context(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            self.assertEqual(0, run('--env', write_env(directory), '--out', out)[0])
            service = yaml.safe_load((out / 'compose.yml').read_text())['services']['pbx-agent']
            environment, healthcheck = service['environment'], ' '.join(service['healthcheck']['test'])
            pjsip = (out / 'asterisk/pjsip.conf').read_text()
            extensions = (out / 'asterisk/extensions.conf').read_text()
        self.assertIn(f'[{environment["PBX_LINE_ENDPOINT"]}]', pjsip)
        self.assertIn(f'[{environment["PBX_PJSIP_TRANSPORT"]}]', pjsip)
        self.assertIn(f'[{environment["PBX_INBOUND_CONTEXT"]}]', extensions)
        self.assertIn(f'[{environment["PBX_PJSIP_CONTEXT"]}]', extensions)
        self.assertIn(f':{environment["PBX_LISTEN_PORT"]}/health', healthcheck)
        self.assertEqual(environment['PBX_LISTEN_PORT'], service['expose'][0])

    def test_the_asterisk_service_runs_non_root_and_capability_free(self):
        with tempfile.TemporaryDirectory() as directory:
            compose = self.compose(directory)
        asterisk = compose['services']['asterisk']
        self.assertEqual('10002:10002', asterisk['user'])
        self.assertEqual(['ALL'], asterisk['cap_drop'])
        self.assertNotIn('cap_add', asterisk)
        self.assertIn('telephony_asterisk_state:/var/lib/asterisk', asterisk['volumes'])
        for conf in ('sorcery.conf', 'extconfig.conf', 'res_pgsql.conf'):
            self.assertIn(f'./asterisk/{conf}:/etc/asterisk/{conf}:ro', asterisk['volumes'])
        self.assertEqual(['/var/run/asterisk:uid=10002,gid=10002,mode=0755'], asterisk['tmpfs'])
        self.assertEqual(['/usr/sbin/asterisk', '-f', '-p'], asterisk['command'])
        # The check is the CLI as the container user (it owns its socket), not a root process that cannot open it.
        self.assertEqual(['CMD', '/usr/sbin/asterisk', '-rx', 'core show uptime'], asterisk['healthcheck']['test'])
        self.assertEqual(
            {
                'volumes-init': {'condition': 'service_completed_successfully'},
                'pbx-db': {'condition': 'service_healthy'},
            },
            asterisk['depends_on'],
        )

    def test_pbx_db_is_hardened_pinned_and_internal_only(self):
        with tempfile.TemporaryDirectory() as directory:
            compose = self.compose(directory)
        db = compose['services']['pbx-db']
        self.assertEqual(
            'postgres:16@sha256:e17e86066e5ef83e0952a9347f5c792b7ece00972e2aa787a6986f471b3dd3d5',
            db['image'],
        )
        self.assertEqual('postgres', db['user'])
        self.assertEqual(['ALL'], db['cap_drop'])
        self.assertNotIn('cap_add', db)
        self.assertIn('no-new-privileges:true', db['security_opt'])
        self.assertTrue(db['read_only'])
        self.assertEqual(['/tmp', '/var/run/postgresql:uid=999,gid=999'], db['tmpfs'])
        self.assertEqual('unless-stopped', db['restart'])
        self.assertEqual(['telephony_internal'], db['networks'])
        self.assertNotIn('ports', db)
        self.assertEqual(['5432'], db['expose'])
        self.assertEqual(
            {
                'POSTGRES_DB': 'telephony_pbx',
                'POSTGRES_USER': 'telephony_pbx',
                'POSTGRES_PASSWORD': '${LIWAN_TELEPHONY_PBX_DB_PASSWORD:?}',
            },
            db['environment'],
        )
        self.assertEqual(
            [
                'telephony_pbx_db:/var/lib/postgresql/data',
                './postgres/01-schema.sql:/docker-entrypoint-initdb.d/01-schema.sql:ro',
                './postgres/02-seed.sql:/docker-entrypoint-initdb.d/02-seed.sql:ro',
            ],
            db['volumes'],
        )
        self.assertEqual(['CMD-SHELL', 'pg_isready -U telephony_pbx -d telephony_pbx'], db['healthcheck']['test'])
        self.assertEqual('${LIWAN_TELEPHONY_COMPANY_ID:?}-telephony-pbx-db', compose['volumes']['telephony_pbx_db']['name'])

    def test_the_volume_preparation_job_hands_every_directory_to_the_service_uid(self):
        with tempfile.TemporaryDirectory() as directory:
            compose = self.compose(directory)
        init = compose['services']['volumes-init']
        self.assertEqual('0:0', init['user'])
        self.assertEqual(['ALL'], init['cap_drop'])
        self.assertEqual(['CHOWN', 'DAC_OVERRIDE'], init['cap_add'])
        self.assertEqual('no', init['restart'])
        self.assertEqual('none', init['network_mode'])
        self.assertTrue(init['read_only'])
        self.assertEqual(['telephony_recordings:/var/spool/asterisk', 'telephony_logs:/var/log/asterisk',
                          'telephony_asterisk_state:/var/lib/asterisk', 'telephony_agent_state:/var/lib/pbx-agent'],
                         init['volumes'])
        self.assertIn('chown -R 10002:10002', init['command'][0])
        self.assertEqual({'condition': 'service_completed_successfully'},
                         compose['services']['pbx-agent']['depends_on']['volumes-init'])
        self.assertIn('telephony_asterisk_state', compose['volumes'])

    def test_coturn_has_a_route_off_the_host_when_turn_is_published(self):
        with tempfile.TemporaryDirectory() as directory:
            compose = self.compose(directory)
        networks = compose['services']['coturn']['networks']
        # A container only on an internal network has no path back to the internet, so its published relay cannot work.
        # The uplink alone is enough: coturn relays to Asterisk's published RTP block and has no use for the private network.
        self.assertEqual(['telephony_uplink'], networks)
        self.assertFalse(compose['networks']['telephony_uplink'].get('internal'))

    def test_the_runtime_services_share_the_company_networks(self):
        with tempfile.TemporaryDirectory() as directory:
            compose = self.compose(directory)
        self.assertEqual(['asterisk', 'coturn', 'pbx-agent', 'pbx-db'],
                         sorted(name for name in compose['services'] if name != 'volumes-init'))
        self.assertTrue(compose['networks']['telephony_internal']['internal'])
        self.assertNotIn('ports', compose['services']['pbx-agent'])
        self.assertNotIn('ports', compose['services']['pbx-db'])
        for name in ('asterisk', 'pbx-agent', 'pbx-db'):
            self.assertIn('telephony_internal', compose['services'][name]['networks'])
        # coturn reaches Asterisk through the published RTP block, so it never joins the network that holds ARI and pbx-db.
        self.assertNotIn('telephony_internal', compose['services']['coturn']['networks'])
        self.assertNotIn('telephony_uplink', compose['services']['pbx-db']['networks'])
        self.assertNotIn('networks', compose['services']['volumes-init'])


class CelReconciliation(unittest.TestCase):
    """The CEL CSV the agent tails (design 4.6): one path, one column order, one shared volume."""

    def rendered(self, directory):
        out = Path(directory) / 'package'
        self.assertEqual(0, run('--env', write_env(directory), '--out', out)[0])
        return out

    def test_the_custom_config_writes_the_agents_columns_to_the_agents_path(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.rendered(directory)
            service = yaml.safe_load((out / 'compose.yml').read_text())['services']['pbx-agent']
            cel_path = service['environment']['PBX_CEL_PATH']
            text = (out / 'asterisk/cel_custom.conf').read_text()
        self.assertEqual('/var/log/asterisk/cel-custom.csv', cel_path)
        # Asterisk's CEL custom backend names each output file after its section, so the section is the agent's path.
        self.assertIn(f'[{cel_path}]', text)
        fields = next(line.split('=', 1)[1].strip() for line in text.splitlines() if line.startswith('fields ='))
        self.assertEqual(list(ASTERISK_CEL_FIELDS), fields.split(','))
        self.assertEqual(len(AGENT_CEL_COLUMNS), len(ASTERISK_CEL_FIELDS))
        self.assertIn('quoting_method = all', text)

    def test_both_containers_mount_the_shared_log_volume_read_write(self):
        with tempfile.TemporaryDirectory() as directory:
            compose = yaml.safe_load((self.rendered(directory) / 'compose.yml').read_text())
        for name in ('asterisk', 'pbx-agent'):
            with self.subTest(service=name):
                self.assertIn('telephony_logs:/var/log/asterisk', compose['services'][name]['volumes'])
        self.assertEqual('${LIWAN_TELEPHONY_COMPANY_ID:?}-telephony-logs', compose['volumes']['telephony_logs']['name'])
        for mount in ('./asterisk/cel.conf:/etc/asterisk/cel.conf:ro',
                      './asterisk/cel_custom.conf:/etc/asterisk/cel_custom.conf:ro'):
            self.assertIn(mount, compose['services']['asterisk']['volumes'])

    def test_cel_is_enabled_with_the_agents_date_format_and_lifecycle_events(self):
        with tempfile.TemporaryDirectory() as directory:
            text = (self.rendered(directory) / 'asterisk/cel.conf').read_text()
        self.assertIn('enable=yes', text)
        # The agent parses this exact format and reads it as UTC (apps/pbx-agent/src/pbx_agent/events.py).
        self.assertIn('dateformat=%Y-%m-%d %H:%M:%S', text)
        for event in ('CHAN_START', 'ANSWER', 'HANGUP', 'CHAN_END'):
            self.assertIn(event, text)

    def test_the_shipped_rotation_caps_the_file_the_agent_tails(self):
        with tempfile.TemporaryDirectory() as directory:
            text = (self.rendered(directory) / 'logrotate/telephony-cel').read_text()
        self.assertIn('/var/lib/docker/volumes/acme-telephony-logs/_data/cel-custom.csv', text)
        self.assertIn('maxsize 50M', text)
        self.assertIn('copytruncate', text)


class AsteriskShape(unittest.TestCase):
    def rendered(self, directory, **overrides):
        out = Path(directory) / 'package'
        self.assertEqual(0, run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)[0])
        return out

    def test_the_trunk_sections_follow_the_auth_method(self):
        with tempfile.TemporaryDirectory() as directory:
            credentials = (self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH='credentials') / 'asterisk/pjsip.conf').read_text()
            self.assertIn('[trunk-registration]', credentials)
            self.assertIn('[trunk-auth]', credentials)
        with tempfile.TemporaryDirectory() as directory:
            address = (self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH='ip') / 'asterisk/pjsip.conf').read_text()
            self.assertNotIn('[trunk-registration]', address)
            self.assertNotIn('[trunk-auth]', address)
            self.assertIn('external_signaling_address=192.0.2.10', address)

    def test_the_trunk_is_identified_by_the_provider_address_and_never_by_the_from_user(self):
        """The provider-only trunk of design D4/12.3: the only way into ``[trunk]`` is an identify section matching the
        provider's address. Without an explicit ``identify_by`` PJSIP keeps its default ``username,ip``, so any host can
        put the endpoint name ``trunk`` in the From user and be taken for the provider, and the address match the package
        writes is never reached. Both authentication modes promise the same fence for the address, so both write it."""
        for method in ('ip', 'credentials'):
            with self.subTest(method=method), tempfile.TemporaryDirectory() as directory:
                text = (self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH=method) / 'asterisk/pjsip.conf').read_text()
                objects = pjsip_objects(text)
                endpoint = objects['trunk'][0]
                self.assertEqual('endpoint', endpoint['type'])
                self.assertEqual('ip', endpoint['identify_by'])
                identify = objects['trunk-identify'][0]
                self.assertEqual('identify', identify['type'])
                self.assertEqual('trunk', identify['endpoint'])
                self.assertEqual('sip.provider.example', identify['match'])

    def test_the_credentials_trunk_requires_the_provider_credential_on_an_inbound_call(self):
        """The credentials mode names the provider by its username and password, not only by address: an inbound call
        to the trunk is challenged with ``[trunk-auth]``. ``auth`` is the inbound object and ``outbound_auth`` the
        registration's, so the same credential is required in both directions."""
        with tempfile.TemporaryDirectory() as directory:
            text = (self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH='credentials') / 'asterisk/pjsip.conf').read_text()
        endpoint = pjsip_objects(text)['trunk'][0]
        self.assertEqual('trunk-auth', endpoint['auth'])
        self.assertEqual('trunk-auth', endpoint['outbound_auth'])
        self.assertEqual('userpass', pjsip_objects(text)['trunk-auth'][0]['auth_type'])

    def test_a_registered_device_keeps_an_open_inbound_leg_and_no_identify_section(self):
        """The fence is the trunk's alone: a mode-b device registers from any address with its own password, so its
        endpoint must stay usable by username and must never be pinned to the provider's address."""
        with tempfile.TemporaryDirectory() as directory:
            text = (self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH='credentials') / 'asterisk/pjsip.conf').read_text()
        endpoint = pjsip_objects(text)['103'][0]
        self.assertEqual('auth103', endpoint['auth'])
        self.assertNotIn('identify_by', endpoint)
        self.assertEqual([], [name for name in pjsip_objects(text) if name == '103-identify'])

    def test_the_dialplan_records_by_linkedid_under_the_company_policy_and_answers_a_moving_line(self):
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        self.assertIn('MixMonitor(${RECORDINGS_DIR}/${CHANNEL(linkedid)}.wav,b)', extensions)
        # `${linkedid}` is not an Asterisk variable; every recording would land in one file called `.wav`.
        self.assertNotIn('${linkedid}', extensions)
        self.assertIn('LINE_STATE=available', extensions)
        self.assertIn('[line-unavailable]', extensions)
        self.assertIn('Playback(${UNAVAILABLE_SOUND})', extensions)
        self.assertNotIn('_10[123]', extensions)
        self.assertIn(
            'GotoIf($["${DEVICE_STATE(PJSIP/${EXTEN})}"!="INVALID"]?internal,${EXTEN},1:outbound,${EXTEN},1)',
            extensions,
        )
        self.assertIn('Dial(PJSIP/${DIAL_NUMBER}@${ep},60,${limit}${RECORDING_ANNOUNCE_OPTION})', extensions)

    def test_the_recording_policy_is_one_row_read_and_the_announcement_reaches_the_party_that_answers(self):
        """The policy is the company's one row in pbx-db, read once per call. REALTIME_HASH() is one
        ast_load_realtime_all() of that record (Asterisk 22 func_realtime.c), and HASH() exposes the fields of that one
        snapshot, so policy and announce always come from the same read. Both are validated before anything is
        recorded: only `always` records, and only `t` or `f` is a readable announce. The announcement cannot be a
        `Playback` here: this context runs before `Dial`, when the called channel has not answered, so only the caller
        would hear it. It travels as Dial's `A()` option, which Asterisk plays to the called party once the call is
        answered."""
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        block = extensions.split('\n[record-call]\n', 1)[1].split('\n[line-unavailable]\n', 1)[0]
        self.assertNotIn('RECORDING_POLICY', extensions)
        self.assertNotIn('on_demand', extensions)
        self.assertNotIn('RECORDING_REQUESTED', extensions)
        self.assertNotIn('REALTIME_FIELD', extensions)
        # Exactly one realtime read of the one row, and it is the native hash form that returns every field at once.
        self.assertEqual(['REALTIME_HASH(liwan_recording_config,id,1)'], re.findall(r'REALTIME\w*\([^)]*\)', block))
        self.assertIn('Set(HASH(RECORDING_CONFIG)=${REALTIME_HASH(liwan_recording_config,id,1)})', block)
        # Both fields are validated before anything is recorded: only `always` records, and only `t` or `f` is a
        # readable announce, so neither a missing row nor an unknown value can be taken as an intentional no-notice.
        self.assertIn('GotoIf($["${HASH(RECORDING_CONFIG,policy)}"!="always"]?done)', block)
        self.assertIn('GotoIf($["${HASH(RECORDING_CONFIG,announce)}"="f"]?start)', block)
        self.assertIn('GotoIf($["${HASH(RECORDING_CONFIG,announce)}"!="t"]?done)', block)
        # ClearHash before the read: a repeat on the same channel must not answer from the previous row's keys.
        self.assertLess(block.index('ClearHash(RECORDING_CONFIG)'), block.index('REALTIME_HASH('))
        announced = block.index('HASH(RECORDING_CONFIG,announce)')
        option = block.index('Set(RECORDING_ANNOUNCE_OPTION=A(${RECORDING_ANNOUNCE_SOUND}))')
        monitor = block.index('MixMonitor(${RECORDINGS_DIR}/${CHANNEL(linkedid)}.wav,b)')
        # The announcement option comes from the announce field, and the recorder still starts before `Dial`.
        self.assertLess(announced, option)
        self.assertLess(option, monitor)
        # Nothing is played into an unanswered channel, and no stale option survives into an unrecorded call.
        self.assertNotIn('Playback(', block)
        self.assertLess(block.index('Set(RECORDING_ANNOUNCE_OPTION=)'), block.index('HASH(RECORDING_CONFIG,policy)'))
        self.assertIn('RECORDING_ANNOUNCE_SOUND=liwan-recording-announcement', extensions)

    def test_every_dial_call_site_carries_the_recording_announcement_option(self):
        """Every context that records calls plays the announcement to the answering party through the option that
        `[record-call]` sets, so a new `Dial` that drops the variable silently loses the consent notice."""
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        dials = [line for line in extensions.splitlines() if 'Dial(PJSIP/' in line]
        self.assertEqual(3, len(dials), dials)
        for line in dials:
            with self.subTest(line=line):
                # The option rides in Dial's options argument, after the timeout's comma, never as a fourth argument.
                self.assertRegex(line, r',\d+,(\$\{limit\})?\$\{RECORDING_ANNOUNCE_OPTION\}\)$')
                self.assertNotIn('A(', line)

    def test_from_extension_sends_every_non_extension_number_to_the_outbound_allowlist_behind_fail_closed_guards(self):
        """A number that is no extension goes to [outbound], whose allowlist alone decides whether it reaches the trunk;
        a short offline extension is refused there. The digit guards keep their fail-closed polarity."""
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        block = extensions.split('\n[from-extension]\n', 1)[1].split('\n[internal]\n', 1)[0]
        self.assertIn('exten => _X.,1,GotoIf($["${FILTER(0-9,${EXTEN})}"="${EXTEN}"]?allow:reject)', block)
        self.assertIn(
            'same => n(allow),GotoIf($["${DEVICE_STATE(PJSIP/${EXTEN})}"!="INVALID"]?internal,${EXTEN},1:outbound,${EXTEN},1)',
            block,
        )
        self.assertIn('exten => _+X.,1,GotoIf($["${FILTER(0-9,${EXTEN:1})}"="${EXTEN:1}"]?outbound,${EXTEN},1:reject)', block)
        # The length rule is gone: the allowlist replaced it, so no digit count alone opens the trunk.
        self.assertNotIn('LEN(${EXTEN})', block)
        self.assertNotIn('FILTER(0-9+,', extensions)
        self.assertNotRegex(extensions, r'FILTER\([^)]*\)"!="')

    def test_internal_dialplan_guards_digits_and_sets_transfer_context_on_all_call_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        internal = extensions.split('\n[internal]\n', 1)[1].split('\n[outbound]\n', 1)[0]
        self.assertIn('exten => _X.,1,GotoIf($["${FILTER(0-9,${EXTEN})}"="${EXTEN}"]?allow:reject)', internal)
        self.assertIn('same => n(allow),NoOp(Internal call from ${CALLERID(num)} to ${EXTEN})', internal)
        self.assertLess(internal.index('FILTER(0-9,${EXTEN})'),
                        internal.index('Dial(PJSIP/${EXTEN},30,${RECORDING_ANNOUNCE_OPTION})'))
        self.assertIn('Set(__TRANSFER_CONTEXT=from-extension)', internal)
        dial_outbound = extensions.split('\n[dial-outbound]\n', 1)[1].split('\n[outbound-limits]\n', 1)[0]
        self.assertIn('Set(__TRANSFER_CONTEXT=from-extension)', dial_outbound)
        self.assertLess(dial_outbound.index('__TRANSFER_CONTEXT=from-extension'),
                        dial_outbound.index('Dial(PJSIP/${DIAL_NUMBER}@${ep},60,${limit}${RECORDING_ANNOUNCE_OPTION})'))
        inbound = extensions.split('\n[inbound-call]\n', 1)[1].split('\n[record-call]\n', 1)[0]
        self.assertIn('Set(__TRANSFER_CONTEXT=from-extension)', inbound)
        self.assertLess(inbound.index('__TRANSFER_CONTEXT=from-extension'),
                        inbound.index('Dial(PJSIP/${target},30,${RECORDING_ANNOUNCE_OPTION})'))

    def test_inbound_routes_lookup_is_fail_closed_with_phase1_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        inbound = extensions.split('\n[inbound-call]\n', 1)[1].split('\n[record-call]\n', 1)[0]
        # Raw ARG1 is sanitized before any $[...] expression quote or REALTIME_HASH lookup.
        self.assertNotIn('"${ARG1}"', inbound)
        self.assertNotIn('REALTIME_HASH(liwan_inbound_routes,did,${ARG1})', inbound)
        self.assertNotIn('REALTIME_HASH(liwan_inbound_routes,did,+${ARG1})', inbound)
        self.assertIn('Set(LOCAL(clean_did)=${FILTER(+0-9,${ARG1})})', inbound)
        self.assertIn(
            'GotoIf($[${LEN(${clean_did})}=${LEN(${ARG1})} & ${LEN(${clean_did})}>=1 & ${LEN(${clean_did})}<=16]?did_check:fallback)',
            inbound,
        )
        self.assertIn('Set(LOCAL(did_digits)=${IF($["${clean_did:0:1}"="+"]?${clean_did:1}:${clean_did})})', inbound)
        self.assertIn('GotoIf($["${FILTER(0-9,${did_digits})}"="${did_digits}" & ${LEN(${did_digits})}>=1]?lookup:fallback)', inbound)
        self.assertIn('ClearHash(INBOUND_ROUTE)', inbound)
        self.assertIn('Set(HASH(INBOUND_ROUTE)=${REALTIME_HASH(liwan_inbound_routes,did,${clean_did})})', inbound)
        self.assertIn('Set(HASH(INBOUND_ROUTE)=${REALTIME_HASH(liwan_inbound_routes,did,+${clean_did})})', inbound)
        self.assertIn('GotoIf($["${FILTER(0-9,${target})}"="${target}"]?checklen:unavail)', inbound)
        self.assertIn('GotoIf($[${LEN(${target})}>=2 & ${LEN(${target})}<=10]?checkdev:unavail)', inbound)
        self.assertIn('GotoIf($["${DEVICE_STATE(PJSIP/${target})}"!="INVALID"]?ring:unavail)', inbound)
        self.assertIn('same => n(fallback),Set(LOCAL(target)=101)', inbound)
        self.assertIn('Dial(PJSIP/${target},30,${RECORDING_ANNOUNCE_OPTION})', inbound)
        self.assertLess(inbound.index('Set(LOCAL(clean_did)='), inbound.index('ClearHash(INBOUND_ROUTE)'))
        self.assertLess(inbound.index('ClearHash(INBOUND_ROUTE)'), inbound.index('REALTIME_HASH(liwan_inbound_routes'))

    def test_outbound_config_lookup_validates_endpoint_and_falls_back_to_trunk(self):
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        dial = extensions.split('\n[dial-outbound]\n', 1)[1].split('\n[outbound-limits]\n', 1)[0]
        self.assertIn('Set(LOCAL(ep)=trunk)', dial)
        self.assertIn('Set(LOCAL(prefix)=${TRUNK_DIAL_PREFIX})', dial)
        self.assertIn('Set(LOCAL(cid)=${TRUNK_CALLER_ID})', dial)
        self.assertIn('Set(LOCAL(line_cap)=${OUTBOUND_MAX_CALLS})', dial)
        self.assertIn('ClearHash(OUTBOUND_CFG)', dial)
        self.assertIn('Set(HASH(OUTBOUND_CFG)=${REALTIME_HASH(liwan_outbound_config,id,1)})', dial)
        self.assertIn('FILTER(0-9A-Za-z_-,${cfg_ep})', dial)
        self.assertIn('${LEN(${cfg_ep})}<=64', dial)
        self.assertIn('Set(LOCAL(prefix)=${HASH(OUTBOUND_CFG,dial_prefix)})', dial)
        self.assertIn('Set(LOCAL(cfg_cap)=${HASH(OUTBOUND_CFG,max_concurrent)})', dial)
        self.assertIn('ExecIf($[${cfg_cap}>=1 & ${cfg_cap}<${OUTBOUND_MAX_CALLS}]?Set(LOCAL(line_cap)=${cfg_cap}))', dial)
        self.assertIn('Set(CALLERID(num)=${cid})', dial)
        self.assertIn('Dial(PJSIP/${DIAL_NUMBER}@${ep},60,${limit}${RECORDING_ANNOUNCE_OPTION})', dial)
        self.assertLess(dial.index('ClearHash(OUTBOUND_CFG)'), dial.index('REALTIME_HASH(liwan_outbound_config'))

    def test_the_dialling_context_checks_the_digits_and_the_e164_length_again_before_any_dial(self):
        """[outbound] patterns ending in `.` match any character, so [dial-outbound] repeats the fail-closed digit guard
        (one optional leading `+`) and bounds the length at 15 digits after `+` or 17 with `00` before `Dial`."""
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        block = extensions.split('\n[dial-outbound]\n', 1)[1].split('\n[outbound-limits]\n', 1)[0]
        guard = block.index('GotoIf($["${FILTER(0-9,${digits})}"="${digits}"]?allow:reject)')
        length = block.index('${LEN(${digits})}<=15 | ("${EXTEN:0:2}"="00" & ${LEN(${digits})}<=17)]?checked:long)')
        dial = block.index('Dial(PJSIP/${DIAL_NUMBER}@${ep}')
        self.assertLess(guard, length)
        self.assertLess(length, dial)
        self.assertIn('same => n(reject),Return()', block)
        self.assertIn('same => n(long),Gosub(outbound-refused,${EXTEN},1(destination))', block)

    def test_every_reference_names_a_section_of_the_type_it_needs(self):
        """A name that exists as another type is not a reference: `aors=aor101` with `[aor101]` is only caught here."""
        for auth in ('credentials', 'ip'):
            with self.subTest(auth=auth), tempfile.TemporaryDirectory() as directory:
                pjsip = (self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH=auth) / 'asterisk/pjsip.conf').read_text()
                objects = pjsip_objects(pjsip)
                wanted = {'auth': 'auth', 'outbound_auth': 'auth', 'aors': 'aor', 'endpoint': 'endpoint'}
                unresolved = []
                for sections in objects.values():
                    for section in sections:
                        for option, kind in wanted.items():
                            for name in re.split(r'[,\s]+', section.get(option, '')):
                                if name and kind not in types_of(objects, name):
                                    unresolved.append(f'{option}={name} is not a {kind}')
                self.assertEqual([], sorted(set(unresolved)))

    def test_every_extension_endpoint_registers_to_its_own_number(self):
        """The registrar matches the To user of a REGISTER against the endpoint's aors list, so static extension 103
        must list its own AOR in pjsip.conf while browser extensions 101 and 102 live in postgres/02-seed.sql."""
        for auth in ('credentials', 'ip'):
            with self.subTest(auth=auth), tempfile.TemporaryDirectory() as directory:
                out = self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH=auth)
                pjsip = (out / 'asterisk/pjsip.conf').read_text()
                objects = pjsip_objects(pjsip)
                self.assertNotIn('101', objects)
                self.assertNotIn('102', objects)
                endpoints = [section for section in objects.get('103', []) if section.get('type') == 'endpoint']
                self.assertEqual(1, len(endpoints))
                self.assertIn('103', re.split(r'[,\s]+', endpoints[0]['aors']))
                self.assertEqual('yes', endpoints[0].get('allow_transfer'))

    def test_every_browser_endpoint_sends_a_from_domain_the_browser_can_parse(self):
        """Without `from_domain` Asterisk fills the From URI host with the container host name. Docker names are hex,
        so most start with a digit, and JsSIP's grammar rejects such a host: the INVITE is dropped and the callee never
        rings. The From domain must be the company host name, which the browser already trusts."""
        with tempfile.TemporaryDirectory() as directory:
            out = self.rendered(directory)
            pjsip = (out / 'asterisk/pjsip.conf').read_text()
            seed = (out / 'postgres/02-seed.sql').read_text()
        block = pjsip.split('[endpoint-plain](!)', 1)[1].split('\n[', 1)[0]
        self.assertIn('from_domain=acme.liwan.example', block)
        self.assertIn('allow_transfer=yes', block)
        self.assertEqual(2, seed.count("'acme.liwan.example'"))

    def test_the_browser_endpoints_allow_g711_only(self):
        """The pinned Asterisk image has no opus translator and picks the codec by the order of ``allow``: an opus
        browser leg records an empty WAV and bridges to the ulaw trunk without audio, so the browser endpoints offer
        G.711 alone and a peer that offers none is refused. The seed rows keep the codecs of extension 103."""
        with tempfile.TemporaryDirectory() as directory:
            out = self.rendered(directory)
            seed = (out / 'postgres/02-seed.sql').read_text()
            pjsip = (out / 'asterisk/pjsip.conf').read_text()
        self.assertEqual(['ulaw,alaw', 'ulaw,alaw'], re.findall(r"'all',\s+'([^']+)'", seed))
        plain = pjsip.split('[endpoint-plain](!)', 1)[1].split('\n[', 1)[0]
        # A whole line, not a substring: a longer codec list that merely starts with G.711 must fail too.
        self.assertIn('allow=ulaw,alaw', plain.splitlines())

    def test_the_plain_sip_extension_exists_for_a_softphone(self):
        with tempfile.TemporaryDirectory() as directory:
            pjsip = (self.rendered(directory) / 'asterisk/pjsip.conf').read_text()
        self.assertIn('[103](endpoint-plain)', pjsip)
        self.assertIn('password=secret-103-value', pjsip)
        self.assertIn('[auth103]', pjsip)
        self.assertEqual({'endpoint', 'aor'}, types_of(pjsip_objects(pjsip), '103'))
        # 103 must not inherit the WebRTC transport requirements a default Linphone cannot offer.
        plain = pjsip.split('[endpoint-plain](!)', 1)[1].split('[103](endpoint-plain)', 1)[0]
        self.assertNotIn('webrtc=yes', plain)

    def test_the_trunk_keeps_the_inbound_caller_id_and_registers_a_contact_user(self):
        with tempfile.TemporaryDirectory() as directory:
            pjsip = (self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH='credentials') / 'asterisk/pjsip.conf').read_text()
        trunk = pjsip.split('[trunk]', 1)[1].split('[trunk-aor]', 1)[0]
        self.assertNotIn('callerid=', trunk)
        registration = pjsip.split('[trunk-registration]', 1)[1].split('; @endif', 1)[0]
        # The Contact user is a digit string the inbound context matches, not the PJSIP default.
        self.assertIn('contact_user=966500000000', registration)

    def test_the_trunk_context_handles_the_hangup_extension_exactly(self):
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        block = extensions.split('[from-trunk]', 1)[1].split('[inbound-call]', 1)[0]
        self.assertIn('exten => h,1,NoOp()', block)
        patterns = [line.split('=>', 1)[1].split(',', 1)[0].strip()
                    for line in block.splitlines() if line.startswith('exten => _')]
        self.assertTrue(patterns)
        # A pattern that matched the one-character `h` would ring 101 again on every hangup.
        self.assertEqual([], [pattern for pattern in patterns if asterisk_matches(pattern, 'h')], patterns)

    def test_the_inbound_context_accepts_the_contact_user_a_did_and_an_e164_number(self):
        with tempfile.TemporaryDirectory() as directory:
            extensions = (self.rendered(directory) / 'asterisk/extensions.conf').read_text()
        self.assertIn('exten => s,1,Gosub(inbound-call,s,1(${EXTEN}))', extensions)
        self.assertIn('exten => _X.,1,Gosub(inbound-call,s,1(${EXTEN}))', extensions)
        self.assertIn('exten => _+X.,1,Gosub(inbound-call,s,1(${EXTEN}))', extensions)
        self.assertIn('exten => _[a-zA-Z].,1,Gosub(inbound-call,s,1(${EXTEN}))', extensions)

    def test_the_transport_advertises_the_operator_address_in_every_mode(self):
        for auth in ('credentials', 'ip'):
            with self.subTest(auth=auth), tempfile.TemporaryDirectory() as directory:
                pjsip = (self.rendered(directory, LIWAN_TELEPHONY_TRUNK_AUTH=auth) / 'asterisk/pjsip.conf').read_text()
                self.assertEqual(2, pjsip.count('external_media_address=192.0.2.10'))
                self.assertEqual(2, pjsip.count('external_signaling_address=192.0.2.10'))

    def test_the_browser_leg_has_no_tls_and_the_http_server_is_not_published(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.rendered(directory)
            http = (out / 'asterisk/http.conf').read_text()
            compose = yaml.safe_load((out / 'compose.yml').read_text())
        self.assertIn('tlsenable=no', http)
        self.assertIn('bindport=8088', http)
        self.assertEqual(['5060', '8088'], compose['services']['asterisk']['expose'])

    def test_the_rendered_module_loader_autoloads_and_unloads_the_modules_the_package_does_not_use(self):
        """The rendered file replaces the one the image ships, so `autoload=yes` has to stay here or no module loads.
        It also carries back the image's own exclusions and the modules that autoload into this package's way: the CSV
        CDR backend (CEL and the agent's queue are the call-record source), the HEP loggers, and the console and
        UNISTIM channel drivers of hardware no deployment has."""
        self.assertIn(('asterisk/modules.conf', 'asterisk/modules.conf.template'), render.TEMPLATES)
        with tempfile.TemporaryDirectory() as directory:
            out = self.rendered(directory)
            modules = (out / 'asterisk/modules.conf').read_text()
            asterisk = yaml.safe_load((out / 'compose.yml').read_text())['services']['asterisk']
        self.assertIn('[modules]', modules)
        self.assertIn('autoload=yes', modules)
        for name in ('cdr_csv', 'res_hep', 'res_hep_pjsip', 'res_hep_rtcp', 'chan_console', 'chan_unistim'):
            with self.subTest(module=name):
                self.assertIn(f'noload={name}.so', modules)
        # CEL is the call-record source this package reads: it must autoload.
        self.assertNotIn('noload=cel_custom.so', modules)
        self.assertIn('./asterisk/modules.conf:/etc/asterisk/modules.conf:ro', asterisk['volumes'])


class PjsipRealtime(unittest.TestCase):
    """PJSIP realtime configs (sorcery, extconfig, res_pgsql) and Postgres schema/seed files."""

    def rendered(self, directory, **overrides):
        out = Path(directory) / 'package'
        self.assertEqual(0, run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)[0])
        return out

    def test_sorcery_orders_realtime_before_static_pjsip_conf(self):
        with tempfile.TemporaryDirectory() as directory:
            sorcery = (self.rendered(directory) / 'asterisk/sorcery.conf').read_text()
        self.assertIn('[res_pjsip]', sorcery)
        self.assertIn('[res_pjsip_endpoint_identifier_ip]', sorcery)
        self.assertIn('[res_pjsip_outbound_registration]', sorcery)
        lines = [line.strip() for line in sorcery.splitlines() if line.strip() and not line.strip().startswith(';')]
        for kind, table in (
            ('endpoint', 'ps_endpoints'),
            ('auth', 'ps_auths'),
            ('aor', 'ps_aors'),
            ('identify', 'ps_endpoint_id_ips'),
            ('registration', 'ps_registrations'),
        ):
            with self.subTest(kind=kind):
                rt = lines.index(f'{kind}=realtime,{table}')
                static = lines.index(f'{kind}=config,pjsip.conf,criteria=type={kind}')
                self.assertLess(rt, static)

    def test_extconfig_and_res_pgsql_wire_telephony_pbx_to_pbx_db(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.rendered(directory)
            extconfig = (out / 'asterisk/extconfig.conf').read_text()
            res_pgsql = (out / 'asterisk/res_pgsql.conf').read_text()
        self.assertIn('[settings]', extconfig)
        for table in (
            'ps_endpoints',
            'ps_auths',
            'ps_aors',
            'ps_endpoint_id_ips',
            'ps_registrations',
            'liwan_recording_config',
            'liwan_inbound_routes',
            'liwan_outbound_config',
        ):
            self.assertIn(f'{table} => pgsql,telephony_pbx,{table}', extconfig)
        self.assertIn('[general]', res_pgsql)
        self.assertNotIn('[telephony_pbx]', res_pgsql)
        for expected in (
            'hostname=pbx-db',
            'port=5432',
            'dbname=telephony_pbx',
            'user=telephony_pbx',
            'password=pbx-db-secret-value',
            'appname=asterisk',
            'requirements=warn',
        ):
            self.assertIn(expected, res_pgsql)
        for obsolete in ('dbhost=', 'dbport=', 'dbuser=', 'dbpass=', 'dbappname='):
            self.assertNotIn(obsolete, res_pgsql)

    def test_postgres_schema_declares_realtime_tables_and_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            schema = (self.rendered(directory) / 'postgres/01-schema.sql').read_text()
        for table in (
            'CREATE TABLE IF NOT EXISTS ps_aors',
            'CREATE TABLE IF NOT EXISTS ps_auths',
            'CREATE TABLE IF NOT EXISTS ps_endpoints',
            'CREATE TABLE IF NOT EXISTS ps_endpoint_id_ips',
            'CREATE TABLE IF NOT EXISTS ps_registrations',
            'CREATE TABLE IF NOT EXISTS liwan_inbound_routes',
            'CREATE TABLE IF NOT EXISTS liwan_outbound_config',
        ):
            self.assertIn(table, schema)
        for column in (
            'auth VARCHAR(200)',
            'outbound_auth VARCHAR(200)',
            'contact_user VARCHAR(80)',
            'from_domain VARCHAR(255)',
            'dtmf_mode VARCHAR(40)',
            'device_state_busy_at INTEGER',
            'allow_transfer VARCHAR(8)',
            'callerid VARCHAR(128)',
            'webrtc VARCHAR(8)',
            'direct_media VARCHAR(8)',
            'rtp_symmetric VARCHAR(8)',
            'force_rport VARCHAR(8)',
            'rewrite_contact VARCHAR(8)',
            'disallow VARCHAR(200)',
            'allow VARCHAR(200)',
            'transport VARCHAR(64)',
            'aors VARCHAR(200)',
            'context VARCHAR(64)',
            'dtls_auto_generate_cert VARCHAR(8)',
            'ice_support VARCHAR(8)',
            'media_encryption VARCHAR(40)',
            'use_avpf VARCHAR(8)',
            'media_use_received_transport VARCHAR(8)',
            'rtcp_mux VARCHAR(8)',
            'from_user VARCHAR(80)',
            'identify_by VARCHAR(80)',
            'mailboxes TEXT',
            'max_contacts INTEGER',
            'remove_existing VARCHAR(8)',
            'default_expiration INTEGER',
            'maximum_expiration INTEGER',
            'minimum_expiration INTEGER',
            'contact VARCHAR(512)',
            'server_uri VARCHAR(512)',
            'client_uri VARCHAR(512)',
            'qualify_frequency INTEGER',
            'auth_type VARCHAR(40)',
            'username VARCHAR(80)',
            'password VARCHAR(128)',
            'realm VARCHAR(80)',
            'nonce_lifetime INTEGER',
        ):
            with self.subTest(column=column):
                self.assertIn(column, schema)

    def test_postgres_schema_declares_the_single_recording_config_row_seeded_off(self):
        """One row, keyed by a fixed id, seeded `off`: the dialplan reads it through realtime and must never record a
        call whose policy was never configured."""
        with tempfile.TemporaryDirectory() as directory:
            schema = (self.rendered(directory) / 'postgres/01-schema.sql').read_text()
        self.assertIn('CREATE TABLE IF NOT EXISTS liwan_recording_config', schema)
        self.assertIn('id INTEGER PRIMARY KEY CHECK (id = 1)', schema)
        self.assertIn("policy TEXT NOT NULL CHECK (policy IN ('always', 'off'))", schema)
        self.assertIn('announce BOOLEAN NOT NULL', schema)
        self.assertIn("INSERT INTO liwan_recording_config (id, policy, announce) VALUES (1, 'off', TRUE)", schema)
        self.assertIn('ON CONFLICT (id) DO NOTHING;', schema)

    def test_postgres_seed_is_idempotent_and_sql_escapes_passwords(self):
        tricky = "p'ass-101-o'clock"
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            code, stdout, stderr = run(
                '--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_EXTENSION_101_PASSWORD': tricky}),
                '--out', out,
            )
            self.assertEqual((0, ''), (code, stderr))
            self.assertNotIn(tricky, stdout)
            seed = (out / 'postgres/02-seed.sql').read_text()
        self.assertEqual(3, seed.count('ON CONFLICT (id) DO NOTHING;'))
        self.assertIn("'p''ass-101-o''clock'", seed)
        self.assertNotIn(f"'{tricky}'", seed)
        for token in (
            "('101', 1, 'yes', 120, 120)",
            "('102', 1, 'yes', 120, 120)",
            "'auth101'",
            "'auth102'",
            "'secret-102-value'",
            "'transport-ws'",
            "'from-extension'",
            "'acme.liwan.example'",
            "'rfc4733'",
            "'Extension 101 <101>'",
            "'Extension 102 <102>'",
        ):
            self.assertIn(token, seed)


class CoturnShape(unittest.TestCase):
    """coturn's rendered turnserver.conf: one fixed listener inside the container, and a relay that cannot reach the
    company's private network."""

    def rendered(self, directory, **overrides):
        out = Path(directory) / 'package'
        self.assertEqual(0, run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)[0])
        return (out / 'coturn/turnserver.conf').read_text()

    def test_the_listener_is_3478_inside_the_container_whatever_the_published_host_port(self):
        """compose.yml publishes LIWAN_TELEPHONY_TURN_PORT on container port 3478 and its healthcheck probes 3478, so a
        company that picks another host port must still find the listener on 3478; only the host side moves."""
        for turn_port in ('3478', '5349', '1043'):
            with self.subTest(turn_port=turn_port), tempfile.TemporaryDirectory() as directory:
                text = self.rendered(directory, LIWAN_TELEPHONY_TURN_PORT=turn_port)
                self.assertIn('listening-port=3478', text)
                # No other listening port is written, so the host mapping and the healthcheck cannot disagree with it.
                self.assertEqual(['listening-port=3478'],
                                 [line for line in text.splitlines() if line.startswith('listening-port=')])
                if turn_port != '3478':
                    self.assertNotIn(f'listening-port={turn_port}', text)

    def test_the_relay_peer_is_the_pbx_address_alone_and_carries_only_udp_media(self):
        """The relay is for browser media only and its one peer is the company's Asterisk at the static address. A peer
        anywhere else (a private, CGNAT, benchmarking or reserved IPv4 range, any IPv6 address, the metadata address)
        would be a path from the browser leg onto the company's network, so everything is denied and only that address
        is allowed; no TCP relay is allowed."""
        with tempfile.TemporaryDirectory() as directory:
            text = self.rendered(directory)
        lines = text.splitlines()
        self.assertEqual(['denied-peer-ip=0.0.0.0-255.255.255.255',
                          'denied-peer-ip=::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff'],
                         [line for line in lines if line.startswith('denied-peer-ip=')])
        self.assertEqual(['allowed-peer-ip=192.0.2.10'], [line for line in lines if line.startswith('allowed-peer-ip=')])
        self.assertIn('no-tcp-relay', lines)
        # The restrictions sit with the other peer limits, all after the credentials and the relay range.
        self.assertLess(text.index('static-auth-secret='), text.index('denied-peer-ip='))
        self.assertIn('no-multicast-peers', lines)
        # coturn 4.19.2 rejects `no-loopback-peers`, `no-dtls` and `no-cli`; each is off by default, so none is written
        # and none of the opt-ins that would turn it on is either.
        for directive in ('no-loopback-peers', 'no-dtls', 'no-cli', 'allow-loopback-peers', 'dtls', 'cli'):
            self.assertNotIn(directive, lines)

    def test_publishing_turn_needs_an_address_that_belongs_to_the_company_alone(self):
        """`allowed-peer-ip` admits every port of the address, and the address is shared with other companies' SIP and RTP
        ports and with coturn itself unless it is dedicated (12.3), so a relay on a shared address is refused by name."""
        for overrides in ({'LIWAN_TELEPHONY_ADDRESS_DEDICATED': 'false'}, {'LIWAN_TELEPHONY_ADDRESS_DEDICATED': ''},
                          {'LIWAN_TELEPHONY_ADDRESS_DEDICATED': 'yes'}):
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / 'package'
                code, _, error = run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)
                self.assertEqual(1, code)
                self.assertIn('LIWAN_TELEPHONY_ADDRESS_DEDICATED', error)
                self.assertFalse(out.exists())
        lacking = {name: value for name, value in FIXED.items() if name != 'LIWAN_TELEPHONY_ADDRESS_DEDICATED'}
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(1, run('--env', write_env(directory, lacking), '--out', Path(directory) / 'package')[0])

    def test_a_package_that_publishes_no_turn_needs_no_dedicated_address(self):
        lacking = {name: value for name, value in FIXED.items() if name != 'LIWAN_TELEPHONY_ADDRESS_DEDICATED'}
        with tempfile.TemporaryDirectory() as directory:
            code, _, error = run('--env', write_env(directory, {**lacking, 'LIWAN_TELEPHONY_TURN_PUBLISHED': 'false'}),
                                 '--out', Path(directory) / 'package')
            self.assertEqual((0, ''), (code, error))

    def test_the_allowed_peer_follows_the_static_address(self):
        with tempfile.TemporaryDirectory() as directory:
            text = self.rendered(directory, LIWAN_TELEPHONY_STATIC_ADDRESS='198.51.100.7')
        self.assertIn('allowed-peer-ip=198.51.100.7', text.splitlines())
        self.assertNotIn('192.0.2.10', text)

    def test_turn_over_tls_stays_off_while_no_certificate_reaches_coturn(self):
        """compose.yml mounts no certificate into coturn, so `turns:` cannot be served; TLS stays explicitly off until a
        TURN host certificate is wired, rather than leaving a listener that starts without one."""
        with tempfile.TemporaryDirectory() as directory:
            lines = self.rendered(directory).splitlines()
        self.assertIn('no-tls', lines)
        self.assertEqual([], [line for line in lines if line.startswith(('cert=', 'pkey=', 'tls-listening-port='))])


class LocalOverride(unittest.TestCase):
    """compose.local.yml: loopback only, no coturn, and the same WebSocket port as the template."""

    def local(self):
        return yaml.load((PACKAGE / 'compose.local.yml').read_text(), Loader=ComposeLoader)

    def test_every_listener_is_loopback_and_the_ws_port_matches_the_template(self):
        overlay = self.local()
        ports = overlay['services']['asterisk']['ports']
        self.assertTrue(ports)
        # Chrome on macOS reaches `localhost` over ::1, so each listener is bound on both loopbacks. A wildcard
        # (`0.0.0.0`, `::`) or a bare port is still refused: only these two hosts are loopback.
        loopback = ('127.0.0.1:', '[::1]:')
        self.assertTrue(all(port.startswith(loopback) for port in ports), ports)
        self.assertIn('127.0.0.1:8088:8088/tcp', ports)
        self.assertNotIn('8089', (PACKAGE / 'compose.local.yml').read_text())
        self.assertIn('bindport=8088', (PACKAGE / 'asterisk/http.conf.template').read_text())
        # The base healthcheck is the one that runs; the overlay must not shadow it again.
        self.assertNotIn('healthcheck', overlay['services']['asterisk'])

    def test_coturn_is_dropped_and_the_agent_health_stays_on_loopback(self):
        overlay = self.local()
        self.assertEqual(0, overlay['services']['coturn']['deploy']['replicas'])
        self.assertEqual(['127.0.0.1:8601:8601/tcp'], overlay['services']['pbx-agent']['ports'])


class Templates(unittest.TestCase):
    def test_a_true_block_stays_and_a_false_block_goes_with_its_markers(self):
        toggles = {name: True for name in render.TOGGLES}
        text = 'a\n# @if LIWAN_TELEPHONY_PUBLIC_SIP\nb\n# @endif\nc\n'
        self.assertEqual('a\nb\nc\n', render.render_template(text, toggles))
        toggles['LIWAN_TELEPHONY_PUBLIC_SIP'] = False
        self.assertEqual('a\nc\n', render.render_template(text, toggles))

    def test_a_nested_an_unclosed_or_an_unknown_block_is_refused(self):
        toggles = {name: True for name in render.TOGGLES}
        for text, message in (
                ('# @if LIWAN_TELEPHONY_PUBLIC_SIP\n# @if LIWAN_TELEPHONY_TURN_PUBLISHED\n# @endif\n# @endif\n', 'nest'),
                ('# @if LIWAN_TELEPHONY_PUBLIC_SIP\nx\n', 'never closed'),
                ('x\n# @endif\n', 'without a block'),
                ('# @if LIWAN_TELEPHONY_NOPE\nx\n# @endif\n', 'unknown toggle')):
            with self.subTest(message=message), self.assertRaisesRegex(render.RenderError, message):
                render.render_template(text, toggles)

    def test_the_toggles_are_derived_from_the_line_and_the_devices(self):
        self.assertEqual(
            {'LIWAN_TELEPHONY_PUBLIC_SIP': False, 'LIWAN_TELEPHONY_TRUNK_CREDENTIALS': True,
             'LIWAN_TELEPHONY_TURN_PUBLISHED': True, 'LIWAN_TELEPHONY_INTERNATIONAL_CALLS': False},
            render.toggles_of(FIXED))
        self.assertEqual(True, render.toggles_of({**FIXED, 'LIWAN_TELEPHONY_INTERNATIONAL_CALLS': 'true'})[
            'LIWAN_TELEPHONY_INTERNATIONAL_CALLS'])
        self.assertEqual(True, render.toggles_of({**FIXED, 'LIWAN_TELEPHONY_MODE_B_DEVICES': 'true'})['LIWAN_TELEPHONY_PUBLIC_SIP'])
        self.assertEqual(True, render.toggles_of({**FIXED, 'LIWAN_TELEPHONY_TRUNK_AUTH': 'ip'})['LIWAN_TELEPHONY_PUBLIC_SIP'])

    def test_the_env_reader_matches_the_release_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'x.env'
            path.write_text('# note\nA="one#two"\nB=\'three\'\n\nC=plain\n', encoding='utf-8')
            self.assertEqual(parse_env_text(path.read_text()), render.read_env(path))
            self.assertEqual({'A': 'one#two', 'B': 'three', 'C': 'plain'}, render.read_env(path))

    def test_the_test_page_is_marked_and_pins_jssip_with_integrity(self):
        page = (PACKAGE / 'test-page/index.html').read_text()
        self.assertIn('TEST TOOL, not product UI', page)
        self.assertIn('https://cdnjs.cloudflare.com/ajax/libs/jssip/3.12.0/jssip.min.js', page)
        self.assertIn('integrity="sha512-', page)
        for field in ('ws-url', 'extension', 'password', 'number', 'register', 'call', 'hangup', 'state'):
            self.assertIn(f'id="{field}"', page)


class OutboundPolicy(unittest.TestCase):
    """Design 11.3: the outbound allowlist, the premium blocks, the international switch and the toll-fraud ceilings.
    The routing below was also checked by `dialplan show` and Local-channel calls on the pinned Asterisk 22 image."""

    SAUDI = ('0501234567', '0112345678', '0172345678', '8001234567', '920012345', '966501234567', '966112345678',
             '00966501234567', '00966112345678', '+966501234567', '+966112345678')
    EMERGENCY = ('911', '112', '997', '998', '999')
    PREMIUM = ('7001234', '925012345', '00881234567', '+8821234567', '+979123456', '+870123456789', '+878123456',
               '00883123456', '+888123456', '+991123456')
    UNKNOWN = ('102', '4123456', '1234567', '0152345678', '9665012', '+9661234', '0096612', '940')
    INTERNATIONAL = ('0012025551234', '+12025551234', '+447911123456', '0097150123456')

    def extensions(self, **overrides):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'package'
            code, _stdout, stderr = run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)
            self.assertEqual(0, code, stderr)
            return (out / 'asterisk/extensions.conf').read_text()

    def assert_routes(self, extensions, numbers, action):
        for number in numbers:
            with self.subTest(number=number):
                self.assertEqual(action, outbound_route(extensions, number))

    def test_saudi_and_emergency_numbers_go_out_and_everything_else_is_refused_by_default(self):
        extensions = self.extensions()
        self.assert_routes(extensions, self.SAUDI, 'Gosub(dial-outbound,${EXTEN},1(limited))')
        self.assert_routes(extensions, self.EMERGENCY, 'Gosub(dial-outbound,${EXTEN},1(emergency))')
        self.assert_routes(extensions, self.PREMIUM, 'Gosub(outbound-refused,${EXTEN},1(premium))')
        self.assert_routes(extensions, self.UNKNOWN + self.INTERNATIONAL,
                           'Gosub(outbound-refused,${EXTEN},1(destination))')

    def test_international_numbers_open_only_on_an_exact_true_and_premium_stays_refused(self):
        for value in ('false', ''):
            with self.subTest(value=value):
                extensions = self.extensions(LIWAN_TELEPHONY_INTERNATIONAL_CALLS=value)
                self.assertNotIn('_00ZXXXXXX.', extensions)
                self.assertNotIn('_+ZXXXXXX.', extensions)
        extensions = self.extensions(LIWAN_TELEPHONY_INTERNATIONAL_CALLS='true')
        self.assert_routes(extensions, self.INTERNATIONAL, 'Gosub(dial-outbound,${EXTEN},1(limited))')
        self.assert_routes(extensions, self.SAUDI, 'Gosub(dial-outbound,${EXTEN},1(limited))')
        self.assert_routes(extensions, self.PREMIUM, 'Gosub(outbound-refused,${EXTEN},1(premium))')
        # A 966 number of the wrong shape is not a foreign number: it stays refused with international on.
        self.assert_routes(extensions, ('9665012', '+9661234', '0096612'),
                           'Gosub(outbound-refused,${EXTEN},1(destination))')

    def test_an_international_value_other_than_true_or_false_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            env = write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_INTERNATIONAL_CALLS': 'yes'})
            code, _stdout, stderr = run('--env', env, '--out', Path(directory) / 'package')
        self.assertEqual(1, code)
        self.assertIn('LIWAN_TELEPHONY_INTERNATIONAL_CALLS must be exactly true or false', stderr)

    def test_every_outbound_pattern_is_exact_digits_or_ends_in_a_refusal_or_a_rechecked_dial(self):
        """A pattern ending in `.` matches any character, so it may only refuse, or reach [dial-outbound], which checks
        the digits again before `Dial`."""
        extensions = self.extensions(LIWAN_TELEPHONY_INTERNATIONAL_CALLS='true')
        block = extensions.split('\n[outbound]\n', 1)[1].split('\n[dial-outbound]\n', 1)[0]
        for pattern, action in re.findall(r'^exten => ([^,]+),1,(.*)$', block, re.MULTILINE):
            with self.subTest(pattern=pattern):
                self.assertRegex(action, r'^Gosub\((dial-outbound|outbound-refused),\$\{EXTEN\},1\((limited|emergency|'
                                         r'premium|destination)\)\)$')
                if not pattern.endswith('.'):
                    self.assertRegex(pattern, r'^_?\+?[0-9X\[\]]+$')
        self.assertNotIn('Dial(', block)

    def test_the_ceilings_default_when_left_out_and_reach_the_dialplan_globals(self):
        extensions = self.extensions()
        for line in ('OUTBOUND_MAX_CALLS=10', 'OUTBOUND_MAX_CALLS_PER_EXTENSION=2', 'OUTBOUND_MAX_CALLS_PER_MINUTE=5',
                     'OUTBOUND_MAX_SECONDS=3600'):
            self.assertIn(f'\n{line}\n', extensions)
        extensions = self.extensions(LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS='30',
                                     LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION='3',
                                     LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_MINUTE='',
                                     LIWAN_TELEPHONY_OUTBOUND_MAX_SECONDS='7200')
        for line in ('OUTBOUND_MAX_CALLS=30', 'OUTBOUND_MAX_CALLS_PER_EXTENSION=3', 'OUTBOUND_MAX_CALLS_PER_MINUTE=5',
                     'OUTBOUND_MAX_SECONDS=7200'):
            self.assertIn(f'\n{line}\n', extensions)

    def test_a_ceiling_out_of_range_or_above_the_line_is_refused_by_name(self):
        cases = (
            ({'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS': '0'}, 'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS must be'),
            ({'LIWAN_TELEPHONY_OUTBOUND_MAX_SECONDS': '10'}, 'LIWAN_TELEPHONY_OUTBOUND_MAX_SECONDS must be'),
            ({'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_MINUTE': 'many'},
             'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_MINUTE must be'),
            ({'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS': '2', 'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION': '3'},
             'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION must not exceed'),
        )
        for overrides, message in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / 'package'
                code, _stdout, stderr = run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)
                self.assertEqual(1, code)
                self.assertIn(message, stderr)
                self.assertFalse(out.exists())

    def test_limited_calls_pass_every_ceiling_before_the_line_and_emergency_calls_skip_them(self):
        extensions = self.extensions()
        dial = extensions.split('\n[dial-outbound]\n', 1)[1].split('\n[outbound-limits]\n', 1)[0]
        self.assertLess(dial.index('GotoIf($["${ARG1}"="emergency"]?dial)'), dial.index('Gosub(outbound-limits,s,1)'))
        self.assertLess(dial.index('Gosub(outbound-limits,s,1)'), dial.index('Dial(PJSIP/'))
        self.assertIn('GotoIf($["${GOSUB_RETVAL}"="ok"]?limited)', dial)
        self.assertIn('same => n(limited),Set(LOCAL(limit)=b(outbound-leg^s^1(${OUTBOUND_CALLER}^${line_cap})))', dial)
        limits = extensions.split('\n[outbound-limits]\n', 1)[1].split('\n\n', 1)[0]
        # The rate key is read and written under the lock; a lock that cannot be taken refuses the call.
        lock = limits.index('GotoIf($["${LOCK(liwan-outbound)}"="1"]?locked:fast)')
        self.assertLess(lock, limits.index('${DB(liwan-outbound-rate/${OUTBOUND_CALLER})}'))
        self.assertLess(limits.index('Set(DB(liwan-outbound-rate/'), limits.index('${UNLOCK(liwan-outbound)}'))
        self.assertIn('GotoIf($[${attempts}<=${OUTBOUND_MAX_CALLS_PER_MINUTE}]?ok:fast)', limits)
        self.assertEqual(1, limits.count('Return(ok)'))
        # The calling channel holds no place: a blind-transferred trunk leg dialling again keeps the one it has.
        self.assertNotIn('GROUP(', limits)
        self.assertNotRegex(limits, r'GotoIf\(\$\[[^\]]*>')

    def test_the_trunk_leg_takes_its_place_under_the_lock_and_holds_it_and_its_time_limit_through_any_transfer(self):
        """An attended transfer can bridge two trunk legs and drop the extension, so the places and the time limit sit
        on the leg Dial creates (its `b()` pre-dial handler). Joining and counting happen under one lock, so calls
        started together cannot all see the same free place; a leg over a ceiling hangs itself up before it is
        dialled."""
        extensions = self.extensions()
        leg = extensions.split('\n[outbound-leg]\n', 1)[1].split('\n\n', 1)[0]
        order = [leg.index(text) for text in (
            'exten => s,1,GotoIf($["${ARG2}"!="" & "${FILTER(0-9,${ARG2})}"="${ARG2}" & ${LEN(${ARG2})}<=9]?capok:refuse)',
            'same => n(capok),GotoIf($[${ARG2}>=1 & ${ARG2}<=${OUTBOUND_MAX_CALLS}]?lock:refuse)',
            'same => n(lock),GotoIf($["${LOCK(liwan-outbound)}"="1"]?locked:refuse)',
            'same => n(locked),Set(GROUP(liwan-outbound-line)=line)',
            'Set(GROUP(liwan-outbound-extension)=${ARG1})',
            'GotoIf($[${GROUP_COUNT(line@liwan-outbound-line)}<=${ARG2}]?extension:full)',
            'GotoIf($[${GROUP_COUNT(${ARG1}@liwan-outbound-extension)}<=${OUTBOUND_MAX_CALLS_PER_EXTENSION}]?admit:full)',
            'same => n(admit),Set(LOCAL(unlocked)=${UNLOCK(liwan-outbound)})',
            'Set(TIMEOUT(absolute)=${OUTBOUND_MAX_SECONDS})',
        )]
        self.assertEqual(sorted(order), order)
        full = leg[leg.index('same => n(full)'):]
        self.assertIn('Set(GROUP(liwan-outbound-line)=)', full)
        self.assertIn('Set(GROUP(liwan-outbound-extension)=)', full)
        self.assertIn('${UNLOCK(liwan-outbound)}', full)
        self.assertTrue(full.rstrip().endswith('same => n,Hangup()'))
        self.assertEqual(2, leg.count('${UNLOCK(liwan-outbound)}'))
        self.assertNotIn('S(${OUTBOUND_MAX_SECONDS})', extensions)
        self.assertNotIn('outbound-release', extensions)


if __name__ == '__main__':
    unittest.main()
