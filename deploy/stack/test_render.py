# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The stack renderer: toggle blocks, their refusals, the Odoo config template and the tenant-storage service."""
from __future__ import annotations

import io
import json
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from deploy import odoo_sizing
from deploy.shared import validate_odoo_config
from deploy.stack import render

ENVIRONMENTS = Path(__file__).resolve().parents[1] / 'environments'
TOGGLES_ON = {'LIWAN_STACK_COMMERCIAL_EDGE': True, 'LIWAN_STACK_DB_HOST_LINK': True}
TOGGLES_OFF = {'LIWAN_STACK_COMMERCIAL_EDGE': False, 'LIWAN_STACK_DB_HOST_LINK': False}
ENV_ON = {'LIWAN_STACK_COMMERCIAL_EDGE': 'true', 'LIWAN_STACK_DB_HOST_LINK': 'true'}


def stack(env: dict[str, str]) -> dict:
    return yaml.safe_load(render.render_stack(env))


class ToggleBlocks(unittest.TestCase):
    def test_a_true_block_stays_and_a_false_block_goes_with_its_markers(self):
        text = 'a\n  # @if LIWAN_STACK_DB_HOST_LINK\n  b\n  # @endif\nc\n'
        self.assertEqual('a\n  b\nc\n', render.render_template(text, TOGGLES_ON))
        self.assertEqual('a\nc\n', render.render_template(text, TOGGLES_OFF))

    def test_two_blocks_are_decided_independently(self):
        text = '# @if LIWAN_STACK_COMMERCIAL_EDGE\nx\n# @endif\n# @if LIWAN_STACK_DB_HOST_LINK\ny\n# @endif\n'
        toggles = {'LIWAN_STACK_COMMERCIAL_EDGE': True, 'LIWAN_STACK_DB_HOST_LINK': False}
        self.assertEqual('x\n', render.render_template(text, toggles))

    def test_nested_blocks_are_refused(self):
        text = '# @if LIWAN_STACK_COMMERCIAL_EDGE\n# @if LIWAN_STACK_DB_HOST_LINK\n# @endif\n# @endif\n'
        with self.assertRaisesRegex(render.StackError, 'nest'):
            render.render_template(text, TOGGLES_ON)

    def test_an_unclosed_block_is_refused(self):
        with self.assertRaisesRegex(render.StackError, 'never closed'):
            render.render_template('# @if LIWAN_STACK_DB_HOST_LINK\nx\n', TOGGLES_ON)

    def test_an_endif_without_a_block_is_refused(self):
        with self.assertRaisesRegex(render.StackError, 'without a block'):
            render.render_template('x\n# @endif\n', TOGGLES_ON)

    def test_an_unknown_toggle_in_the_template_is_refused(self):
        with self.assertRaisesRegex(render.StackError, 'unknown toggle'):
            render.render_template('# @if LIWAN_STACK_NOPE\nx\n# @endif\n', TOGGLES_ON)

    def test_another_stack_key_in_the_env_file_is_ignored_and_named(self):
        env = {**ENV_ON, 'LIWAN_STACK_NOPE': 'true', 'LIWAN_STACK_ALSO': 'x'}
        self.assertEqual(TOGGLES_ON, render.toggles_of(env))
        self.assertEqual(['LIWAN_STACK_ALSO', 'LIWAN_STACK_NOPE'], render.ignored_toggles(env))
        self.assertEqual([], render.ignored_toggles(ENV_ON))

    def test_a_misspelled_known_toggle_is_refused_because_the_real_one_is_missing(self):
        env = {key: value for key, value in ENV_ON.items() if key != 'LIWAN_STACK_DB_HOST_LINK'}
        with self.assertRaisesRegex(render.StackError, 'LIWAN_STACK_DB_HOST_LINK is missing'):
            render.toggles_of({**env, 'LIWAN_STACK_DB_HOST_LNK': 'true'})

    def test_a_missing_toggle_is_refused(self):
        with self.assertRaisesRegex(render.StackError, 'missing'):
            render.toggles_of({'LIWAN_STACK_COMMERCIAL_EDGE': 'true'})

    def test_only_exactly_true_or_false_is_accepted(self):
        for value in ('', 'True', 'TRUE', '1', 'yes', 'on', ' true', 'false ', 'null'):
            with self.subTest(value=value), self.assertRaisesRegex(render.StackError, 'exactly true or false'):
                render.toggles_of({**ENV_ON, 'LIWAN_STACK_DB_HOST_LINK': value})

    def test_a_refused_render_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / 'bad.env'
            env.write_text('LIWAN_STACK_COMMERCIAL_EDGE=maybe\nLIWAN_STACK_DB_HOST_LINK=true\n', encoding='utf-8')
            with self.assertRaises(render.StackError), render.rendered_stack(env):
                self.fail('the stack must not render')


