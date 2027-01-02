"""Offline operator-policy transformation; no daemon or copied stock Caddyfile."""
import hashlib
import importlib
import importlib.util
import re
import unittest
from unittest.mock import patch

from deploy.release.common import ReleaseError


# Only the transformation boundaries are fixtures. The coordinator separately
# adapts the actual pinned release file with the production proxy binary.
ORIGINAL = b'''(guarded_site) {
\troute {
\t\timport refuse_forged_routing
\t\trate_limit { }
\t\trequest_header X-Liwan-Client-Ip {client_ip}
\t\treverse_proxy guard:8080 {
\t\t\theader_up -Forwarded
\t\t\theader_up -X-Liwan-Tenant-Revision
\t\t}
\t}
}
{$DOMAIN} {
\troute {
\t\timport maintenance_gate
\t\timport /etc/caddy/telephony/*.caddy
\t\trespond @telephonyReserved 404
\t\timport guarded_site
\t}
\timport access_log
}

# Restore hosts, untrusted supplemental sites must disappear
{$LIWAN_RESTORE_DOMAIN} { }
import /etc/caddy/commercial/*.caddy
'''


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('deploy.release.web_slot_policy'),
                             'operator policy renderer missing')
        self.policy = importlib.import_module('deploy.release.web_slot_policy')

    def render_fixture(self, value=ORIGINAL):
        with patch.object(self.policy, 'SOURCE_SHA256', hashlib.sha256(value).hexdigest()):
            return self.policy.render_caddyfile(value)

    def test_unrecognized_source_is_refused_without_echoing_its_contents(self):
        for value in (b'', b'private-value', ORIGINAL, ORIGINAL.decode(), bytearray(ORIGINAL), None):
            with self.subTest(kind=type(value).__name__):
                with self.assertRaises(ReleaseError) as caught:
                    self.policy.render_caddyfile(value)
                self.assertNotIn('private-value', str(caught.exception))

    def test_render_keeps_guarding_and_has_only_the_approved_site(self):
        result = self.render_fixture()
        self.assertTrue(result.endswith(b'\n'))
        self.assertEqual(result, self.render_fixture())
        self.assertNotIn(b'commercial', result)
        self.assertNotIn(b'LIWAN_RESTORE', result)
        self.assertNotIn(b'import /etc/caddy/telephony/', result)
        self.assertIn(b'\t\timport maintenance_gate\n', result)
        self.assertIn(b'\t\trespond @telephonyReserved 404\n', result)
        self.assertIn(b'\t\trequest_header X-Liwan-Client-Ip {client_ip}\n', result)
        self.assertIn(b'\t\t\theader_up -Forwarded\n', result)
        self.assertIn(b'{$DOMAIN} {\n', result)
        self.assertLess(result.index(b'import refuse_forged_routing'),
                        result.index(b'handle_response @retainedMissing'))
        self.assertLess(result.index(b'rate_limit'), result.index(b'handle_response @retainedMissing'))

    def test_only_missing_guard_response_can_enter_retained_file_handler(self):
        result = self.render_fixture().decode()
        self.assertIn('@retainedMissing status 404\n', result)
        self.assertIn('handle_response @retainedMissing {\n', result)
        self.assertIn('method GET HEAD\n', result)
        self.assertIn('{http.reverse_proxy.header.Set-Cookie} == null`', result)
        self.assertNotIn('{http.reverse_proxy.header.Set-Cookie} == ""', result)
        self.assertIn('copy_response\n', result)
        self.assertIn('root * /srv/liwan-retained-assets\n', result)
        self.assertIn('try_files {http.request.orig_uri}\n', result)
        self.assertIn('public, max-age=31536000, immutable', result)
        self.assertIn('X-Content-Type-Options nosniff', result)
        self.assertNotIn('browse', result)

    def test_discarded_relay_upstream_does_not_invalidate_guard_boundary(self):
        source = ORIGINAL + b'\t\t\theader_up -X-Liwan-Tenant-Revision\n'
        self.assertEqual(self.render_fixture(source), self.render_fixture())

    def test_actual_hash_only_and_issued_immutable_names_are_eligible(self):
        for path in ('/_nuxt/Abc_1234.js', '/_nuxt/styles.Bc_12345.css',
                     '/_nuxt/a.b.0123456789abcdef.mjs',
                     '/_nuxt/builds/meta/12345678-1234-1234-1234-123456789abc.json',
                     '/_i18n/Abc12345/ar.json', '/_i18n/ar.0123456789.json'):
            with self.subTest(path=path):
                self.assertIsNotNone(re.fullmatch(self.policy.IMMUTABLE_PATH, path))

    def test_aliases_nonimmutable_and_arbitrary_files_never_match(self):
        for path in ('/_nuxt/builds/latest.json', '/_nuxt/app.js', '/_i18n/ar.json',
                     '/_nuxt/a.html', '/_nuxt/Abc12345.js.gz', '/fonts/a.woff2',
                     '/_nuxt/.private/Abc12345.js', '/_nuxt/../Abc12345.js',
                     '/_nuxt/a/./Abc12345.js', '/_nuxt//Abc12345.js',
                     '/_nuxt/Abc12345.js?x=1', '/_nuxt/Abc12345.js#x',
                     '/_nuxt/%41bc12345.js', '/_nuxt/a%2fAbc12345.js',
                     '/_nuxt/a\\Abc12345.js', '/_NUXT/Abc12345.js',
                     '//_nuxt/Abc12345.js', '/_nuxt/Abc12345.js/',
                     '/_nuxt/a..b/Abc12345.js', '/_nuxt/Abc12345.json'):
            with self.subTest(path=path):
                self.assertIsNone(re.fullmatch(self.policy.IMMUTABLE_PATH, path))

    def test_missing_or_repeated_transform_boundary_refuses(self):
        for value in (ORIGINAL.replace(b'# Restore hosts,', b'# absent,'),
                      ORIGINAL.replace(b'\t\timport /etc/caddy/telephony/*.caddy\n', b''),
                      ORIGINAL.replace(b'\t\t\theader_up -X-Liwan-Tenant-Revision\n', b''),
                      ORIGINAL.replace(b'\t\timport /etc/caddy/telephony/*.caddy\n',
                          b'\t\timport /etc/caddy/telephony/*.caddy\n' * 2)):
            with self.subTest(value=value):
                with self.assertRaises(ReleaseError):
                    self.render_fixture(value)


if __name__ == '__main__':
    unittest.main()
