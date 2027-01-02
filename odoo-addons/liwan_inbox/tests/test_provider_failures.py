# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The provider boundary: which failures may be retried without risking a duplicate send."""
from unittest.mock import MagicMock, patch

import requests

from odoo.tests import BaseCase, tagged

from odoo.addons.liwan_inbox.adapters import errors, whatsapp


@tagged('post_install', '-at_install', 'liwan')
class TestProviderFailures(BaseCase):

    def call(self, error):
        credentials = whatsapp.Credentials(phone_number_id='12345', business_account_id='67890', access_token='token')
        with patch.object(requests, 'request', side_effect=error):
            with self.assertRaises(errors.ProviderError) as caught:
                whatsapp._call('POST', whatsapp._graph('messages'), credentials)
        return caught.exception

    def test_a_read_timeout_is_unconfirmed_and_not_retried(self):
        error = self.call(requests.exceptions.ReadTimeout('the answer arrived too late'))
        self.assertFalse(error.retryable)
        self.assertTrue(error.unconfirmed)
        self.assertIsNone(error.code)

    def test_a_connection_error_is_retried(self):
        error = self.call(requests.exceptions.ConnectionError('refused'))
        self.assertTrue(error.retryable)
        self.assertFalse(error.unconfirmed)

    def test_a_connect_timeout_is_retried(self):
        error = self.call(requests.exceptions.ConnectTimeout('never reached'))
        self.assertTrue(error.retryable)
        self.assertFalse(error.unconfirmed)

    def test_a_refused_token_or_permission_is_told_apart_from_a_refused_request(self):
        cases = ((401, 0, True), (401, 190, True), (400, 190, True), (403, 10, True), (403, 200, True), (400, 100, False), (400, 131009, False))
        for status, code, unauthorized in cases:
            with self.subTest(status=status, code=code):
                answer = MagicMock(status_code=status)
                answer.json.return_value = {'error': {'code': code, 'message': 'refused'}}
                error = self.call([answer])
                self.assertEqual((error.unauthorized, error.retryable), (unauthorized, False))