class WebEgressHosts(unittest.TestCase):
    UNREACHABLE = ('http://intake.example.test', 'intake.example.test', 'https://intake.example.test:8443', 'https://intake.example.test:x',
                   'https://', 'https://.example.test', 'https://[::1]', 'https://intake_1.example.test', 'https://user:hunter2@a_b.test')

    def hosts(self, **env):
        return render.sizing_variables(env)[render.WEB_EGRESS_HOSTS]

    def test_the_intake_host_is_the_lowercase_hostname_of_its_url(self):
        for url, host in (('', ''), ('https://intake.example.test', 'intake.example.test'),
                          ('https://Intake.Example.test:443/base', 'intake.example.test')):
            with self.subTest(url=url):
                self.assertEqual(self.hosts(NUXT_FEEDBACK_INTAKE_URL=url), host)

    def test_a_url_the_proxy_cannot_tunnel_to_refuses_the_render_without_echoing_it(self):
        for name, extra in ((render.FEEDBACK_INTAKE_URL, {}),
                            (render.PLATFORM_CENTER_CONTROL_URL, {render.PLATFORM_CENTER_PROXY_URL: 'http://web-egress:3128'})):
            for url in self.UNREACHABLE:
                with self.subTest(name=name, url=url), self.assertRaisesRegex(render.StackError, name) as raised:
                    render.render_stack({**ENV_ON, **extra, name: url})
                self.assertNotIn(url, str(raised.exception))
                self.assertNotIn('hunter2', str(raised.exception))

    def test_the_platform_center_host_joins_only_when_its_calls_go_through_the_proxy(self):
        control = {'NUXT_PLATFORM_CENTER_CONTROL_URL': 'https://Platform.example.test'}
        proxy = {'NUXT_PLATFORM_CENTER_PROXY_URL': 'http://web-egress:3128'}
        self.assertEqual(self.hosts(**control), '')
        self.assertEqual(self.hosts(**control, **proxy), 'platform.example.test')
        self.assertEqual(self.hosts(**control, **proxy, NUXT_FEEDBACK_INTAKE_URL='https://intake.example.test'),
                         'intake.example.test,platform.example.test')
        self.assertEqual(self.hosts(**control, **proxy, NUXT_FEEDBACK_INTAKE_URL='https://platform.example.test/x'), 'platform.example.test')

    def test_without_the_proxy_the_control_url_is_not_judged_and_with_it_one_is_required(self):
        render.render_stack({**ENV_ON, 'NUXT_PLATFORM_CENTER_CONTROL_URL': 'https://control-api:4187'})
        with self.assertRaisesRegex(render.StackError, 'NUXT_PLATFORM_CENTER_CONTROL_URL must be'):
            render.render_stack({**ENV_ON, 'NUXT_PLATFORM_CENTER_PROXY_URL': 'http://web-egress:3128'})


class PlatformSite(unittest.TestCase):
    """The host and the address list of the Liwan instance's edge site: a value Caddy cannot load stops the edge for every tenant."""

    def test_public_addresses_and_ranges_separated_by_spaces_are_accepted(self):
        for value in ('', ' ', '8.8.8.8', '8.8.8.8/32', '8.8.8.0/24 1.1.1.1', ' 8.8.8.8  1.1.1.1 ', '2606:4700:4700::1111',
                      '2606:4700::/32 2001:4860:4860::8888', '2606:4700:4700:0:0:0:0:1111/128'):
            with self.subTest(value=value):
                render.render_stack({**ENV_ON, render.PLATFORM_ALLOW: value})

    def test_anything_else_is_refused_by_name_and_position_without_echoing_it(self):
        malformed = ('8.8.8.8,1.1.1.1', '8.8.8.8,', 'private_ranges', 'liwan.example.test', '{env.X}', '{$X}', '8.8.8', '8.8.8.8/', '8.8.8.8/33',
                     '8.8.8.0/024', '8.8.8.0/255.255.255.0', '08.8.8.8', '8.8.8.8/24', '8.8.8.8/8/8', '-8.8.8.8', '2606:4700::/129',
                     '2606:4700:4700::1111%eth0', '[2606:4700:4700::1111]', '8.8.8.8:443', '٨.8.8.8', '#', '"8.8.8.8"',
                     '8.8.8.8\t1.1.1.1', '8.8.8.8\x1c1.1.1.1', '8.8.8.8\n1.1.1.1', '8.8.8.8\n')
        open_or_private = ('0.0.0.0/0', '::/0', '8.0.0.0/5', '0.0.0.0/1', '128.0.0.0/1', '0.0.0.0', '10.0.0.1', '172.16.0.0/12', '172.29.41.128/25',
                           '192.168.1.1', '100.64.0.1', '127.0.0.1', '169.254.169.254', '192.0.2.1', '198.51.100.7', '203.0.113.9', '198.18.0.1',
                           '224.0.0.1', '255.255.255.255', '::', '::1', '::ffff:8.8.8.8', '::ffff:0:0/96', '64:ff9b::808:808', 'fe80::1', 'fc00::/7',
                           'fd00::1', 'ff02::1', '2001:db8::1', '2002:808:808::1', '2001::1', '2000::/3', '3fff::1')
        for value in malformed + open_or_private:
            with self.subTest(value=value), self.assertRaisesRegex(render.StackError, '^LIWAN_PLATFORM_ALLOW entry 2 is not a public') as raised:
                render.render_stack({**ENV_ON, render.PLATFORM_ALLOW: f'9.9.9.9 {value}'})
            if len(value) > 3:
                self.assertNotIn(value, str(raised.exception))

    def test_the_host_is_one_hostname_of_its_own(self):
        for value in ('', 'platform.example.test', 'Platform.Example.test', 'control-platform.invalid'):
            with self.subTest(value=value):
                render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: value, 'ADMIN_DOMAIN': 'admin.example.test'})
        for value in ('https://platform.example.test', 'platform.example.test:443', 'platform.example.test/x', 'a.example.test b.example.test',
                      'a.example.test,b.example.test', '*.example.test', 'platform.example.test.', '{$DOMAIN}', ' ', 'pla\u212aform.example.test'):
            with self.subTest(value=value), self.assertRaisesRegex(render.StackError, '^CONTROL_PLATFORM_DOMAIN must be one hostname'):
                render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: value})

    def test_a_label_caddy_reads_as_punycode_is_refused(self):
        for value in ('xn--zz.test', 'xn--0.test', 'a.xn--b', 'XN--zz.test', 'ab--cd.test'):
            with self.subTest(value=value), self.assertRaisesRegex(render.StackError, '^CONTROL_PLATFORM_DOMAIN must not have a label') as raised:
                render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: value})
            self.assertNotIn(value, str(raised.exception))
        render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: 'a--b.example.test'})

    def test_the_host_of_another_site_is_compared_without_its_scheme_port_and_path(self):
        for address in ('p.test', 'P.test:443', 'https://p.test:443', 'http://p.test:80', 'p.test/', 'http://p.test/x', 'http://a.test,p.test:443',
                        'http://a.test https://p.test/'):
            for name in ('DOMAIN', *render.OTHER_SITES):
                with self.subTest(name=name, address=address), self.assertRaisesRegex(render.StackError, f'must differ from the hosts of {name}:'):
                    render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: 'p.test', name: address})
        with self.assertRaisesRegex(render.StackError, 'must differ from the hosts of LIWAN_RESTORE_DOMAIN:'):
            render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: 'p.test', 'LIWAN_RESTORE_DOMAIN': 'a.test p.test'})

    def test_a_wildcard_a_parent_and_the_dotted_spelling_are_other_sites(self):
        for name, address in (('DOMAIN', 'http://test, http://*.test'), ('DOMAIN', 'http://p.test.'), ('DOMAIN', 'http://a.p.test:443'),
                              ('LIWAN_RESTORE_DOMAIN', 'p.test')):
            with self.subTest(name=name, address=address):
                render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: 'p.test', name: address})

    def test_a_host_another_site_of_the_edge_has_is_refused_naming_both_settings(self):
        for name, other in (('CONTROL_WEBHOOK_DOMAIN', 'Hooks.example.test'), ('ADMIN_DOMAIN', 'hooks.example.test'),
                            ('LIWAN_TIKTOK_RELAY_HOST', 'hooks.example.test'), ('DOMAIN', 'http://a.example.test, http://hooks.example.test')):
            with self.subTest(name=name), self.assertRaisesRegex(render.StackError, f'^CONTROL_PLATFORM_DOMAIN must differ from the hosts of {name}'):
                render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: 'hooks.example.test', name: other})
        for name, reserved in render.OTHER_SITES.items():
            self.assertIn(f'{{{name}:-{reserved}}}', (render.STACK / 'compose.yml').read_text(encoding='utf-8'))
            with self.subTest(name=name), self.assertRaisesRegex(render.StackError, name):
                render.render_stack({**ENV_ON, render.PLATFORM_DOMAIN: reserved})


