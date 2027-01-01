# Part of Odoo. See LICENSE file for full copyright and licensing details.
import os
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.models.client_address import client_address, client_bucket

PEER = '10.0.0.1'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestClientAddress(TransactionCase):

    def _address(self, mode, headers):
        """The client of a request from PEER carrying HEADERS, in a deployment of tenancy MODE."""
        with patch.dict(os.environ, {'LIWAN_TENANCY_MODE': mode}):
            return client_address(SimpleNamespace(environ={'REMOTE_ADDR': PEER}, headers=headers))

    def test_shared_reads_the_edge_header(self):
        for address in ('203.0.113.9', '2001:db8:0:1::7'):
            self.assertEqual(self._address('shared', {'X-Liwan-Client-Ip': address}), address)

    def test_outside_shared_a_sent_header_is_ignored(self):
        for mode in ('', 'dedicated'):
            for sent in ('203.0.113.9', 'not-an-ip'):
                self.assertEqual(self._address(mode, {'X-Liwan-Client-Ip': sent}), PEER, (mode, sent))

    def test_a_missing_or_malformed_header_names_no_client(self):
        self.assertEqual(self._address('shared', {}), '')
        self.assertEqual(self._address('shared', {'X-Forwarded-For': '203.0.113.9'}), '')
        for sent in ('', 'unknown', '203.0.113.9, 198.51.100.7', 'fe80::1%eth0'):
            self.assertEqual(self._address('shared', {'X-Liwan-Client-Ip': sent}), '', sent)

    def test_a_client_is_its_address_or_its_ipv6_64(self):
        self.assertEqual(client_bucket('10.0.0.1'), '10.0.0.1')
        self.assertEqual(client_bucket('::ffff:10.0.0.1'), '10.0.0.1')
        self.assertEqual(client_bucket('2001:db8:0:1:aaaa::1'), client_bucket('2001:db8:0:1:bbbb::2'))
        self.assertNotEqual(client_bucket('2001:db8:0:1::1'), client_bucket('2001:db8:0:2::1'))
        for invalid in ('', 'not-an-address', '10.0.0.1, 10.0.0.2', '10.0.0.256', '2001:db8::1%eth0'):
            self.assertIsNone(client_bucket(invalid), invalid)
