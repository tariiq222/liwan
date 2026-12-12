# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Tests for the FreeSWITCH multi-tenant telephony cell renderer, templates, schema and hardening."""
from __future__ import annotations

import io
import re
import stat
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import yaml

from deploy.telephony import render

PACKAGE = Path(__file__).resolve().parents[1]
ENV_EXAMPLE = PACKAGE / 'env.example'
LOCAL_ENV_EXAMPLE = PACKAGE / 'local' / 'env.example'

EXPECTED = [
    'compose.yml',
    'coturn/turnserver.conf',
    'freeswitch/autoload_configs/acl.conf.xml',
    'freeswitch/autoload_configs/event_socket.conf.xml',
    'freeswitch/autoload_configs/json_cdr.conf.xml',
    'freeswitch/autoload_configs/local_stream.conf.xml',
    'freeswitch/autoload_configs/modules.conf.xml',
    'freeswitch/autoload_configs/switch.conf.xml',
    'freeswitch/autoload_configs/xml_curl.conf.xml',
    'freeswitch/freeswitch.xml',
    'freeswitch/sip_profiles/external.xml',
    'freeswitch/sip_profiles/internal.xml',
    'freeswitch/vars.xml',
    'postgres/01-schema.sql',
    'sounds/README.md',
    'test-page/index.html',
]

EXPECTED_MODULES = [
    'mod_logfile',
    'mod_xml_curl',
    'mod_event_socket',
    'mod_json_cdr',
    'mod_commands',
    'mod_dptools',
    'mod_hash',
    'mod_spandsp',
    'mod_callcenter',
    'mod_loopback',
    'mod_dialplan_xml',
    'mod_sofia',
    'mod_opus',
    'mod_sndfile',
    'mod_tone_stream',
    'mod_local_stream',
]

REQUIRED_AGENT_ENVIRONMENT = (
    'PBX_CELL_ID',
    'PBX_ESL_HOST',
    'PBX_ESL_PORT',
    'PBX_ESL_PASSWORD',
    'PBX_XML_CURL_SECRET',
    'PBX_CELL_DB_URL',
    'PBX_TENANTS_FILE',
    'PBX_SIP_HOST',
    'PBX_SIP_PORT',
    'PBX_SIP_TLS',
    'PBX_SIP_TLS_CERT_DIR',
    'PBX_TLS_PORT',
    'PBX_WS_PORT',
    'PBX_STATIC_ADDRESS',
    'PBX_RECORDINGS_DIR',
    'PBX_RECORDINGS_MIN_FREE_BYTES',
    'PBX_RECORDING_S3_ENDPOINT',
    'PBX_RECORDING_S3_REGION',
    'PBX_RECORDING_S3_BUCKET',
    'PBX_RECORDING_S3_ACCESS_KEY',
    'PBX_RECORDING_S3_SECRET_KEY',
    'PBX_RECORDING_S3_PREFIX',
    'PBX_QUEUE_PATH',
    'PBX_CDR_DIR',
    'PBX_LISTEN_HOST',
    'PBX_LISTEN_PORT',
    'PBX_RECONCILE_SECONDS',
    'PBX_STUN_URL',
    'PBX_TURN_URL',
    'PBX_TURN_SECRET',
    'PBX_SESSION_SECONDS',
    'PBX_SESSION_OVERLAP_SECONDS',
    'PBX_INTERNATIONAL_CALLS',
    'PBX_OUTBOUND_MAX_CALLS',
    'PBX_OUTBOUND_MAX_CALLS_PER_EXTENSION',
    'PBX_OUTBOUND_MAX_CALLS_PER_MINUTE',
    'PBX_OUTBOUND_MAX_SECONDS',
    'PBX_RECORDING_ANNOUNCE_SOUND',
    'PBX_UNAVAILABLE_SOUND',
)

SECRETS = (
    'esl-secret-value',
    'xml-curl-secret-value',
    'cell-db-secret-value',
    'turn-secret-value-that-is-long-enough-32',
    'events-key-value',
    'reverse-key-value',
)

# Single-company cell fixture (non_saas / dedicated / local dev).
FIXED = {
    'LIWAN_TELEPHONY_CELL_ID': 'cell-1',
    'LIWAN_TELEPHONY_STATIC_ADDRESS': '192.0.2.10',
    'LIWAN_TELEPHONY_PUBLIC_SIP': 'true',
    'LIWAN_TELEPHONY_SIP_PORT': '5060',
    'LIWAN_TELEPHONY_TLS_PORT': '5061',
    'LIWAN_TELEPHONY_WS_PORT': '5066',
    'LIWAN_TELEPHONY_RTP_START': '40100',
    'LIWAN_TELEPHONY_RTP_END': '40200',
    'LIWAN_TELEPHONY_MAX_SESSIONS': '1000',
    'LIWAN_TELEPHONY_ESL_PASSWORD': 'esl-secret-value',
    'LIWAN_TELEPHONY_XML_CURL_SECRET': 'xml-curl-secret-value',
    'LIWAN_TELEPHONY_CELL_DB_PASSWORD': 'cell-db-secret-value',
    'LIWAN_TELEPHONY_TENANTS_FILE': '',
    'LIWAN_TELEPHONY_DATABASE': 'liwan_acme',
    'LIWAN_TELEPHONY_HOST_NAME': 'acme.liwan.example',
    'LIWAN_TELEPHONY_SIP_DNS_NAME': 'sip.acme.liwan.example',
    'LIWAN_TELEPHONY_EVENTS_URL': 'https://odoo.internal.example/api/v1/telephony/events',
    'LIWAN_TELEPHONY_EVENTS_KEY': 'events-key-value',
    'LIWAN_TELEPHONY_REVERSE_KEY': 'reverse-key-value',
    'LIWAN_TELEPHONY_INTERNATIONAL_CALLS': 'false',
    'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS': '10',
    'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION': '2',
    'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_MINUTE': '5',
    'LIWAN_TELEPHONY_OUTBOUND_MAX_SECONDS': '3600',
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
    'LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND': '/usr/share/freeswitch/sounds/liwan/call-recorded.wav',
    'LIWAN_TELEPHONY_UNAVAILABLE_SOUND': 'tone_stream://%(400,200,400,450);loops=3',
    'LIWAN_TELEPHONY_RECORDINGS_MIN_FREE_BYTES': '536870912',
    'LIWAN_TELEPHONY_RECONCILE_SECONDS': '300',
    'LIWAN_IMAGE_TAG': 'test-image-tag',
}

# Multi-tenant SaaS cell fixture (tenants loaded from LIWAN_TELEPHONY_TENANTS_FILE).
MULTI_TENANT = {
    key: value for key, value in FIXED.items()
    if key not in (
        'LIWAN_TELEPHONY_DATABASE',
        'LIWAN_TELEPHONY_HOST_NAME',
        'LIWAN_TELEPHONY_SIP_DNS_NAME',
        'LIWAN_TELEPHONY_EVENTS_URL',
        'LIWAN_TELEPHONY_EVENTS_KEY',
        'LIWAN_TELEPHONY_REVERSE_KEY',
    )
} | {
    'LIWAN_TELEPHONY_TENANTS_FILE': '/etc/liwan/telephony/tenants.json',
    'LIWAN_TELEPHONY_TURN_PUBLISHED': 'false',
    'LIWAN_TELEPHONY_ADDRESS_DEDICATED': 'false',
}

