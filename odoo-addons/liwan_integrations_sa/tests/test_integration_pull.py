# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The request rules of the machine routes (``controllers/pull.py``), without a request."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_integrations_sa.controllers import pull
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused

SINCE = '2030-01-15T10:30:00Z'
SINCE_STORED = datetime(2030, 1, 15, 10, 30)


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationPull(TransactionCase):

    def assertInvalid(self, field, args):
        with self.assertRaises(ApiError) as refused:
            pull.parse_pull_query(args)
        error = refused.exception
        self.assertEqual((error.status, error.code, error.field), (422, 'invalid', field))

    def test_defaults(self):
        self.assertEqual(pull.parse_pull_query({'updated_since': SINCE}), (SINCE_STORED, 0, 100))

    def test_the_given_cursor_and_limit_are_read(self):
        for limit in (1, 200):
            with self.subTest(limit=limit):
                args = {'updated_since': SINCE, 'after_id': '9' * 18, 'limit': str(limit)}
                self.assertEqual(pull.parse_pull_query(args), (SINCE_STORED, int('9' * 18), limit))

    def test_the_fraction_of_a_second_is_dropped(self):
        updated_since = pull.parse_pull_query({'updated_since': '2030-01-15T10:30:00.999999999Z'})[0]
        self.assertEqual(updated_since, SINCE_STORED)

    def test_updated_since_is_required(self):
        self.assertInvalid('updated_since', {})

    def test_an_unknown_key_is_refused_on_its_name(self):
        self.assertInvalid('cursor', {'updated_since': SINCE, 'cursor': '3'})

    def test_an_unknown_key_with_a_lone_surrogate_is_named_in_encodable_text(self):
        with self.assertRaises(ApiError) as refused:
            pull.refuse_unknown_fields({'\ud800': 1}, ())
        error = refused.exception
        self.assertEqual((error.field, error.message), ('\\ud800', "field '\\\\ud800' is not accepted"))

    def test_a_bad_timestamp_is_refused(self):
        for value in (
            '2030-01-15', '2030-01-15T10:30Z', '2030-01-15T10:30:00', '2030-01-15T10:30:00+00:00',
            '2030-02-30T10:30:00Z', '2030-01-15T24:00:00Z', SINCE + '\n', SINCE + '\x00',
            '\u0662\u0660\u0663\u0660-01-15T10:30:00Z',
        ):
            with self.subTest(value=value):
                self.assertInvalid('updated_since', {'updated_since': value})

    def test_a_bad_integer_is_refused_on_its_field(self):
        for field in ('after_id', 'limit'):
            for value in ('', '-1', '1.5', 'x', '5\n', '\u0665', '\u00b2', '0' * 18 + '1', '9' * 5000):
                with self.subTest(field=field, value=value[:30]):
                    self.assertInvalid(field, {'updated_since': SINCE, field: value})

    def test_a_limit_outside_the_page_is_refused(self):
        for value in ('0', '201'):
            with self.subTest(value=value):
                self.assertInvalid('limit', {'updated_since': SINCE, 'limit': value})

    def test_a_timestamp_that_is_not_text_is_refused(self):
        with self.assertRaises(ApiError) as refused:
            pull.parse_utc_timestamp(1894703400, 'reported_at')
        self.assertEqual(refused.exception.field, 'reported_at')

    def test_a_bound_key_is_refused_and_an_unbound_one_passes(self):
        with patch.object(pull, 'integration_key', return_value=SimpleNamespace(bound_model='res.partner')), \
                self.assertRaises(IntegrationRefused):
            pull.refuse_bound_key()
        with patch.object(pull, 'integration_key', return_value=SimpleNamespace(bound_model=False)):
            pull.refuse_bound_key()
