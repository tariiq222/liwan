"""Offline checks of the installed systemd boundary; never start a service."""
from __future__ import annotations

import configparser
from pathlib import Path
import shlex
import unittest


UNITS = Path(__file__).with_name('staging-web')
BASE = 'liwan-staging-web'


class EntryUnitTests(unittest.TestCase):
    def unit(self, name):
        path = UNITS / name
        self.assertTrue(path.is_file(), f'missing operator unit: {name}')
        self.assertFalse(path.is_symlink(), f'unit must be an ordinary reviewed file: {name}')
        parser = configparser.ConfigParser(interpolation=None, delimiters=('=',), strict=False)
        parser.optionxform = str
        raw = path.read_text()
        seen = set()
        section = None
        for line in raw.splitlines():
            if line.startswith('['):
                section = line
            elif '=' in line and not line.startswith(('#', ';')):
                key = (section, line.split('=', 1)[0])
                if key in seen:
                    self.assertEqual((name, key),
                                     (BASE + '-activate.service', ('[Service]', 'ExecStartPre')))
                seen.add(key)
        parser.read_string(raw)
        return parser

    def test_only_loopback_and_private_fixed_unix_listeners_are_exposed(self):
        # A wildcard listener or relaxed UNIX mode exposes the internal route.
        listeners = {
            BASE: '127.0.0.1:18180',
            BASE + '-original': '/run/liwan-staging-web/original.sock',
            BASE + '-candidate': '/run/liwan-staging-web/candidate.sock',
            BASE + '-recovery': '/run/liwan-staging-web/recovery.sock',
        }
        for name, address in listeners.items():
            with self.subTest(name=name):
                section = self.unit(name + '.socket')['Socket']
                self.assertEqual(section['ListenStream'], address)
                self.assertEqual(section['Accept'], 'no')
                self.assertEqual(section['Service'], name + '.service')
                self.assertEqual(section['SocketUser'], 'root')
                self.assertEqual(section['SocketGroup'], 'root')
                self.assertEqual(section['SocketMode'], '0600')
                self.assertEqual(section['DirectoryMode'], '0700')
                self.assertEqual(section['RemoveOnStop'], 'no')

    def test_gateway_cannot_start_without_both_preserved_socket_endpoints(self):
        # Missing ordering can serve a selector before its endpoint exists.
        for suffix in ('.socket', '.service'):
            unit = self.unit(BASE + suffix)['Unit']
            dependencies = {BASE + '-original.socket', BASE + '-candidate.socket', BASE + '-recovery.socket'}
            self.assertTrue(dependencies <= set(unit['Requires'].split()))
            self.assertTrue(dependencies <= set(unit['After'].split()))
            self.assertEqual(unit['IgnoreOnIsolate'], 'yes')

    def test_stock_relays_use_only_fixed_peers_without_restarts_or_idle_expiry(self):
        # A shell, dynamic peer, private network, or timer breaks durable pass-through.
        peers = {
            BASE: '/etc/liwan-release/staging-web/selected.sock',
            BASE + '-original': '127.0.0.1:18080',
            BASE + '-candidate': '127.0.0.1:18181',
            BASE + '-recovery': '127.0.0.1:18182',
        }
        for name, peer in peers.items():
            with self.subTest(name=name):
                unit = self.unit(name + '.service')
                service = unit['Service']
                self.assertEqual(shlex.split(service['ExecStart']), [
                    '/usr/lib/systemd/systemd-socket-proxyd', '--connections-max=1024', peer])
                self.assertEqual(service['User'], 'root')
                self.assertEqual(service['Group'], 'root')
                self.assertEqual(service['Restart'], 'no')
                self.assertEqual(service['ProtectSystem'], 'strict')
                self.assertEqual(service['NoNewPrivileges'], 'yes')
                self.assertEqual(service['CapabilityBoundingSet'], '')
                self.assertEqual(service['IPAddressDeny'], 'any')
                self.assertEqual(service['IPAddressAllow'], 'localhost')
                self.assertEqual(service['PrivateNetwork'], 'no')
                self.assertEqual(set(service['RestrictAddressFamilies'].split()), {'AF_UNIX', 'AF_INET'})
                self.assertEqual(service['MemoryMax'], '128M')
                self.assertEqual(service['TasksMax'], '16')
                self.assertNotIn('RuntimeMaxSec', service)
                self.assertNotIn('RuntimeDirectory', service)
                self.assertNotIn('ReadWritePaths', service)
                self.assertNotIn('PartOf', unit['Unit'])
                self.assertNotIn('BindsTo', unit['Unit'])

    def test_activation_loads_only_encrypted_reader_and_cleans_separate_private_runtime(self):
        # Persistent credentials or shared runtime cleanup can leak access or remove live sockets.
        service = self.unit(BASE + '-activate.service')['Service']
        self.assertEqual(service['Type'], 'oneshot')
        self.assertEqual(service['User'], 'root')
        self.assertEqual(service['Group'], 'root')
        self.assertEqual(service['UMask'], '0077')
        self.assertEqual(service['LoadCredentialEncrypted'],
                         'liwan-staging-web-ghcr:/etc/credstore.encrypted/liwan-staging-web-ghcr')
        self.assertEqual(service['Environment'],
                         'DOCKER_CONFIG=/run/liwan-release/staging-web/docker-config')
        self.assertEqual(service['RuntimeDirectory'], 'liwan-release/staging-web/docker-config')
        self.assertEqual(service['RuntimeDirectoryMode'], '0700')
        self.assertEqual(service['RuntimeDirectoryPreserve'], 'no')
        self.assertEqual(service['RemainAfterExit'], 'no')
        self.assertEqual(service['Restart'], 'no')
        self.assertEqual(service.get('PrivateTmp'), 'yes')
        self.assertNotIn('InaccessiblePaths', service)
        self.assertEqual(service['TimeoutStartSec'], '840s')
        self.assertEqual(service['CapabilityBoundingSet'], 'CAP_DAC_READ_SEARCH')
        self.assertEqual(service['AmbientCapabilities'], '')
        self.assertEqual(service['ProtectSystem'], 'strict')
        self.assertEqual(service['NoNewPrivileges'], 'yes')
        self.assertEqual(set(service['ReadWritePaths'].split()), {
            '/var/lib/liwan-release', '/etc/liwan-release/staging-web'})

    def test_activation_has_one_reviewed_controller_pin_and_no_trigger_arguments(self):
        # A user-controlled executable or extra command allows unreviewed privileged work.
        unit = self.unit(BASE + '-activate.service')
        self.assertEqual(unit['Unit']['Requisite'], BASE + '.socket')
        self.assertNotIn('Requires', unit['Unit'])
        service = unit['Service']
        self.assertEqual(shlex.split(service['ExecStart']), [
            '/usr/bin/python3', '-I', '-B',
            '/opt/liwan/release-engine/@CONTROLLER_SHA@/deploy/release/web_activate.py', 'activate'])
        self.assertEqual(sum(path.read_text().count('@CONTROLLER_SHA@')
                             for path in UNITS.iterdir()), 1)
        self.assertEqual({key for key in service if key.startswith('Exec')}, {'ExecStart', 'ExecStartPre'})
        before = [shlex.split(line.split('=', 1)[1]) for line in
                  (UNITS / (BASE + '-activate.service')).read_text().splitlines()
                  if line.startswith('ExecStartPre=')]
        target = '/run/liwan-release/staging-web/docker-config/config.json'
        self.assertEqual(before, [
            ['/usr/bin/test', '!', '-e', target],
            ['/usr/bin/test', '!', '-L', target],
            ['/usr/bin/install', '-m', '0600', '-T', '--', '%d/liwan-staging-web-ghcr', target],
        ])
        self.assertNotIn('Install', unit)


if __name__ == '__main__':
    unittest.main()
