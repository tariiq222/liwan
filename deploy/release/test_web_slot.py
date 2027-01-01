"""Offline candidate-plan boundaries; synthetic inputs, no host or daemon."""
import copy
import importlib
import importlib.util
import unittest

from deploy.release.common import ReleaseError


class SlotTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('deploy.release.web_slot'), 'slot renderer missing')
        self.slot = importlib.import_module('deploy.release.web_slot')
        self.image = 'ghcr.io/tariiq222/liwan-web@sha256:' + 'a' * 64
        self.delivery = {'images': {'linux/amd64': self.image}}
        self.host = 'internal.stg.liwanos.com'
        common = {'read_only': True, 'cap_drop': ['ALL'], 'mem_limit': '128m',
                  'security_opt': ['no-new-privileges:true'], 'restart': 'unless-stopped',
                  'image': 'ghcr.io/tariiq222/liwan-guard@sha256:' + 'b' * 64,
                  'volumes': [{'type': 'bind', 'source': '/trusted/registry', 'target': '/etc/liwan',
                               'read_only': True, 'bind': {'create_host_path': False}}]}
        self.baseline = {'services': {name: copy.deepcopy(common) for name in ('proxy', 'guard', 'web')},
                         'networks': {name: {'name': 'baseline_' + name, 'internal': True}
                                      for name in ('guard_odoo', 'guard_web', 'web_egress', 'commercial_control')}}
        self.baseline['services']['proxy'].update(environment={'DOMAIN': '*.stg.liwanos.com'},
            networks={'edge': {}}, ports=[{'target': 80, 'published': '18080'}],
            volumes=[{'type': 'bind', 'source': '/trusted/Caddyfile', 'target': '/etc/caddy/Caddyfile',
                      'read_only': True, 'bind': {'create_host_path': False}}])
        self.baseline['networks']['edge'] = {'name': 'baseline_edge', 'ipam': {'config': [{'subnet': '172.29.50.0/24'}]}}
        self.baseline['services']['proxy']['environment']['LIWAN_TRUSTED_PROXIES'] = '172.29.50.1/32'
        self.baseline['services']['guard'].update(environment={'LIWAN_GUARD_ODOO_URL': 'http://odoo:8069',
            'LIWAN_GUARD_WEB_URL': 'http://web:3000', 'LIWAN_GUARD_WS_URL': 'http://odoo:8072',
            'LIWAN_SHARED_PROXY_TOKEN': 'synthetic-private'}, networks={'edge': {}, 'guard_odoo': {}, 'guard_web': {}})
        self.baseline['services']['web'].update(environment={'NUXT_ODOO_URL': 'http://guard:8080',
            'NUXT_AI_SERVICE_URL': '', 'LIWAN_SHARED_PROXY_TOKEN': 'synthetic-private'},
            networks={'guard_web': {}, 'commercial_control': {}, 'web_egress': {}})
        self.prepared = {'host': self.host, 'subnet': '172.30.77.0/24', 'gateway': '172.30.77.1/32',
                         'caddyFile': '/trusted/candidate/Caddyfile',
                         'retainedAssets': '/trusted/candidate/immutable-assets'}

    def render(self):
        return self.slot.render_plan(self.baseline, verified_delivery=self.delivery,
                                     tenant_host=self.host, prepared=self.prepared)

    def test_candidate_has_unique_external_dns_and_loopback_ingress(self):
        before = copy.deepcopy(self.baseline)
        plan = self.render()
        self.assertEqual(plan['name'], 'liwan-staging-web')
        self.assertEqual(set(plan['services']), {'internal-web-proxy', 'internal-web-guard', 'internal-web-ui', 'internal-web-recovery'})
        self.assertEqual(plan['services']['internal-web-ui']['image'], self.image)
        self.assertEqual(plan['services']['internal-web-proxy']['ports'],
                         [{'target': 80, 'published': '18181', 'host_ip': '127.0.0.1', 'protocol': 'tcp'}])
        for name, service in plan['services'].items():
            if name not in {'internal-web-proxy', 'internal-web-recovery'}:
                self.assertNotIn('ports', service)
            for network, attachment in service['networks'].items():
                if plan['networks'][network].get('external'):
                    self.assertEqual(attachment, {})
                    if name != 'internal-web-ui':
                        self.assertNotEqual(plan['networks'][network]['name'], 'baseline_guard_web')
        self.assertEqual(plan['services']['internal-web-guard']['networks']['ui'], {'aliases': ['guard']})
        self.assertEqual(plan['services']['internal-web-ui']['networks']['ui'], {'aliases': ['web']})
        self.assertEqual(self.baseline, before)

    def test_recovery_retains_assets_through_original_guard_independently(self):
        plan = self.render()
        recovery = plan['services']['internal-web-recovery']
        proxy = plan['services']['internal-web-proxy']
        self.assertEqual(recovery['image'], self.baseline['services']['proxy']['image'])
        self.assertEqual(recovery['networks'], {'edge': {}})
        self.assertEqual(plan['networks']['edge'], {'external': True, 'name': 'baseline_edge'})
        self.assertEqual(recovery['ports'], [{'target': 80, 'published': '18182', 'host_ip': '127.0.0.1', 'protocol': 'tcp'}])
        self.assertEqual(recovery['volumes'], proxy['volumes'])
        self.assertEqual(recovery['environment']['LIWAN_TRUSTED_PROXIES'], '172.29.50.1/32')
        self.assertNotIn('depends_on', recovery)
        recovery['volumes'].clear()
        self.assertTrue(proxy['volumes'])

    def test_recovery_refuses_ambiguous_original_trust_and_network(self):
        for trust in ('private_ranges', '172.29.50.0/24', '172.29.51.1/32', '172.29.50.1/32 10.0.0.1/32'):
            with self.subTest(trust=trust):
                self.baseline['services']['proxy']['environment']['LIWAN_TRUSTED_PROXIES'] = trust
                with self.assertRaises(ReleaseError):
                    self.render()

    def test_gateway_must_be_exact_and_inside_private_subnet(self):
        for gateway in ('172.30.77.0/24', '172.30.78.1/32', '0.0.0.0/0', '127.0.0.1/32'):
            with self.subTest(gateway=gateway):
                self.prepared['gateway'] = gateway
                with self.assertRaises(ReleaseError):
                    self.render()

    def test_unqualified_host_and_image_refuse_without_secrets(self):
        changes = [('host', '*.stg.liwanos.com'), ('caddyFile', '/tmp/../unsafe')]
        for field, value in changes:
            with self.subTest(field=field):
                original = self.prepared[field]
                self.prepared[field] = value
                with self.assertRaises(ReleaseError) as caught:
                    self.render()
                self.assertNotIn('synthetic-private', str(caught.exception))
                self.prepared[field] = original
        self.delivery['images']['linux/amd64'] = 'untrusted:latest'
        with self.assertRaises(ReleaseError):
            self.render()

    def test_ai_keeps_its_network_without_sharing_guard_authority(self):
        self.baseline['services']['web']['environment']['NUXT_AI_SERVICE_URL'] = 'http://ai:4190'
        plan = self.render()
        ui = plan['services']['internal-web-ui']
        self.assertEqual(ui['networks']['guard_web'], {})
        self.assertEqual(ui['environment']['NUXT_ODOO_URL'], 'http://internal-web-guard:8080')
        self.assertEqual(ui['environment']['NUXT_AI_SERVICE_URL'], 'http://ai:4190')
        self.assertNotIn('guard_web', plan['services']['internal-web-guard']['networks'])
        self.assertEqual(plan['services']['internal-web-guard']['environment']['LIWAN_GUARD_WEB_URL'],
                         'http://internal-web-ui:3000')

    def test_original_images_hardening_and_readonly_mounts_survive(self):
        plan = self.render()
        for role, name in [('proxy', 'internal-web-proxy'), ('guard', 'internal-web-guard')]:
            self.assertEqual(plan['services'][name]['image'], self.baseline['services'][role]['image'])
        for service in plan['services'].values():
            self.assertTrue(service['read_only'])
            self.assertEqual(service['cap_drop'], ['ALL'])
            self.assertTrue(all(mount['read_only'] for mount in service['volumes']))
        proxy = plan['services']['internal-web-proxy']
        self.assertEqual(proxy['environment']['LIWAN_TRUSTED_PROXIES'], '172.30.77.1/32')
        self.assertEqual(proxy['environment']['DOMAIN'], 'http://' + self.host)
        self.assertEqual(proxy['environment']['LIWAN_AUTO_HTTPS'], 'off')
        self.assertTrue(any(mount['target'] == '/srv/liwan-retained-assets' for mount in proxy['volumes']))

    def test_namespace_escape_and_writable_shared_mount_refuse(self):
        for field, value in [('privileged', True), ('network_mode', 'host'),
                             ('container_name', 'live-web'), ('mem_limit', 0)]:
            with self.subTest(field=field):
                original = copy.deepcopy(self.baseline['services']['web'])
                self.baseline['services']['web'][field] = value
                with self.assertRaises(ReleaseError):
                    self.render()
                self.baseline['services']['web'] = original
        self.baseline['services']['guard']['volumes'][0]['read_only'] = False
        with self.assertRaises(ReleaseError):
            self.render()

    def test_backend_network_must_already_belong_to_baseline_guard(self):
        del self.baseline['services']['guard']['networks']['guard_odoo']
        with self.assertRaises(ReleaseError):
            self.render()

    def test_reserved_or_ambiguous_tenant_labels_are_refused(self):
        for label in ('admin', 'app', 'restore', 'demo', 'r-anything', 'demo-anything',
                      'internal--web', 'a' * 64, '-internal', 'internal-', 'Internal'):
            with self.subTest(label=label):
                self.host = label + '.stg.liwanos.com'
                self.prepared['host'] = self.host
                with self.assertRaises(ReleaseError):
                    self.render()

    def test_only_canonical_rfc1918_ingress_subnets_are_admitted(self):
        for subnet, gateway in [('169.254.4.0/24', '169.254.4.1/32'),
                                ('192.0.0.0/24', '192.0.0.1/32'),
                                ('0.0.0.0/24', '0.0.0.1/32'),
                                ('198.18.0.0/24', '198.18.0.1/32'),
                                ('127.0.0.0/24', '127.0.0.1/32'),
                                ('172.30.77.0/255.255.255.0', '172.30.77.1/32')]:
            with self.subTest(subnet=subnet):
                self.prepared.update(subnet=subnet, gateway=gateway)
                with self.assertRaises(ReleaseError):
                    self.render()

    def test_prepared_bind_paths_must_have_one_canonical_absolute_spelling(self):
        for field in ('caddyFile', 'retainedAssets'):
            for value in ('//trusted/file', '/trusted//file', '/trusted/./file',
                          '/trusted/../file', 'trusted/file', '/trusted/file\x00', '/'):
                with self.subTest(field=field, value=value):
                    original = self.prepared[field]
                    self.prepared[field] = value
                    with self.assertRaises(ReleaseError):
                        self.render()
                    self.prepared[field] = original


if __name__ == '__main__':
    unittest.main()