PINNED_IMAGE = re.compile(r'@sha256:[0-9a-f]{64}$')
LOCAL_IMAGE = re.compile(r'^liwan-[a-z-]+:')
LOGGING_ANCHOR = re.compile(
    r'^x-logging: &liwan-logging\n  driver: json-file\n  options: \{ max-size: "\d+[km]", max-file: "\d+" \}$',
    re.M,
)


class ComposeLoader(yaml.SafeLoader):
    """A safe loader that understands the Compose `!override` tag used by compose.local.yml."""


ComposeLoader.add_constructor('!override', lambda loader, node: loader.construct_sequence(node))


def write_env(directory: str | Path, values: dict[str, str] | None = None) -> Path:
    path = Path(directory) / 'telephony.env'
    data = FIXED if values is None else values
    path.write_text(''.join(f'{name}={value}\n' for name, value in data.items()), encoding='utf-8')
    return path


def run(*arguments: object) -> tuple[int, str, str]:
    with mock.patch('sys.stdout', new_callable=io.StringIO) as stdout, \
            mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
        code = render.main([str(argument) for argument in arguments])
    return code, stdout.getvalue(), stderr.getvalue()


class RenderedCell(unittest.TestCase):
    def test_files_modes_and_secrets_reach_only_their_intended_files(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            code, stdout, stderr = run('--env', write_env(directory), '--out', out)
            self.assertEqual((0, ''), (code, stderr))
            actual = sorted(path.relative_to(out).as_posix() for path in out.rglob('*') if path.is_file())
            self.assertEqual(EXPECTED, actual)
            for path in out.rglob('*'):
                if path.is_file():
                    self.assertEqual(0o644, stat.S_IMODE(path.stat().st_mode), path)
                elif path.is_dir():
                    self.assertEqual(0o755, stat.S_IMODE(path.stat().st_mode), path)
            self.assertEqual(0o700, stat.S_IMODE(out.stat().st_mode))
            rendered_dirs = sorted(path.relative_to(out).as_posix() for path in out.rglob('*') if path.is_dir())
            self.assertEqual(
                [
                    'coturn',
                    'freeswitch',
                    'freeswitch/autoload_configs',
                    'freeswitch/sip_profiles',
                    'postgres',
                    'sounds',
                    'sounds/music',
                    'test-page',
                ],
                rendered_dirs,
            )
            # mod_local_stream tries to play every file there, so the renderer puts none.
            self.assertEqual([], list((out / 'sounds/music').iterdir()))
            self.assertTrue(stdout.splitlines()[-1].startswith(f'render: {len(EXPECTED)} files written to '), stdout)
            self.assertIn('esl-secret-value', (out / 'freeswitch/autoload_configs/event_socket.conf.xml').read_text())
            self.assertIn('xml-curl-secret-value', (out / 'freeswitch/autoload_configs/xml_curl.conf.xml').read_text())
            self.assertIn('turn-secret-value', (out / 'coturn/turnserver.conf').read_text())
            # Zero superseded Asterisk files remain in the repository tree or rendered output.
            self.assertFalse((PACKAGE / 'asterisk').exists())
            self.assertFalse((PACKAGE / 'logrotate').exists())
            self.assertFalse((PACKAGE / 'postgres' / '02-seed.sql.template').exists())

    def test_an_existing_output_directory_is_tightened_to_private(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            out.mkdir()
            out.chmod(0o755)
            self.assertEqual(0, run('--env', write_env(directory), '--out', out)[0])
            self.assertEqual(0o700, stat.S_IMODE(out.stat().st_mode))

    def test_no_secret_ever_appears_on_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            code, stdout, _ = run('--env', write_env(directory), '--out', Path(directory) / 'cell')
            self.assertEqual(0, code)
            for secret in SECRETS:
                self.assertNotIn(secret, stdout)
            self.assertIn('render: wrote ', stdout)

    def test_every_toggle_combination_leaves_no_marker_or_unfilled_placeholder(self):
        combos = (
            {**FIXED, 'LIWAN_TELEPHONY_PUBLIC_SIP': 'true', 'LIWAN_TELEPHONY_TURN_PUBLISHED': 'true',
             'LIWAN_TELEPHONY_INTERNATIONAL_CALLS': 'true'},
            {**FIXED, 'LIWAN_TELEPHONY_PUBLIC_SIP': 'true', 'LIWAN_TELEPHONY_SIP_TLS': 'true',
             'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': '/etc/liwan/telephony/certs',
             'LIWAN_TELEPHONY_TURN_PUBLISHED': 'true'},
            {**FIXED, 'LIWAN_TELEPHONY_PUBLIC_SIP': 'false', 'LIWAN_TELEPHONY_TURN_PUBLISHED': 'false',
             'LIWAN_TELEPHONY_INTERNATIONAL_CALLS': 'false'},
            {**MULTI_TENANT, 'LIWAN_TELEPHONY_PUBLIC_SIP': 'true'},
            {**MULTI_TENANT, 'LIWAN_TELEPHONY_PUBLIC_SIP': 'true', 'LIWAN_TELEPHONY_SIP_TLS': 'true',
             'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': '/etc/liwan/telephony/certs'},
        )
        for env_values in combos:
            with self.subTest(cell_mode=bool(env_values.get('LIWAN_TELEPHONY_TENANTS_FILE'))), \
                    tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / 'cell'
                self.assertEqual(0, run('--env', write_env(directory, env_values), '--out', out)[0])
                for path in out.rglob('*'):
                    if path.is_file() and path.suffix != '.html':
                        text = path.read_text()
                        self.assertNotIn('@if', text, path)
                        self.assertNotIn('@endif', text, path)
                        self.assertNotIn('{{', text, path)

    def test_second_render_refused_without_force_and_rewrites_with_force(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            env = write_env(directory)
            self.assertEqual(0, run('--env', env, '--out', out)[0])
            esl_file = out / 'freeswitch/autoload_configs/event_socket.conf.xml'
            before = esl_file.read_text()
            code, _, error = run('--env', env, '--out', out)
            self.assertEqual(1, code)
            self.assertIn('not empty', error)
            self.assertEqual(before, esl_file.read_text())
            changed = write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_ESL_PASSWORD': 'rotated-esl-secret'})
            self.assertEqual(0, run('--env', changed, '--out', out, '--force')[0])
            after = esl_file.read_text()
            self.assertIn('rotated-esl-secret', after)
            self.assertNotIn('esl-secret-value', after)

    def test_tracked_env_examples_render_cleanly(self):
        for env_path in (ENV_EXAMPLE, LOCAL_ENV_EXAMPLE):
            with self.subTest(env=env_path.name), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / 'cell'
                code, stdout, error = run('--env', env_path, '--out', out)
                self.assertEqual((0, ''), (code, error))
                self.assertTrue(stdout.splitlines()[-1].startswith(f'render: {len(EXPECTED)} files written to '))

    def test_optional_ports_sessions_and_outbound_limits_use_safe_defaults(self):
        stripped = {
            name: value for name, value in FIXED.items()
            if name not in (
                'LIWAN_TELEPHONY_SIP_PORT',
                'LIWAN_TELEPHONY_TLS_PORT',
                'LIWAN_TELEPHONY_WS_PORT',
                'LIWAN_TELEPHONY_MAX_SESSIONS',
                'LIWAN_TELEPHONY_INTERNATIONAL_CALLS',
                *render.OUTBOUND_LIMITS,
            )
        }
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            code, _, error = run('--env', write_env(directory, stripped), '--out', out)
            self.assertEqual((0, ''), (code, error))
            vars_xml = (out / 'freeswitch/vars.xml').read_text()
            switch_xml = (out / 'freeswitch/autoload_configs/switch.conf.xml').read_text()
        self.assertIn('data="sip_port=5060"', vars_xml)
        self.assertIn('data="tls_port=5061"', vars_xml)
        self.assertIn('data="ws_port=5066"', vars_xml)
        self.assertIn('name="max-sessions" value="1000"', switch_xml)

    def test_xml_special_characters_in_secrets_are_escaped_into_valid_xml(self):
        tricky = 'secret&with<xml>"quotes"'
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            code, _, error = run(
                '--env',
                write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_ESL_PASSWORD': tricky}),
                '--out',
                out,
            )
            self.assertEqual((0, ''), (code, error))
            tree = ET.fromstring((out / 'freeswitch/autoload_configs/event_socket.conf.xml').read_text())
        password = next(
            param.attrib['value'] for param in tree.findall('.//param') if param.attrib.get('name') == 'password'
        )
        self.assertEqual(tricky, password)


class RefusalsAndValidation(unittest.TestCase):
    def test_root_telephony_key_is_refused_without_leaking_its_value(self):
        root_secret = '0123456789abcdef' * 4
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            code, _, error = run('--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_KEY': root_secret}),
                                 '--out', out)
            self.assertEqual(1, code)
            self.assertIn('LIWAN_TELEPHONY_KEY', error)
            self.assertNotIn(root_secret, error)
            self.assertFalse(out.exists())

    def test_missing_required_variable_is_refused_by_name_and_writes_nothing(self):
        for missing_name in ('LIWAN_TELEPHONY_ESL_PASSWORD', 'LIWAN_TELEPHONY_XML_CURL_SECRET',
                             'LIWAN_TELEPHONY_CELL_DB_PASSWORD', 'LIWAN_TELEPHONY_PUBLIC_SIP'):
            with self.subTest(missing=missing_name), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / 'cell'
                lacking = {name: value for name, value in FIXED.items() if name != missing_name}
                code, _, error = run('--env', write_env(directory, lacking), '--out', out)
                self.assertEqual(1, code)
                self.assertIn(missing_name, error)
                self.assertFalse(out.exists())

    def test_comment_characters_and_whitespace_in_secrets_refused_without_leaking(self):
        for name in ('LIWAN_TELEPHONY_ESL_PASSWORD', 'LIWAN_TELEPHONY_XML_CURL_SECRET', 'LIWAN_TELEPHONY_TURN_SECRET'):
            secret = 'super-secret;not-leaked-value-0123456789'
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, name: secret}), '--out',
                                     Path(directory) / 'cell')
                self.assertEqual(1, code)
                self.assertIn(name, error)
                self.assertNotIn('not-leaked-value', error)

    def test_cell_db_password_refuses_non_uri_safe_characters_without_leaking(self):
        for bad in ('secret with space', 'secret/slash', 'secret@at', 'secret%pct', 'secret?query', "secret'quote"):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_CELL_DB_PASSWORD': bad}),
                                     '--out', Path(directory) / 'cell')
                self.assertEqual(1, code)
                self.assertIn('LIWAN_TELEPHONY_CELL_DB_PASSWORD', error)
                self.assertNotIn(bad, error)

    def test_sound_validation_accepts_wav_and_tone_stream_and_refuses_unsafe_values(self):
        for good in (
            '/usr/share/freeswitch/sounds/liwan/call-recorded.wav',
            '/var/lib/sounds/prompt_01-ar.wav',
            'tone_stream://%(400,200,400,450);loops=3',
            'tone_stream://%(2000,4000,440,480);loops=-1',
        ):
            with self.subTest(good=good), tempfile.TemporaryDirectory() as directory:
                code, _, error = run(
                    '--env',
                    write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_UNAVAILABLE_SOUND': good}),
                    '--out',
                    Path(directory) / 'cell',
                )
                self.assertEqual((0, ''), (code, error))
        for bad in (
            'relative/prompt.wav',
            '/usr/share/freeswitch/sounds/../etc/passwd.wav',
            '/usr/share/freeswitch/sounds/prompt.mp3',
            '/usr/share/freeswitch/sounds/prompt with space.wav',
            '/usr/share/freeswitch/sounds/prompt.wav;rm',
            'liwan-unavailable',
            'tone_stream://%(400,200)<script>',
            'tone_stream://%(400,200)${var}',
            'tone_stream://%(400,200)"quoted"',
            'tone_stream://%(400,200)#comment',
        ):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as directory:
                code, _, error = run(
                    '--env',
                    write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_UNAVAILABLE_SOUND': bad}),
                    '--out',
                    Path(directory) / 'cell',
                )
                self.assertEqual(1, code)
                self.assertIn('LIWAN_TELEPHONY_UNAVAILABLE_SOUND', error)

    def test_cell_id_matches_lifecycle_regex_bounds(self):
        for valid in ('a', 'cell-1', 'a' + '0' * 31):
            with self.subTest(valid=valid), tempfile.TemporaryDirectory() as directory:
                self.assertEqual(
                    0,
                    run('--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_CELL_ID': valid}),
                        '--out', Path(directory) / 'cell')[0],
                )
        for invalid in ('Cell-1', '1cell', 'cell_1', 'a' + '0' * 32):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as directory:
                code, _, error = run(
                    '--env', write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_CELL_ID': invalid}),
                    '--out', Path(directory) / 'cell',
                )
                self.assertEqual(1, code)
                self.assertIn('LIWAN_TELEPHONY_CELL_ID', error)

    def test_port_range_and_collision_refusals(self):
        cases = (
            ({'LIWAN_TELEPHONY_TURN_MIN_PORT': '40150'}, 'LIWAN_TELEPHONY_TURN_MIN_PORT'),
            ({'LIWAN_TELEPHONY_TLS_PORT': '5060'}, 'LIWAN_TELEPHONY_TLS_PORT'),
            ({'LIWAN_TELEPHONY_TLS_PORT': '5066'}, 'LIWAN_TELEPHONY_TLS_PORT'),
            ({'LIWAN_TELEPHONY_TLS_PORT': '40150'}, 'LIWAN_TELEPHONY_TLS_PORT'),
            ({'LIWAN_TELEPHONY_TLS_PORT': '40210'}, 'LIWAN_TELEPHONY_TLS_PORT'),
            ({'LIWAN_TELEPHONY_TLS_PORT': '5080'}, 'LIWAN_TELEPHONY_TLS_PORT'),
            ({'LIWAN_TELEPHONY_TLS_PORT': '8021'}, 'LIWAN_TELEPHONY_TLS_PORT'),
            ({'LIWAN_TELEPHONY_TLS_PORT': '8601'}, 'LIWAN_TELEPHONY_TLS_PORT'),
            ({'LIWAN_TELEPHONY_SIP_PORT': '40150'}, 'LIWAN_TELEPHONY_SIP_PORT'),
            ({'LIWAN_TELEPHONY_SIP_PORT': '5080'}, 'LIWAN_TELEPHONY_SIP_PORT'),
            ({'LIWAN_TELEPHONY_WS_PORT': '8021'}, 'LIWAN_TELEPHONY_WS_PORT'),
            ({'LIWAN_TELEPHONY_WS_PORT': '5060'}, 'LIWAN_TELEPHONY_WS_PORT'),
            ({'LIWAN_TELEPHONY_RTP_START': '40300', 'LIWAN_TELEPHONY_RTP_END': '40200'}, 'LIWAN_TELEPHONY_RTP_START'),
        )
        for overrides, expected_name in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, **overrides}), '--out',
                                     Path(directory) / 'cell')
                self.assertEqual(1, code)
                self.assertIn(expected_name, error)

    def test_invalid_inputs_are_refused_by_name(self):
        cases = (
            ({'LIWAN_TELEPHONY_STATIC_ADDRESS': 'not-an-ip'}, 'LIWAN_TELEPHONY_STATIC_ADDRESS'),
            ({'LIWAN_TELEPHONY_TURN_PUBLISHED': 'true', 'LIWAN_TELEPHONY_ADDRESS_DEDICATED': 'false'},
             'LIWAN_TELEPHONY_ADDRESS_DEDICATED'),
            ({'LIWAN_TELEPHONY_TURN_SECRET': 'too-short'}, 'LIWAN_TELEPHONY_TURN_SECRET'),
            ({'LIWAN_TELEPHONY_INTERNATIONAL_CALLS': 'yes'}, 'LIWAN_TELEPHONY_INTERNATIONAL_CALLS'),
            ({'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS': '2', 'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION': '3'},
             'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION'),
            ({'LIWAN_TELEPHONY_SESSION_SECONDS': '30', 'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS': '30'},
             'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS'),
            ({'LIWAN_TELEPHONY_STUN_URL': 'http://bad.example:3478'}, 'LIWAN_TELEPHONY_STUN_URL'),
            ({'LIWAN_TELEPHONY_TURN_URL': 'stun:bad.example:3478'}, 'LIWAN_TELEPHONY_TURN_URL'),
            ({'LIWAN_TELEPHONY_RECONCILE_SECONDS': '10'}, 'LIWAN_TELEPHONY_RECONCILE_SECONDS'),
            ({'LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND': 'bad sound'}, 'LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND'),
            ({'LIWAN_TELEPHONY_SIP_TLS': 'yes'}, 'LIWAN_TELEPHONY_SIP_TLS'),
        )
        for overrides, expected_name in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**FIXED, **overrides}), '--out',
                                     Path(directory) / 'cell')
                self.assertEqual(1, code)
                self.assertIn(expected_name, error)

    def test_sip_tls_refusals(self):
        cases = (
            (
                {
                    'LIWAN_TELEPHONY_PUBLIC_SIP': 'false',
                    'LIWAN_TELEPHONY_SIP_TLS': 'true',
                    'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': '/etc/liwan/telephony/certs',
                },
                'LIWAN_TELEPHONY_PUBLIC_SIP',
            ),
            (
                {'LIWAN_TELEPHONY_SIP_TLS': 'true'},
                'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR',
            ),
            (
                {'LIWAN_TELEPHONY_SIP_TLS': 'true', 'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': ''},
                'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR',
            ),
            (
                {'LIWAN_TELEPHONY_SIP_TLS': 'true', 'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': 'relative/certs'},
                'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR',
            ),
            (
                {'LIWAN_TELEPHONY_SIP_TLS': 'true', 'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': '/etc/liwan/../certs'},
                'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR',
            ),
            (
                {'LIWAN_TELEPHONY_SIP_TLS': 'true', 'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': '/etc/liwan:ro'},
                'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR',
            ),
            (
                {'LIWAN_TELEPHONY_SIP_TLS': 'false', 'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': '/etc/liwan/certs'},
                'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR',
            ),
            (
                {'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR': '/etc/liwan/certs'},
                'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR',
            ),
        )
        for overrides, expected_name in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / 'cell'
                code, _, error = run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)
                self.assertEqual(1, code)
                self.assertIn(expected_name, error)
                self.assertFalse(out.exists())

    def test_recording_s3_validation_all_or_nothing_and_secret_safety(self):
        valid_s3 = {
            'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT': 'https://ns123.compat.objectstorage.me-riyadh-1.oraclecloud.com',
            'LIWAN_TELEPHONY_RECORDING_S3_REGION': 'me-riyadh-1',
            'LIWAN_TELEPHONY_RECORDING_S3_BUCKET': 'liwan-recordings-cell-1',
            'LIWAN_TELEPHONY_RECORDING_S3_ACCESS_KEY': 'oci-access-key-id',
            'LIWAN_TELEPHONY_RECORDING_S3_SECRET_KEY': 'oci-secret-key-not-leaked',
        }
        for prefix in ('', 'recordings/acme'):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / 'cell'
                env = {**FIXED, **valid_s3, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': prefix}
                code, stdout, error = run('--env', write_env(directory, env), '--out', out)
                self.assertEqual((0, ''), (code, error))
                self.assertNotIn('oci-secret-key-not-leaked', stdout)

        for omitted in render.RECORDING_S3_REQUIRED:
            with self.subTest(omitted=omitted), tempfile.TemporaryDirectory() as directory:
                partial = {k: v for k, v in valid_s3.items() if k != omitted}
                code, _, error = run('--env', write_env(directory, {**FIXED, **partial}), '--out',
                                     Path(directory) / 'cell')
                self.assertEqual(1, code)
                self.assertIn(omitted, error)
                self.assertNotIn('oci-secret-key-not-leaked', error)

        with tempfile.TemporaryDirectory() as directory:
            code, _, error = run(
                '--env',
                write_env(directory, {**FIXED, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': 'recordings/acme'}),
                '--out',
                Path(directory) / 'cell',
            )
            self.assertEqual(1, code)
            self.assertIn('LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT', error)

        bad_cases = (
            ({'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT': 'ftp://bad.example'}, 'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT'),
            (
                {'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT': 'https://user:pass@ns123.example'},
                'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT',
            ),
            (
                {'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT': 'https://user@ns123.example'},
                'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT',
            ),
            (
                {'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT': 'https://ns123.example?foo=bar'},
                'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT',
            ),
            (
                {'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT': 'https://ns123.example#frag'},
                'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT',
            ),
            (
                {'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT': 'https://ns123.example:badport'},
                'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT',
            ),
            ({'LIWAN_TELEPHONY_RECORDING_S3_REGION': 'ME_RIYADH_1'}, 'LIWAN_TELEPHONY_RECORDING_S3_REGION'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_REGION': 'a' * 65}, 'LIWAN_TELEPHONY_RECORDING_S3_REGION'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_BUCKET': 'Bad_Bucket'}, 'LIWAN_TELEPHONY_RECORDING_S3_BUCKET'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_BUCKET': 'ab'}, 'LIWAN_TELEPHONY_RECORDING_S3_BUCKET'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_BUCKET': 'liwan..recordings'}, 'LIWAN_TELEPHONY_RECORDING_S3_BUCKET'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_ACCESS_KEY': 'bad key'}, 'LIWAN_TELEPHONY_RECORDING_S3_ACCESS_KEY'),
            (
                {'LIWAN_TELEPHONY_RECORDING_S3_SECRET_KEY': 'secret with space not-leaked'},
                'LIWAN_TELEPHONY_RECORDING_S3_SECRET_KEY',
            ),
            (
                {'LIWAN_TELEPHONY_RECORDING_S3_SECRET_KEY': 'secret\x07bell-not-leaked'},
                'LIWAN_TELEPHONY_RECORDING_S3_SECRET_KEY',
            ),
            ({'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': '/leading'}, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': 'trailing/'}, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': 'a//b'}, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': 'a/./b'}, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': 'a/../b'}, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': 'a/bad segment'}, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX'),
            ({'LIWAN_TELEPHONY_RECORDING_S3_PREFIX': 'a/bad@seg'}, 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX'),
        )
        for override, expected_name in bad_cases:
            with self.subTest(override=override), tempfile.TemporaryDirectory() as directory:
                code, _, error = run(
                    '--env',
                    write_env(directory, {**FIXED, **valid_s3, **override}),
                    '--out',
                    Path(directory) / 'cell',
                )
                self.assertEqual(1, code)
                self.assertIn(expected_name, error)
                self.assertNotIn('not-leaked', error)

        for key in render.RECORDING_S3_ALL:
            with self.subTest(multi_tenant_key=key), tempfile.TemporaryDirectory() as directory:
                value = valid_s3.get(key, 'recordings/acme')
                code, _, error = run(
                    '--env',
                    write_env(directory, {**MULTI_TENANT, key: value}),
                    '--out',
                    Path(directory) / 'cell',
                )
                self.assertEqual(1, code)
                self.assertIn('LIWAN_TELEPHONY_TENANTS_FILE', error)
                self.assertIn(key, error)
                self.assertNotIn('oci-secret-key-not-leaked', error)


class TenantModes(unittest.TestCase):
    def test_multi_tenant_cell_mounts_tenants_file_read_only_and_omits_keys_mount(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            code, _, error = run('--env', write_env(directory, MULTI_TENANT), '--out', out)
            self.assertEqual((0, ''), (code, error))
            compose = yaml.safe_load((out / 'compose.yml').read_text())
        agent = compose['services']['pbx-agent']
        self.assertEqual('${LIWAN_TELEPHONY_TENANTS_FILE:-}', agent['environment']['PBX_TENANTS_FILE'])
        self.assertIn('${LIWAN_TELEPHONY_TENANTS_FILE}:${LIWAN_TELEPHONY_TENANTS_FILE}:ro', agent['volumes'])
        self.assertNotIn('${LIWAN_TELEPHONY_KEYS_FILE}:${LIWAN_TELEPHONY_KEYS_FILE}:ro', agent['volumes'])
        self.assertNotIn('ports', compose['services']['coturn'])

    def test_single_company_cell_supports_keys_file_mount_and_omits_tenants_mount(self):
        keys_file_env = {
            k: v for k, v in FIXED.items() if k not in ('LIWAN_TELEPHONY_EVENTS_KEY', 'LIWAN_TELEPHONY_REVERSE_KEY')
        } | {'LIWAN_TELEPHONY_KEYS_FILE': '/etc/liwan/telephony/acme.keys'}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            code, _, error = run('--env', write_env(directory, keys_file_env), '--out', out)
            self.assertEqual((0, ''), (code, error))
            compose = yaml.safe_load((out / 'compose.yml').read_text())
        volumes = compose['services']['pbx-agent']['volumes']
        self.assertIn('${LIWAN_TELEPHONY_KEYS_FILE}:${LIWAN_TELEPHONY_KEYS_FILE}:ro', volumes)
        self.assertNotIn('${LIWAN_TELEPHONY_TENANTS_FILE}:${LIWAN_TELEPHONY_TENANTS_FILE}:ro', volumes)

    def test_single_company_cell_without_file_vars_has_neither_bind_mount(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cell'
            self.assertEqual(0, run('--env', write_env(directory, FIXED), '--out', out)[0])
            volumes = yaml.safe_load((out / 'compose.yml').read_text())['services']['pbx-agent']['volumes']
        self.assertNotIn('${LIWAN_TELEPHONY_TENANTS_FILE}:${LIWAN_TELEPHONY_TENANTS_FILE}:ro', volumes)
        self.assertNotIn('${LIWAN_TELEPHONY_KEYS_FILE}:${LIWAN_TELEPHONY_KEYS_FILE}:ro', volumes)

    def test_multi_tenant_and_keys_file_refuse_relative_paths_or_mixed_vars(self):
        for base, overrides, expected in (
            (MULTI_TENANT, {'LIWAN_TELEPHONY_TENANTS_FILE': 'relative/tenants.json'}, 'LIWAN_TELEPHONY_TENANTS_FILE'),
            (MULTI_TENANT, {'LIWAN_TELEPHONY_DATABASE': 'liwan_acme'}, 'LIWAN_TELEPHONY_TENANTS_FILE'),
            (MULTI_TENANT, {'LIWAN_TELEPHONY_EVENTS_KEY': 'events-key-value'}, 'LIWAN_TELEPHONY_TENANTS_FILE'),
            (MULTI_TENANT, {'LIWAN_TELEPHONY_REVERSE_KEY': 'reverse-key-value'}, 'LIWAN_TELEPHONY_TENANTS_FILE'),
            (MULTI_TENANT, {'LIWAN_TELEPHONY_KEYS_FILE': '/etc/liwan/k'}, 'LIWAN_TELEPHONY_TENANTS_FILE'),
            (FIXED, {'LIWAN_TELEPHONY_KEYS_FILE': '/etc/liwan/k'}, 'LIWAN_TELEPHONY_KEYS_FILE'),
            ({k: v for k, v in FIXED.items() if k not in ('LIWAN_TELEPHONY_EVENTS_KEY', 'LIWAN_TELEPHONY_REVERSE_KEY')},
             {'LIWAN_TELEPHONY_KEYS_FILE': 'relative/keys'}, 'LIWAN_TELEPHONY_KEYS_FILE'),
        ):
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                code, _, error = run('--env', write_env(directory, {**base, **overrides}), '--out',
                                     Path(directory) / 'cell')
                self.assertEqual(1, code)
                self.assertIn(expected, error)

    def test_single_company_cell_requires_single_tenant_variables(self):
        for missing in (*render.SINGLE_TENANT_REQUIRED, *render.SINGLE_TENANT_DIRECT_KEYS):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                lacking = {name: value for name, value in FIXED.items() if name != missing}
                code, _, error = run('--env', write_env(directory, lacking), '--out', Path(directory) / 'cell')
                self.assertEqual(1, code)
                self.assertIn(missing, error)


class FreeSwitchTemplates(unittest.TestCase):
    def render_cell(self, directory: str, **overrides: str) -> Path:
        out = Path(directory) / 'cell'
        code, _, error = run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)
        self.assertEqual((0, ''), (code, error))
        return out

    def test_every_rendered_xml_template_is_well_formed(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.render_cell(directory)
            xml_files = sorted((out / 'freeswitch').rglob('*.xml'))
            self.assertEqual(11, len(xml_files))
            for path in xml_files:
                with self.subTest(file=path.relative_to(out).as_posix()):
                    ET.fromstring(path.read_text(encoding='utf-8'))

    def test_freeswitch_root_xml_pulls_vars_autoload_and_profiles_without_static_users(self):
        with tempfile.TemporaryDirectory() as directory:
            root = ET.fromstring((self.render_cell(directory) / 'freeswitch/freeswitch.xml').read_text())
        includes = [el.attrib.get('data') for el in root.findall('.//X-PRE-PROCESS') if el.attrib.get('cmd') == 'include']
        self.assertEqual(['vars.xml', 'autoload_configs/*.xml', 'sip_profiles/*.xml'], includes)
        self.assertEqual([], root.findall('.//section[@name="directory"]/*'))
        self.assertEqual([], root.findall('.//section[@name="dialplan"]/*'))

    def test_vars_xml_contains_only_cell_runtime_vars_without_unused_policy_vars(self):
        with tempfile.TemporaryDirectory() as directory:
            text = (self.render_cell(directory) / 'freeswitch/vars.xml').read_text()
        root = ET.fromstring(text)
        settings = [el.attrib['data'] for el in root.findall('X-PRE-PROCESS') if el.attrib.get('cmd') == 'set']
        for expected in (
            'cell_id=cell-1',
            'external_sip_ip=192.0.2.10',
            'external_rtp_ip=192.0.2.10',
            'sip_port=5060',
            'tls_port=5061',
            'ws_port=5066',
            'rtp_start=40100',
            'rtp_end=40200',
            'global_codec_prefs=OPUS,PCMU,PCMA',
            'sounds_dir=/usr/share/freeswitch/sounds',
            'sound_prefix=/usr/share/freeswitch/sounds',
        ):
            self.assertIn(expected, settings)
        setting_names = {entry.split('=', 1)[0] for entry in settings}
        for unused in (
            'outbound_max_calls',
            'outbound_max_calls_per_extension',
            'outbound_max_calls_per_minute',
            'outbound_max_seconds',
            'international_calls',
            'recording_announce_sound',
            'unavailable_sound',
        ):
            self.assertNotIn(unused, setting_names)

    def test_modules_conf_loads_mod_hash_and_xml_curl_before_sofia(self):
        with tempfile.TemporaryDirectory() as directory:
            root = ET.fromstring((self.render_cell(directory) / 'freeswitch/autoload_configs/modules.conf.xml').read_text())
        loaded = [el.attrib['module'] for el in root.findall('./modules/load')]
        self.assertEqual(EXPECTED_MODULES, loaded)
        self.assertIn('mod_hash', loaded)
        self.assertNotIn('mod_limit', loaded)
        self.assertLess(loaded.index('mod_xml_curl'), loaded.index('mod_sofia'))
        self.assertLess(loaded.index('mod_xml_curl'), loaded.index('mod_callcenter'))

    def test_local_stream_hold_music_reads_from_the_mounted_sounds_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.render_cell(directory)
            root = ET.fromstring((out / 'freeswitch/autoload_configs/local_stream.conf.xml').read_text())
        stream = root.find('directory')
        self.assertEqual('liwan_default', stream.attrib['name'])
        self.assertEqual('/usr/share/freeswitch/sounds/liwan/music', stream.attrib['path'])

    def test_acl_json_cdr_xml_curl_event_socket_and_switch_configs(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.render_cell(directory)
            acl = ET.fromstring((out / 'freeswitch/autoload_configs/acl.conf.xml').read_text())
            json_cdr = ET.fromstring((out / 'freeswitch/autoload_configs/json_cdr.conf.xml').read_text())
            xml_curl = ET.fromstring((out / 'freeswitch/autoload_configs/xml_curl.conf.xml').read_text())
            esl = ET.fromstring((out / 'freeswitch/autoload_configs/event_socket.conf.xml').read_text())
            switch = ET.fromstring((out / 'freeswitch/autoload_configs/switch.conf.xml').read_text())

        esl_list = acl.find('.//list[@name="liwan_esl"]')
        self.assertIsNotNone(esl_list)
        self.assertEqual('deny', esl_list.attrib['default'])
        esl_cidrs = [node.attrib['cidr'] for node in esl_list.findall('node') if node.attrib.get('type') == 'allow']
        self.assertEqual(['127.0.0.1/32', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'], esl_cidrs)

        trunks_list = acl.find('.//list[@name="liwan_ip_trunks"]')
        self.assertIsNotNone(trunks_list)
        self.assertEqual('deny', trunks_list.attrib['default'])
        self.assertEqual([], trunks_list.findall('node'))

        cdr_params = {p.attrib['name']: p.attrib['value'] for p in json_cdr.findall('.//param')}
        self.assertEqual('/var/log/freeswitch/json_cdr', cdr_params['log-dir'])
        self.assertEqual('/var/log/freeswitch/json_cdr_err', cdr_params['err-log-dir'])
        self.assertEqual('false', cdr_params['log-b-leg'])
        self.assertEqual('true', cdr_params['prefix-a-leg'])
        self.assertEqual('false', cdr_params['encode'])

        gateway = xml_curl.find('.//param[@name="gateway-url"]')
        self.assertIsNotNone(gateway)
        self.assertEqual('http://pbx-agent:8601/fs/xml-curl', gateway.attrib['value'])
        self.assertEqual({'directory', 'dialplan', 'configuration'}, set(gateway.attrib['bindings'].split('|')))
        curl_params = {p.attrib['name']: p.attrib['value'] for p in xml_curl.findall('.//param')}
        self.assertEqual('liwan:xml-curl-secret-value', curl_params['gateway-credentials'])
        self.assertEqual('basic', curl_params['auth-scheme'])
        self.assertEqual('3', curl_params['timeout'])

        esl_params = {p.attrib['name']: p.attrib['value'] for p in esl.findall('.//param')}
        self.assertEqual('0.0.0.0', esl_params['listen-ip'])
        self.assertEqual('8021', esl_params['listen-port'])
        self.assertEqual('esl-secret-value', esl_params['password'])
        self.assertEqual('liwan_esl', esl_params['apply-inbound-acl'])

        switch_params = {p.attrib['name']: p.attrib['value'] for p in switch.findall('.//param')}
        self.assertEqual('40100', switch_params['rtp-start-port'])
        self.assertEqual('40200', switch_params['rtp-end-port'])
        self.assertEqual('1000', switch_params['max-sessions'])

    def test_sip_profiles_enforce_domain_isolation_jssip_auth_and_external_acl(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.render_cell(directory)
            internal_text = (out / 'freeswitch/sip_profiles/internal.xml').read_text()
            external_text = (out / 'freeswitch/sip_profiles/external.xml').read_text()
        internal = {p.attrib['name']: p.attrib['value'] for p in ET.fromstring(internal_text).findall('.//param')}
        external = {p.attrib['name']: p.attrib['value'] for p in ET.fromstring(external_text).findall('.//param')}

        self.assertEqual(':5066', internal['ws-binding'])
        self.assertEqual('false', internal['accept-blind-reg'])
        self.assertEqual('true', internal['auth-calls'])
        self.assertEqual('false', internal['inbound-reg-force-matching-username'])
        self.assertEqual('false', internal['multiple-registrations'])
        self.assertEqual('true', internal['aggressive-nat-detection'])
        self.assertEqual('300', internal['rtp-timeout-sec'])
        self.assertEqual('OPUS,PCMU,PCMA', internal['inbound-codec-prefs'])
        self.assertNotIn('force-register-domain', internal)
        self.assertNotIn('force-register-db-domain', internal)

        self.assertEqual('5060', external['sip-port'])
        self.assertEqual('false', external['tls'])
        self.assertNotIn('tls-sip-port', external)
        self.assertNotIn('tls-cert-dir', external)
        self.assertNotIn('tls-version', external)
        self.assertNotIn('tls-only', external)
        self.assertNotIn('tls-verify-policy', external)
        self.assertEqual('192.0.2.10', external['ext-sip-ip'])
        self.assertEqual('192.0.2.10', external['ext-rtp-ip'])
        self.assertEqual('public', external['context'])
        self.assertEqual('true', external['auth-calls'])
        self.assertEqual('liwan_ip_trunks', external['apply-inbound-acl'])
        self.assertEqual('PCMU,PCMA,OPUS', external['inbound-codec-prefs'])

    def test_external_sip_profile_enables_tls_params_when_sip_tls_is_true(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.render_cell(
                directory,
                LIWAN_TELEPHONY_PUBLIC_SIP='true',
                LIWAN_TELEPHONY_SIP_TLS='true',
                LIWAN_TELEPHONY_SIP_TLS_CERT_DIR='/etc/liwan/telephony/certs',
                LIWAN_TELEPHONY_TLS_PORT='5062',
            )
            external_text = (out / 'freeswitch/sip_profiles/external.xml').read_text()
        external = {p.attrib['name']: p.attrib['value'] for p in ET.fromstring(external_text).findall('.//param')}
        self.assertEqual('true', external['tls'])
        self.assertEqual('false', external['tls-only'])
        self.assertEqual('5062', external['tls-sip-port'])
        self.assertEqual('/etc/freeswitch-tls', external['tls-cert-dir'])
        self.assertEqual('tlsv1.2,tlsv1.3', external['tls-version'])
        self.assertEqual('none', external['tls-verify-policy'])


class CellSchemaAndComposeHardening(unittest.TestCase):
    def render_compose(self, directory: str, **overrides: str) -> tuple[str, dict]:
        out = Path(directory) / 'cell'
        code, _, error = run('--env', write_env(directory, {**FIXED, **overrides}), '--out', out)
        self.assertEqual((0, ''), (code, error))
        text = (out / 'compose.yml').read_text(encoding='utf-8')
        return text, yaml.safe_load(text)

    def test_cell_db_schema_defines_multi_tenant_tables_composite_pk_and_no_unused_tables(self):
        sql = (PACKAGE / 'postgres/01-schema.sql').read_text(encoding='utf-8')
        for table in (
            'cell_tenants',
            'fs_extensions',
            'fs_extension_sessions',
            'fs_lines',
            'fs_inbound_routes',
            'fs_recording_config',
            'fs_queues',
            'fs_queue_members',
            'fs_queue_config',
            'fs_agent_status',
        ):
            self.assertIn(f'CREATE TABLE IF NOT EXISTS {table}', sql)
        self.assertIn('PRIMARY KEY (tenant_id, auth_id)', sql)
        self.assertNotIn('auth_id VARCHAR(96) PRIMARY KEY', sql)
        self.assertIn('ON fs_extension_sessions (tenant_id, extension)', sql)
        self.assertIn("CHECK (policy IN ('always', 'off'))", sql)
        for removed in ('fs_call_records', 'ps_aors', 'ps_auths', 'ps_endpoints', 'liwan_recording_config'):
            self.assertNotIn(removed, sql)

    def test_public_sip_and_turn_toggles_control_published_ports(self):
        for public_sip, turn_pub in (('true', 'true'), ('false', 'false')):
            with self.subTest(public_sip=public_sip, turn_pub=turn_pub), tempfile.TemporaryDirectory() as directory:
                _, compose = self.render_compose(
                    directory,
                    LIWAN_TELEPHONY_PUBLIC_SIP=public_sip,
                    LIWAN_TELEPHONY_TURN_PUBLISHED=turn_pub,
                )
                fs = compose['services']['freeswitch']
                fs_ports = ' '.join(fs['ports'])
                self.assertIn('${LIWAN_TELEPHONY_RTP_START}', fs_ports)
                self.assertEqual(public_sip == 'true', '${LIWAN_TELEPHONY_SIP_PORT:-5060}' in fs_ports)
                # SIP TLS (5061) and cert dir mount stay absent when LIWAN_TELEPHONY_SIP_TLS is false/omitted.
                self.assertNotIn('${LIWAN_TELEPHONY_TLS_PORT:-5061}', fs_ports)
                self.assertNotIn('${LIWAN_TELEPHONY_SIP_TLS_CERT_DIR}:/etc/freeswitch-tls:ro', fs['volumes'])
                # ESL (8021) and WebRTC WS (5066) are NEVER published on the host in compose.yml.
                self.assertNotIn('8021', fs_ports)
                self.assertNotIn('5066', fs_ports)
                self.assertEqual(turn_pub == 'true', 'ports' in compose['services']['coturn'])

    def test_sip_tls_toggle_publishes_tls_port_and_mounts_cert_dir_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            _, compose = self.render_compose(
                directory,
                LIWAN_TELEPHONY_PUBLIC_SIP='true',
                LIWAN_TELEPHONY_SIP_TLS='true',
                LIWAN_TELEPHONY_SIP_TLS_CERT_DIR='/etc/liwan/telephony/certs',
            )
        fs = compose['services']['freeswitch']
        self.assertIn(
            '${LIWAN_TELEPHONY_STATIC_ADDRESS}:${LIWAN_TELEPHONY_TLS_PORT:-5061}:${LIWAN_TELEPHONY_TLS_PORT:-5061}/tcp',
            fs['ports'],
        )
        self.assertIn('${LIWAN_TELEPHONY_SIP_TLS_CERT_DIR}:/etc/freeswitch-tls:ro', fs['volumes'])

    def test_pbx_agent_and_volumes_init_wire_json_cdr_and_cell_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            _, compose = self.render_compose(directory)
        expected_fs_image = (
            'safarov/freeswitch:1.10.12@sha256:b31c743f4c911a19687c61e3214968f2a24f93f9d3d667cc26284192e158ffc6'
        )
        volumes_init = compose['services']['volumes-init']
        self.assertEqual(expected_fs_image, volumes_init['image'])
        init_cmd = volumes_init['command'][0]
        self.assertIn('/var/log/freeswitch/json_cdr', init_cmd)
        self.assertIn('/var/log/freeswitch/json_cdr_err', init_cmd)
        self.assertIn('/var/lib/freeswitch/db', init_cmd)
        self.assertIn('telephony_logs:/var/log/freeswitch', volumes_init['volumes'])
        self.assertIn('telephony_freeswitch_state:/var/lib/freeswitch/db', volumes_init['volumes'])

        fs = compose['services']['freeswitch']
        self.assertEqual(expected_fs_image, fs['image'])
        self.assertEqual(['/usr/bin/freeswitch'], fs['entrypoint'])
        self.assertEqual(
            ['-nf', '-nc', '-nonat', '-conf', '/etc/freeswitch', '-log', '/var/log/freeswitch',
             '-db', '/var/lib/freeswitch/db', '-run', '/var/run/freeswitch'],
            fs['command'],
        )
        self.assertIn('./freeswitch:/etc/freeswitch:ro', fs['volumes'])
        self.assertIn('telephony_logs:/var/log/freeswitch', fs['volumes'])
        self.assertIn('telephony_freeswitch_state:/var/lib/freeswitch/db', fs['volumes'])
        self.assertIn('/var/run/freeswitch:uid=10002,gid=10002,mode=0755', fs['tmpfs'])
        self.assertEqual(['CMD-SHELL', 'nc -w 2 127.0.0.1 8021 </dev/null'], fs['healthcheck']['test'])

        agent = compose['services']['pbx-agent']
        env = agent['environment']
        missing = sorted(set(REQUIRED_AGENT_ENVIRONMENT) - set(env))
        self.assertEqual([], missing)
        self.assertEqual('freeswitch', env['PBX_ESL_HOST'])
        self.assertEqual('8021', env['PBX_ESL_PORT'])
        self.assertEqual('${LIWAN_TELEPHONY_CELL_ID:?}', env['PBX_CELL_ID'])
        self.assertEqual('${LIWAN_TELEPHONY_ESL_PASSWORD:?}', env['PBX_ESL_PASSWORD'])
        self.assertEqual('${LIWAN_TELEPHONY_XML_CURL_SECRET:?}', env['PBX_XML_CURL_SECRET'])
        self.assertEqual(
            'postgresql://telephony_cell:${LIWAN_TELEPHONY_CELL_DB_PASSWORD}@cell-db:5432/telephony_cell',
            env['PBX_CELL_DB_URL'],
        )
        self.assertEqual('${LIWAN_TELEPHONY_SIP_TLS:-false}', env['PBX_SIP_TLS'])
        self.assertEqual('/etc/freeswitch-tls', env['PBX_SIP_TLS_CERT_DIR'])
        self.assertEqual('${LIWAN_TELEPHONY_TLS_PORT:-5061}', env['PBX_TLS_PORT'])
        self.assertEqual('${LIWAN_TELEPHONY_WS_PORT:-5066}', env['PBX_WS_PORT'])
        self.assertEqual('/recordings', env['PBX_RECORDINGS_DIR'])
        self.assertEqual('${LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT:-}', env['PBX_RECORDING_S3_ENDPOINT'])
        self.assertEqual('${LIWAN_TELEPHONY_RECORDING_S3_REGION:-}', env['PBX_RECORDING_S3_REGION'])
        self.assertEqual('${LIWAN_TELEPHONY_RECORDING_S3_BUCKET:-}', env['PBX_RECORDING_S3_BUCKET'])
        self.assertEqual('${LIWAN_TELEPHONY_RECORDING_S3_ACCESS_KEY:-}', env['PBX_RECORDING_S3_ACCESS_KEY'])
        self.assertEqual('${LIWAN_TELEPHONY_RECORDING_S3_SECRET_KEY:-}', env['PBX_RECORDING_S3_SECRET_KEY'])
        self.assertEqual('${LIWAN_TELEPHONY_RECORDING_S3_PREFIX:-}', env['PBX_RECORDING_S3_PREFIX'])
        self.assertEqual('/var/log/freeswitch/json_cdr', env['PBX_CDR_DIR'])
        self.assertIn('telephony_logs:/var/log/freeswitch:ro', agent['volumes'])
        for legacy_var in ('PBX_ARI_URL', 'PBX_ARI_USERNAME', 'PBX_ARI_PASSWORD', 'PBX_CEL_PATH',
                           'PBX_PJSIP_TRANSPORT', 'PBX_PJSIP_CONTEXT'):
            self.assertNotIn(legacy_var, env)
        self.assertEqual(
            {
                'volumes-init': {'condition': 'service_completed_successfully'},
                'cell-db': {'condition': 'service_healthy'},
                'freeswitch': {'condition': 'service_healthy'},
            },
            agent['depends_on'],
        )

    def test_compose_hardening_invariants_hold_on_every_service(self):
        with tempfile.TemporaryDirectory() as directory:
            text, compose = self.render_compose(directory)
        self.assertRegex(text, LOGGING_ANCHOR)
        services = compose['services']
        self.assertEqual(['cell-db', 'coturn', 'freeswitch', 'pbx-agent', 'volumes-init'], sorted(services))
        for name, service in services.items():
            with self.subTest(service=name):
                image = service['image']
                if not LOCAL_IMAGE.match(image):
                    self.assertRegex(image, PINNED_IMAGE)
                self.assertEqual(['ALL'], service['cap_drop'])
                self.assertIn('no-new-privileges:true', service['security_opt'])
                self.assertEqual({'driver': 'json-file', 'options': {'max-size': '10m', 'max-file': '5'}},
                                 service['logging'])
                if name == 'volumes-init':
                    self.assertEqual('0:0', service['user'])
                    self.assertEqual(['CHOWN', 'DAC_OVERRIDE'], service['cap_add'])
                    self.assertEqual('none', service['network_mode'])
                    self.assertTrue(service['read_only'])
                else:
                    self.assertNotIn('cap_add', service)
                    if 'user' in service:
                        self.assertNotIn(str(service['user']).split(':')[0], ('root', '0'))
        self.assertTrue(services['cell-db']['read_only'])
        self.assertEqual(['telephony_internal'], services['cell-db']['networks'])
        self.assertNotIn('ports', services['cell-db'])
        self.assertNotIn('ports', services['pbx-agent'])
        self.assertEqual(['telephony_uplink'], services['coturn']['networks'])
        self.assertTrue(compose['networks']['telephony_internal']['internal'])

    def test_sounds_directory_is_mounted_read_only_in_both_compose_files(self):
        with tempfile.TemporaryDirectory() as directory:
            _, compose = self.render_compose(directory)
        local = yaml.load((PACKAGE / 'compose.local.yml').read_text(encoding='utf-8'), Loader=ComposeLoader)
        for config in (compose, local):
            self.assertIn('./sounds:/usr/share/freeswitch/sounds/liwan:ro', config['services']['freeswitch']['volumes'])

    def test_prompt_volumes_are_isolated_read_only_without_sharing_agent_state(self):
        with tempfile.TemporaryDirectory() as directory:
            _, compose = self.render_compose(directory)
        services = compose['services']
        for namespace in ('ivr', 'callback'):
            target = f'/var/lib/pbx-agent/{namespace}-media'
            volume = f'telephony_{namespace}_media'
            self.assertIn(f'{volume}:{target}:ro', services['freeswitch']['volumes'])
            self.assertIn(f'{volume}:{target}', services['pbx-agent']['volumes'])
            self.assertIn(f'{volume}:{target}', services['volumes-init']['volumes'])
            self.assertIn(target, services['volumes-init']['command'][0])
            self.assertIn(volume, compose['volumes'])
        self.assertFalse(any(mount.startswith('telephony_agent_state:') for mount in services['freeswitch']['volumes']))

    def test_local_compose_override_binds_only_loopback_and_never_publishes_esl(self):
        local = yaml.load((PACKAGE / 'compose.local.yml').read_text(encoding='utf-8'), Loader=ComposeLoader)
        self.assertIn('freeswitch', local['services'])
        self.assertNotIn('asterisk', local['services'])
        ports = local['services']['freeswitch']['ports']
        for entry in ports:
            self.assertTrue(entry.startswith(('127.0.0.1:', '[::1]:')), entry)
            self.assertNotIn(':8021', entry)
        self.assertTrue(any(':5066/tcp' in entry for entry in ports))


if __name__ == '__main__':
    unittest.main()