class EnvParsing(unittest.TestCase):
    def test_quotes_and_hashes_are_read_as_the_release_command_reads_them(self):
        from deploy.release.common import read_env_file
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'x.env'
            path.write_text('# note\nLIWAN_STACK_COMMERCIAL_EDGE="true"\nLIWAN_STACK_DB_HOST_LINK=\'false\'\nPLAIN=a#b\nQUOTED="a#b"\n', encoding='utf-8')
            values = render.read_env(path)
            self.assertEqual(values, read_env_file(path))
        self.assertEqual({'LIWAN_STACK_COMMERCIAL_EDGE': 'true', 'LIWAN_STACK_DB_HOST_LINK': 'false', 'PLAIN': 'a#b', 'QUOTED': 'a#b'}, values)
        self.assertEqual({True, False}, set(render.toggles_of(values).values()))


class PlainPlatformLines(unittest.TestCase):
    """Compose reads more env forms than the parser: a line only Compose reads would reach the proxy unchecked."""
    BAD = {'LIWAN_PLATFORM_ALLOW': ('0.0.0.0/0', '8.8.8.8'), 'CONTROL_PLATFORM_DOMAIN': ('https://x.test/y', 'x.test')}

    def write(self, directory, text):
        path = Path(directory) / 'x.env'
        path.write_bytes(text.encode('utf-8'))
        return path

    def test_every_form_but_one_plain_line_is_refused_by_name_without_echoing_it(self):
        forms = ('export {n}={bad}', 'export\t{n}={bad}', '{n}: {bad}', '{n}={good}\n{n}: {bad}', '{n}={good}\nexport {n}={bad}', '{n}:{bad} = x',
                 '{n}', '\ufeff{n}={bad}', 'X="a" {n}={bad}', '{n}={good}\x0c {bad}', '{n}={bad}\nX=1\r{n}={good}', '{n}={good}\x1c',
                 '{n}={bad}\n# note\x85{n}={good}', '{n}={bad}\nX="\n{n}={good}\n"', '{n}={good} {n}={bad}', '\u00a0{n}={bad}',
                 # A comment line to the parser that closes a quoted value begun above, so Compose reads the rest of it.
                 'X_NOTE="\n# " {n}={bad}', "X_NOTE='\n# ' {n}={bad}", 'X_NOTE="\n# " export {n}={bad}', 'X_NOTE="\n  # text " {n}: {bad}',
                 '{n}={good}\nX_NOTE="\n#" {n}={bad}', 'X_NOTE="\n# {n} " {n}={bad}')
        with tempfile.TemporaryDirectory() as directory:
            for name, (bad, good) in self.BAD.items():
                for form in forms:
                    path = self.write(directory, 'A=1\n' * (not form.startswith('\ufeff')) + form.format(n=name, bad=bad, good=good) + '\n')
                    with self.subTest(name=name, form=form), self.assertRaisesRegex(render.StackError, f'^{name} must be set by one plain') as raised:
                        render.read_env(path)
                    self.assertNotIn(bad, str(raised.exception))

    def test_the_forms_both_read_alike_and_comments_are_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, (_, good) in self.BAD.items():
                for line in ('{n}={good}', '  {n} = {good} ', '{n}="{good}"', "{n}='{good}'", '{n}={good}\r', '# {n}: note\n#{n}=x\n{n}={good}',
                             '# the caf\u00e9 of {n}\n{n}={good}', '# {n} is the host\'s "own"\n{n}={good}'):
                    with self.subTest(name=name, line=line):
                        self.assertEqual(good, render.read_env(self.write(directory, line.format(n=name, good=good) + '\nMY_' + name + '_X: 1\n'))[name])
            self.assertEqual({}, render.read_env(self.write(directory, '# export LIWAN_PLATFORM_ALLOW=0.0.0.0/0\n')))

    def test_the_tracked_templates_keep_their_comments(self):
        for path in sorted(ENVIRONMENTS.glob('*.env.example')):
            with self.subTest(template=path.name):
                self.assertEqual(('', ''), tuple(render.read_env(path)[name] for name in (render.PLATFORM_DOMAIN, render.PLATFORM_ALLOW)))

    def test_the_bundle_of_the_release_refuses_them_too(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
            out = Path(directory) / 'out'
            out.mkdir()
            out.chmod(0o700)
            extra = self.write(directory, 'export LIWAN_PLATFORM_ALLOW=0.0.0.0/0\n')
            self.assertEqual(1, render.main(['bundle', '--env-file', str(Bundle.ENV), '--env-file', str(extra), '--out', str(out)]))
            self.assertEqual([], list(out.iterdir()))
        self.assertIn('LIWAN_PLATFORM_ALLOW', stderr.getvalue())
        self.assertNotIn('0.0.0.0', stderr.getvalue())


class Bundle(unittest.TestCase):
    ENV = Path(__file__).resolve().parents[1] / 'environments' / 'local.env.example'

    def run_bundle(self, *arguments):
        with mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
            return render.main(['bundle', *arguments]), stderr.getvalue()

    def private_directory(self, directory):
        out = Path(directory) / 'out'
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        return out

    def test_it_writes_the_four_files_private_and_a_manifest_the_release_command_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.private_directory(directory)
            self.assertEqual((0, ''), self.run_bundle('--env-file', str(self.ENV), '--out', str(out)))
            self.assertEqual(['compose.yml', 'odoo.conf', 'sizing.env', 'stack.json'], sorted(path.name for path in out.iterdir()))
            for path in out.iterdir():
                self.assertEqual(0o600, stat.S_IMODE(path.stat().st_mode), path.name)
            self.assertEqual({'contract': 1, 'compose': 'compose.yml', 'envFiles': ['sizing.env'], 'odooConf': 'odoo.conf',
                              'projectDirectory': 'deploy'}, json.loads((out / 'stack.json').read_text()))
            self.assertEqual(render.render_stack(render.read_env(self.ENV)), (out / 'compose.yml').read_text())
            self.assertIn('; Rendered by deploy/stack/render.py', (out / 'odoo.conf').read_text())
            self.assertIn('LIWAN_ODOO_MEM_LIMIT=', (out / 'sizing.env').read_text())

    def test_a_later_env_file_wins_as_the_release_env_does(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.private_directory(directory)
            override = Path(directory) / 'release.env'
            override.write_text('LIWAN_STACK_DB_HOST_LINK=false\n')
            self.assertEqual(0, self.run_bundle('--env-file', str(self.ENV), '--env-file', str(override), '--out', str(out))[0])
            self.assertNotIn('liwan-dbhost', (out / 'compose.yml').read_text())

    def test_a_refused_render_exits_1_names_the_key_and_never_a_secret_value(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.private_directory(directory)
            bad = Path(directory) / 'bad.env'
            bad.write_text(self.ENV.read_text().replace('LIWAN_STACK_DB_HOST_LINK=', 'LIWAN_STACK_DB_HOST_LNK=')
                           + 'DB_PASSWORD=hunter2-secret-value\n')  # a misspelled toggle
            code, error = self.run_bundle('--env-file', str(bad), '--out', str(out))
            self.assertEqual(1, code)
            self.assertIn('LIWAN_STACK_DB_HOST_LINK', error)
            self.assertNotIn('hunter2', error)
            self.assertEqual([], list(out.iterdir()))
            lacking = Path(directory) / 'lacking.env'
            lacking.write_text(''.join(line + '\n' for line in self.ENV.read_text().splitlines() if not line.startswith('DB_PASSWORD=')))
            code, error = self.run_bundle('--env-file', str(lacking), '--out', str(out))
            self.assertEqual(1, code)
            self.assertIn('DB_PASSWORD', error)

    def test_another_stack_key_is_ignored_naming_it_once_by_name_only(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.private_directory(directory)
            extra = Path(directory) / 'extra.env'
            extra.write_text(self.ENV.read_text() + 'LIWAN_STACK_FUTURE=hunter2-secret-value\n')
            code, error = self.run_bundle('--env-file', str(extra), '--out', str(out))
            self.assertEqual(0, code)
            self.assertEqual('render: ignored: LIWAN_STACK_FUTURE\n', error)
            self.assertTrue((out / 'stack.json').exists())

    def test_a_missing_env_file_exits_1_naming_the_file(self):
        with tempfile.TemporaryDirectory() as directory:
            code, error = self.run_bundle('--env-file', str(Path(directory) / 'absent.env'), '--out', str(self.private_directory(directory)))
            self.assertEqual(1, code)
            self.assertIn('absent.env', error)

    def test_a_bad_command_line_or_output_directory_exits_2(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.private_directory(directory)
            loose = Path(directory) / 'loose'
            loose.mkdir(mode=0o755)
            loose.chmod(0o755)
            for arguments in ((), ('--out', str(out)), ('--env-file', str(self.ENV)), ('--env-file', str(self.ENV), '--out'),
                              ('--bogus', 'x', '--env-file', str(self.ENV), '--out', str(out)),
                              ('--env-file', str(self.ENV), '--out', str(loose)),
                              ('--env-file', str(self.ENV), '--out', str(Path(directory) / 'missing'))):
                with self.subTest(arguments=arguments):
                    code, error = self.run_bundle(*arguments)
                    self.assertEqual(2, code)
                    self.assertTrue(error)
            self.assertEqual([], list(out.iterdir()))
            self.assertEqual([], list(loose.iterdir()))

    def test_the_stdout_mode_still_prints_the_compose_file(self):
        with mock.patch('sys.stdout', new_callable=io.StringIO) as stdout:
            self.assertEqual(0, render.main([str(self.ENV)]))
        self.assertEqual(render.render_stack(render.read_env(self.ENV)), stdout.getvalue())
        with mock.patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(2, render.main([]))


class RenderedStack(unittest.TestCase):
    def test_the_template_leaves_no_marker_behind_in_any_shape(self):
        for toggles in (ENV_ON, {key: 'false' for key in ENV_ON}):
            with self.subTest(toggles=toggles):
                for line in render.render_stack(toggles).splitlines():
                    self.assertIsNone(render.IF_LINE.match(line) or render.ENDIF_LINE.match(line), line)

    def test_the_commercial_edge_adds_its_networks_mounts_and_variables_and_nothing_else_when_off(self):
        on, off = stack(ENV_ON), stack({key: 'false' for key in ENV_ON})
        self.assertIn('commercial_control', on['networks'])
        self.assertNotIn('commercial_control', off['networks'])
        self.assertEqual(['edge'], off['services']['proxy']['networks'])
        self.assertEqual(['guard_web'], off['services']['web']['networks'])
        self.assertNotIn('LIWAN_PROSPECT_HOST', off['services']['guard']['environment'])
        self.assertNotIn('NUXT_CUSTOMER_COMMERCIAL_ENABLED', off['services']['web']['environment'])

    def test_the_mounts_that_must_not_create_a_host_path_declare_it_in_the_file(self):
        """`compose config` prints or drops this value by its own version, so the rendered file is what is asserted."""
        services = stack(ENV_ON)['services']
        declared = {(name, index) for name, service in services.items()
                    for index, mount in enumerate(service.get('volumes') or [])
                    if isinstance(mount, dict) and (mount.get('bind') or {}).get('create_host_path') is False}
        self.assertEqual({('odoo', 2), *(('proxy', index) for index in range(3, 8)), ('tenant-storage', 0), ('web', 2)}, declared)

    def test_the_host_link_adds_the_port_and_the_network_only_when_on(self):
        on = stack({**ENV_ON, 'LIWAN_STACK_COMMERCIAL_EDGE': 'false'})
        off = stack({key: 'false' for key in ENV_ON})
        self.assertEqual(['database', 'db_host'], on['services']['db']['networks'])
        self.assertIn('ports', on['services']['db'])
        self.assertIn('db_host', on['networks'])
        self.assertEqual(['database'], off['services']['db']['networks'])
        self.assertNotIn('ports', off['services']['db'])
        self.assertNotIn('db_host', off['networks'])

    def test_every_tracked_env_template_declares_valid_toggles_and_a_tag_policy(self):
        for path in sorted(ENVIRONMENTS.glob('*.env.example')):
            with self.subTest(template=path.name):
                values = render.read_env(path)
                render.toggles_of(values)
                self.assertIn(values['LIWAN_RELEASE_TAG_POLICY'], ('highest', 'explicit'))

    def test_the_renderer_never_names_an_environment(self):
        source = (Path(render.__file__)).read_text(encoding='utf-8')
        for name in ('staging', 'production', 'local'):
            with self.subTest(name=name):
                self.assertIsNone(re.search(rf'\b{name}\b', source, re.IGNORECASE))

    def test_sizing_variables_are_exactly_the_ones_the_template_requires(self):
        text = (render.STACK / 'compose.yml').read_text()
        required = set(re.findall(
            r'\$\{(LIWAN_(?:PG|PGBOUNCER)_[A-Z_]+|LIWAN_[A-Z_]+_MEM_(?:LIMIT|RESERVATION)|LIWAN_PROXY_GOMEMLIMIT'
            r'|NUXT_ODOO_POOL_SESSION_(?:ACTIVE|QUEUED)|NUXT_SESSION_CHECK_CONCURRENCY):\?',
            text,
        ))
        self.assertEqual(required | {render.WEB_EGRESS_HOSTS}, set(render.sizing_variables({})))
        for key in (odoo_sizing.WEB_SESSION_POOL_ACTIVE_KEY, odoo_sizing.WEB_SESSION_POOL_QUEUED_KEY,
                    odoo_sizing.WEB_SESSION_CHECK_CONCURRENCY_KEY):
            self.assertIn(f'{key}: "${{{key}:?set by render.py from deploy/odoo_sizing.py}}"', text)
        self.assertIn(
            f'GOMEMLIMIT: ${{{odoo_sizing.PROXY_GOMEMLIMIT_KEY}:?set by render.py from deploy/odoo_sizing.py}}',
            text,
        )
        self.assertIn(
            f'memswap_limit: ${{{odoo_sizing.PROXY_MEM_LIMIT_KEY}:?set by render.py from deploy/odoo_sizing.py}}',
            text,
        )

    def test_proxy_service_renders_healthcheck_memswap_limit_and_gomemlimit(self):
        proxy = stack(ENV_ON)['services']['proxy']
        self.assertEqual(proxy['memswap_limit'], proxy['mem_limit'])
        self.assertEqual(
            proxy['environment']['GOMEMLIMIT'],
            f'${{{odoo_sizing.PROXY_GOMEMLIMIT_KEY}:?set by render.py from deploy/odoo_sizing.py}}',
        )
        self.assertEqual(proxy['healthcheck'], {
            'test': ['CMD', 'wget', '-q', '-T', '3', '-O', '/dev/null', 'http://127.0.0.1:2019/reverse_proxy/upstreams'],
            'interval': '10s',
            'timeout': '5s',
            'retries': 3,
            'start_period': '15s',
        })

    def test_web_admission_variables_come_from_the_box_profile_and_land_in_sizing_env(self):
        cases = (
            ({}, '4', '64', '1', '320m', '280MiB'),  # default jeddah_a1: 3 workers
            ({odoo_sizing.BOX_PROFILE_KEY: 'staging_12g', render.pools.CAPACITY_KEY: '10'}, '4', '64', '1', '256m', '224MiB'),  # 2 workers
            ({odoo_sizing.BOX_PROFILE_KEY: 'e5_6ocpu_48g'}, '7', '112', '4', '1216m', '1064MiB'),  # 9 workers
        )
        for env, active, queued, checks, proxy_mem, proxy_gomem in cases:
            with self.subTest(env=env):
                variables = render.sizing_variables(env)
                self.assertEqual(variables[odoo_sizing.WEB_SESSION_POOL_ACTIVE_KEY], active)
                self.assertEqual(variables[odoo_sizing.WEB_SESSION_POOL_QUEUED_KEY], queued)
                self.assertEqual(variables[odoo_sizing.WEB_SESSION_CHECK_CONCURRENCY_KEY], checks)
                self.assertEqual(variables[odoo_sizing.PROXY_MEM_LIMIT_KEY], proxy_mem)
                self.assertEqual(variables[odoo_sizing.PROXY_GOMEMLIMIT_KEY], proxy_gomem)
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'out'
            out.mkdir(mode=0o700)
            out.chmod(0o700)
            profile_env = Path(directory) / 'e5.env'
            profile_env.write_text(Bundle.ENV.read_text() + 'LIWAN_BOX_PROFILE=e5_6ocpu_48g\n', encoding='utf-8')
            self.assertEqual(0, render.main(['bundle', '--env-file', str(profile_env), '--out', str(out)]))
            sizing = render.read_env(out / render.SIZING_FILE)
            self.assertEqual(sizing[odoo_sizing.WEB_SESSION_POOL_ACTIVE_KEY], '7')
            self.assertEqual(sizing[odoo_sizing.WEB_SESSION_POOL_QUEUED_KEY], '112')
            self.assertEqual(sizing[odoo_sizing.WEB_SESSION_CHECK_CONCURRENCY_KEY], '4')
            self.assertEqual(sizing['LIWAN_GUARD_MEM_LIMIT'], '384m')
            self.assertEqual(sizing[odoo_sizing.PROXY_MEM_LIMIT_KEY], '1216m')
            self.assertEqual(sizing[odoo_sizing.PROXY_GOMEMLIMIT_KEY], '1064MiB')

    def test_capacity_keys_in_an_env_file_are_refused_by_name(self):
        forbidden = (
            'NUXT_ODOO_POOL_SESSION_ACTIVE',
            'NUXT_ODOO_POOL_SESSION_QUEUED',
            'NUXT_ODOO_POOL_PUBLIC_ACTIVE',
            'NUXT_ODOO_POOL_HEAVY_QUEUED',
            'NUXT_ODOO_POOL_CUSTOM_ACTIVE',
            'NUXT_ODOO_MAX_CONCURRENCY',
            'NUXT_SESSION_CHECK_CONCURRENCY',
            'LIWAN_PROXY_GOMEMLIMIT',
        )
        for key in forbidden:
            for value in ('99', ''):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(render.StackError, key) as raised:
                        render.render_stack({**ENV_ON, key: value})
                    self.assertNotIn('99', str(raised.exception))
                    with self.assertRaisesRegex(render.StackError, key):
                        render.sizing_variables({key: value})
                    with self.assertRaisesRegex(render.StackError, key):
                        render.sizing_plan({key: value})
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'out'
            out.mkdir(mode=0o700)
            out.chmod(0o700)
            for line in ('NUXT_ODOO_POOL_SESSION_ACTIVE=99\n', 'export NUXT_ODOO_MAX_CONCURRENCY=64\n',
                         'NUXT_SESSION_CHECK_CONCURRENCY: 8\n', 'NUXT_ODOO_POOL_PDF_ACTIVE=\n',
                         'LIWAN_PROXY_GOMEMLIMIT=512MiB\n', 'export LIWAN_PROXY_GOMEMLIMIT=512MiB\n',
                         'LIWAN_PROXY_GOMEMLIMIT: 512MiB\n',
                         "# don't set NUXT_ODOO_POOL_SESSION_ACTIVE here\n",
                         "# don't set LIWAN_PROXY_GOMEMLIMIT here\n",
                         'FOO=1 # NUXT_ODOO_MAX_CONCURRENCY note\n'):
                bad = Path(directory) / 'bad.env'
                bad.write_text(Bundle.ENV.read_text() + line, encoding='utf-8')
                key = re.search(r'(?:NUXT|LIWAN)_[A-Z0-9_]+', line).group(0)
                with self.subTest(line=line), mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
                    self.assertEqual(1, render.main(['bundle', '--env-file', str(bad), '--out', str(out)]))
                    self.assertIn(
                        f'capacity keys come from deploy/odoo_sizing.py and may be named in an env file only on a plain comment line: {key}',
                        stderr.getvalue(),
                    )
                    self.assertEqual([], list(out.iterdir()))
            # Comments naming capacity keys and non-capacity session-check tuning keys stay allowed.
            ok = Path(directory) / 'ok.env'
            ok.write_text(Bundle.ENV.read_text()
                          + '# NUXT_ODOO_POOL_SESSION_ACTIVE comes from sizing.env\n'
                          + '# LIWAN_PROXY_GOMEMLIMIT comes from sizing.env\n'
                          + 'NUXT_SESSION_CHECK_CACHE_SIZE=1024\n'
                          + 'NUXT_SESSION_CHECK_TIMEOUT_MS=5000\n'
                          + 'NUXT_SESSION_CHECK_TTL_MS=30000\n', encoding='utf-8')
            self.assertEqual(0, render.main(['bundle', '--env-file', str(ok), '--out', str(out)]))

    def test_the_session_budget_key_in_an_env_file_is_refused_without_blaming_sizing(self):
        key, reason = 'NUXT_SESSION_BUDGET_PER_MINUTE', 'the per-session request budget is fixed in the web server'
        for check in (lambda: render.render_stack({**ENV_ON, key: '60000'}), lambda: render.sizing_plan({key: '60000'})):
            with self.assertRaisesRegex(render.StackError, f'{reason} and must not be set in an env file: {key}') as raised:
                check()
            self.assertNotIn('odoo_sizing', str(raised.exception))
            self.assertNotIn('60000', str(raised.exception))
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'out'
            out.mkdir(mode=0o700)
            out.chmod(0o700)
            for line in (f'{key}=60000\n', f'export {key}=60000\n', f'{key}: 60000\n', f'FOO=1 # {key} note\n'):
                bad = Path(directory) / 'bad.env'
                bad.write_text(Bundle.ENV.read_text() + line, encoding='utf-8')
                with self.subTest(line=line), mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
                    self.assertEqual(1, render.main(['bundle', '--env-file', str(bad), '--out', str(out)]))
                    self.assertIn(f'{reason} and may be named in an env file only on a plain comment line: {key}',
                                  stderr.getvalue())
                    self.assertNotIn('odoo_sizing', stderr.getvalue())
                    self.assertEqual([], list(out.iterdir()))

    def test_the_optional_containers_are_reserved_from_the_sizing_key_of_the_env_file(self):
        key = odoo_sizing.SIZING_SERVICES_KEY
        base = {odoo_sizing.BOX_PROFILE_KEY: 'e5_6ocpu_48g', 'COMPOSE_PROFILES': 'tiktok,restore'}
        names = lambda env: {item['item'] for item in render.sizing_plan(env).memory_plan}
        # COMPOSE_PROFILES does not switch anything on for sizing: only the explicit key does.
        self.assertFalse({'tiktok-relay (plan limit)', 'restore-db (plan limit)'} & names(base))
        self.assertIn('tiktok-relay (plan limit)', names({**base, key: 'tiktok'}))
        selected = names({**base, key: 'restore, tenant-storage'})
        self.assertTrue({'restore-db (plan limit)', 'restore-odoo (plan limit)', 'tenant-storage (plan limit)',
                         'tenant-storage-egress (plan limit)'} <= selected)
        self.assertNotIn('tiktok-relay (plan limit)', selected)

    def test_an_unknown_sizing_service_is_refused_by_name(self):
        with self.assertRaisesRegex(render.StackError, r'LIWAN_SIZING_SERVICES names unknown services: tiktok-relay'):
            render.sizing_plan({'LIWAN_SIZING_SERVICES': 'tiktok-relay'})

    def test_a_host_that_cannot_hold_a_named_service_is_refused_with_the_cause(self):
        with self.assertRaisesRegex(render.StackError, r'LIWAN_SIZING_SERVICES'):
            render.sizing_plan({'LIWAN_SIZING_SERVICES': 'restore'})  # the 4 OCPU / 24 GB production box
        staging = {odoo_sizing.BOX_PROFILE_KEY: 'staging_12g', render.pools.CAPACITY_KEY: '10',
                   'LIWAN_SIZING_SERVICES': 'tenant-storage'}
        with self.assertRaisesRegex(render.StackError, r'memory_fits_box.*over-commit.*LIWAN_SIZING_SERVICES'):
            render.sizing_plan(staging)

    def test_a_plan_that_serves_fewer_tenants_than_declared_is_refused_by_name(self):
        with self.assertRaisesRegex(render.StackError, r'plan_serves_fewer_tenants: .* serves 10 tenants but '
                                    r'LIWAN_TENANT_CAPACITY declares 40'):
            render.sizing_plan({odoo_sizing.BOX_PROFILE_KEY: 'staging_12g'})
        self.assertEqual(render.sizing_plan({odoo_sizing.BOX_PROFILE_KEY: 'staging_12g', render.pools.CAPACITY_KEY: '10'})
                         .tenants_served, 10)
        self.assertEqual(render.sizing_plan({}).tenants_served, odoo_sizing.DEFAULT_TENANT_CAPACITY)

    def test_sizing_ceilings_match_the_plan(self):
        plan = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        values = render.sizing_variables({})
        ceiling = (plan.workers + plan.max_cron_threads) * plan.limit_memory_hard_mib
        self.assertGreaterEqual(int(values['LIWAN_ODOO_MEM_LIMIT'].removesuffix('m')), ceiling)
        self.assertEqual(str(plan.postgres_max_connections), values['LIWAN_PG_MAX_CONNECTIONS'])

    def test_sizing_helpers_require_an_env_and_follow_tenant_capacity(self):
        with self.assertRaises(TypeError):
            render.sizing_plan()
        with self.assertRaises(TypeError):
            render.sizing_variables()
        key = render.pools.CAPACITY_KEY
        small = render.sizing_variables({key: '20'})
        expected = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions(tenants=20))
        self.assertEqual(str(expected.postgres_max_connections), small['LIWAN_PG_MAX_CONNECTIONS'])
        with self.assertRaises(render.StackError):
            render.sizing_variables({key: '0'})

    def test_sizing_follows_box_profile_and_refuses_unknown_profiles(self):
        default_vars = render.sizing_variables({})
        self.assertEqual(default_vars, render.sizing_variables({odoo_sizing.BOX_PROFILE_KEY: ''}))
        self.assertEqual(default_vars, render.sizing_variables({odoo_sizing.BOX_PROFILE_KEY: 'jeddah_a1'}))

        staging = {odoo_sizing.BOX_PROFILE_KEY: 'staging_12g', render.pools.CAPACITY_KEY: '10'}
        small_vars = render.sizing_variables(staging)
        expected = odoo_sizing.plan_for_profile('staging_12g', tenants=10)
        self.assertEqual(small_vars, {**odoo_sizing.compose_variables(expected), render.WEB_EGRESS_HOSTS: ''})
        self.assertEqual(small_vars['LIWAN_ODOO_MEM_LIMIT'], '4096m')
        self.assertEqual(small_vars['LIWAN_DB_MEM_LIMIT'], '5120m')
        self.assertEqual(small_vars['LIWAN_PG_SHARED_BUFFERS'], '1GB')
        self.assertLess(
            int(small_vars['LIWAN_ODOO_MEM_LIMIT'].removesuffix('m')),
            int(default_vars['LIWAN_ODOO_MEM_LIMIT'].removesuffix('m')),
        )

        # Rendered odoo.conf for the 12 GiB profile passes the shared runtime validator.
        conf = render.odoo_conf({
            'DB_PASSWORD': 'db-secret-value',
            'LIWAN_ODOO_ADMIN_PASSWD': '$pbkdf2-sha512$29000$abc',
            **staging,
        })
        self.assertIn(f'workers = {expected.workers}\n', conf)
        self.assertIn(f'max_cron_threads = {expected.max_cron_threads}\n', conf)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'odoo.conf'
            path.write_text(conf, encoding='utf-8')
            os.chmod(path, 0o400)
            validate_odoo_config.validate_config(str(path))

        secret = 'hunter2-unknown-box'
        with self.assertRaises(render.StackError) as raised:
            render.sizing_variables({odoo_sizing.BOX_PROFILE_KEY: secret})
        self.assertIn(odoo_sizing.BOX_PROFILE_KEY, str(raised.exception))
        self.assertNotIn(secret, str(raised.exception))

    def test_harness_stack_render_uses_env_capacity_for_sizing_and_odoo_conf(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'harness_stack_render', Path(__file__).resolve().parents[2] / 'tools/shared_acceptance_live/stack_render.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        key = render.pools.CAPACITY_KEY
        base = {'LIWAN_IMAGE_TAG': 'test', 'ODOO_COMMIT': 'abc', 'DB_PASSWORD': 'db-secret',
                'DB_ADMIN_PASSWORD': 'admin-secret', 'LIWAN_ODOO_ADMIN_PASSWD': "'$pbkdf2-sha512$1$c2FsdA$aGFzaA'"}
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory)
            (run_dir / module.HARNESS_ENV).write_text(
                ''.join(f'{k}={v}\n' for k, v in {**base, key: '20'}.items()), encoding='utf-8')
            paths = module.render_run(run_dir)
            sizing = render.read_env(paths['sizing.env'])
            expected = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions(tenants=20))
            self.assertEqual(str(expected.postgres_max_connections), sizing['LIWAN_PG_MAX_CONNECTIONS'])
            self.assertEqual(str(expected.pgbouncer_max_db_connections), sizing['LIWAN_PGBOUNCER_MAX_DB_CONNECTIONS'])
            (run_dir / module.HARNESS_ENV).write_text(
                ''.join(f'{k}={v}\n' for k, v in {**base, key: '99'}.items()), encoding='utf-8')
            with self.assertRaises(render.StackError):
                module.render_run(run_dir)


class TenantStorage(unittest.TestCase):
    def setUp(self):
        self.services = stack(ENV_ON)['services']

    def test_the_provisioner_logs_nowhere_because_its_stdout_carries_the_secret_once(self):
        self.assertEqual({'driver': 'none'}, self.services['tenant-storage']['logging'])

    def test_the_provisioner_and_its_proxy_are_profile_gated_so_up_never_starts_them(self):
        for name in ('tenant-storage', 'tenant-storage-egress'):
            with self.subTest(service=name):
                self.assertEqual(['tenant-storage'], self.services[name]['profiles'])

    def test_the_provisioner_has_no_port_no_stdin_and_only_the_internal_network(self):
        service = self.services['tenant-storage']
        self.assertNotIn('ports', service)
        self.assertNotIn('expose', service)
        self.assertIs(False, service['stdin_open'])
        self.assertEqual(['tenant_storage'], service['networks'])
        self.assertEqual([{'source': 'oci_provision_key'}, {'source': 'oci_naming_key'}], service['secrets'])

    def test_its_proxy_allows_the_iam_and_object_storage_hosts_and_no_private_destination(self):
        environment = self.services['tenant-storage-egress']['environment']
        self.assertEqual('yes', environment['EGRESS_DENY_PRIVATE'])
        hosts = environment['AI_EGRESS_HOSTS'].split(',')
        self.assertEqual(['identity.', 'objectstorage.'], [host.split('${')[0] for host in hosts])
        self.assertEqual(2, len(hosts))
        self.assertEqual(['tenant_storage', 'edge'], self.services['tenant-storage-egress']['networks'])
        self.assertTrue(stack(ENV_ON)['networks']['tenant_storage']['internal'])

    def test_the_provisioner_environment_names_no_secret(self):
        for name in self.services['tenant-storage']['environment']:
            with self.subTest(variable=name):
                self.assertNotRegex(name, r'KEY|SECRET|PASSWORD|TOKEN')

    def test_no_other_service_logs_to_none(self):
        silent = {name for name, service in self.services.items() if service.get('logging') == {'driver': 'none'}}
        self.assertEqual({'tenant-storage'}, silent)


class OdooConfigTemplate(unittest.TestCase):
    ENV = {'DB_PASSWORD': 'db-secret-value', 'LIWAN_ODOO_ADMIN_PASSWD': '$pbkdf2-sha512$29000$abc'}

    def test_it_renders_every_placeholder_and_no_brace_is_left(self):
        text = render.odoo_conf(self.ENV)
        self.assertNotIn('{{', text)
        self.assertIn('db_password = db-secret-value', text)
        self.assertIn('admin_passwd = $pbkdf2-sha512$29000$abc', text)
        self.assertIn('workers = 3\n', text)

    def test_the_rendered_file_passes_the_shared_validator(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'odoo.conf'
            path.write_text(render.odoo_conf(self.ENV), encoding='utf-8')
            os.chmod(path, 0o400)
            validate_odoo_config.validate_config(str(path))

    def test_a_missing_secret_is_refused(self):
        for key in self.ENV:
            with self.subTest(key=key), self.assertRaisesRegex(render.StackError, key):
                render.odoo_conf({name: value for name, value in self.ENV.items() if name != key})

    def test_an_empty_secret_is_refused(self):
        with self.assertRaises(render.StackError):
            render.odoo_conf({**self.ENV, 'DB_PASSWORD': ''})

    def test_a_missing_key_is_refused(self):
        with self.assertRaisesRegex(render.StackError, r"missing \['B'\]"):
            render.render_placeholders('{{A}} {{B}}', {'A': '1'})

    def test_an_unused_key_is_refused(self):
        with self.assertRaisesRegex(render.StackError, r"unused \['C'\]"):
            render.render_placeholders('{{A}}', {'A': '1', 'C': '3'})

    def test_a_repeated_placeholder_is_filled_everywhere(self):
        self.assertEqual('1-1', render.render_placeholders('{{A}}-{{A}}', {'A': '1'}))

    def test_the_template_uses_exactly_the_keys_the_renderer_supplies(self):
        keys = set(render.PLACEHOLDER.findall((render.STACK / 'odoo.conf.template').read_text(encoding='utf-8')))
        self.assertEqual(keys, set(render.odoo_conf_values(self.ENV)))


if __name__ == '__main__':
    unittest.main()
