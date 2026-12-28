# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.liwan_platform.hooks import AccessTokenLogFilter, post_load
from odoo.addons.liwan_platform.secret_mask import mask_access_tokens

SECRETS = (
    # Every public path family that carries a secret in the request line: the requester's booking link, the payer's pay
    # link, the public catalog image (its token is a path segment), the WhatsApp handshake and a gateway callback.
    ('GET /book/42?access_token=0f8b6a1c-77aa-4c2e-9e1f-1a2b3c4d5e6f HTTP/1.1', '0f8b6a1c-77aa-4c2e-9e1f-1a2b3c4d5e6f'),
    ('GET /api/v1/public/appointments/bookings/42?access_token=book-token HTTP/1.1', 'book-token'),
    ('GET /pay/invoice/7?access_token=tok_en-1 HTTP/1.1', 'tok_en-1'),
    ('GET /pay/order/9/status?access_token=tok-order HTTP/1.1', 'tok-order'),
    ('GET /api/v1/public/payments/invoices/7?access_token=tok-api HTTP/1.1', 'tok-api'),
    ('GET /api/v1/public/payments/orders/9?foo=1&access_token=abc&bar=2 HTTP/1.1', 'abc'),
    ('GET /api/v1/public/appointments/bookings/42?ACCESS_TOKEN=UPPER HTTP/1.1', 'UPPER'),
    ('GET /api/v1/public/appointments/bookings/42?token=short HTTP/1.1', 'short'),
    ('GET /api/v1/public/inbox/catalog/images/9/abcdef0123 HTTP/1.1', 'abcdef0123'),
    ('GET /api/v1/inbox/hooks/whatsapp?hub.mode=subscribe&hub.verify_token=handshake&hub.challenge=1 HTTP/1.1', 'handshake'),
    ('GET /api/v1/public/payments/hooks/paymob/webhook?hmac=deadbeef HTTP/1.1', 'deadbeef'),
    ('GET /api/v1/public/payments/hooks/paymob/return?signature=sig-value HTTP/1.1', 'sig-value'),
    ('POST /api/v1/public/account/password/reset?token=reset-value HTTP/1.1', 'reset-value'),
    # The token is not the first parameter: the mask still sees it.
    ('GET /pay/invoice/7?lang=ar&access_token=later-value HTTP/1.1', 'later-value'),
)

# A payer's return relays every parameter Paymob sent back, and the card's own digits and the payer's details are among
# them (#543). The route's own parameters stay readable; the cardholder's values must not.
PAYER_RETURN_LINE = (
    'GET /api/v1/public/payments/hooks/paymob/return?order=987654&amount_cents=11500'
    '&source_data.pan=5123456789012345&source_data.type=card&billing_data[email]=nawaf.alqahtani@example.sa'
    '&billing_data[phone]=+966501234567&billing_data[first_name]=Nawaf&hmac=abc HTTP/1.1'
)
# The parameter names that carry payer data: each keeps its name in the log line and loses its value.
PAYER_PARAMETERS = (
    ('source_data.pan', '5123456789012345'),
    ('billing_data[email]', 'nawaf.alqahtani@example.sa'),
    ('billing_data[phone]', '+966501234567'),
    ('billing_data[first_name]', 'Nawaf'),
)
READABLE_PARAMETERS = ('order=987654', 'amount_cents=11500', 'source_data.type=card')


@tagged('post_install', '-at_install', 'liwan')
class TestAccessTokenLogMask(TransactionCase):
    """#543: a secret travels in the query string of every public route, and werkzeug writes the request line to its log."""

    def test_a_request_line_keeps_its_route_and_loses_the_token(self):
        line = 'GET /api/v1/public/appointments/bookings/42?access_token=0f8b6a1c-77aa-4c2e-9e1f-1a2b3c4d5e6f HTTP/1.1'
        masked = mask_access_tokens(line)
        self.assertNotIn('0f8b6a1c-77aa-4c2e-9e1f-1a2b3c4d5e6f', masked)
        self.assertIn('/api/v1/public/appointments/bookings/42', masked)
        self.assertIn('access_token=***', masked)
        self.assertIn('HTTP/1.1', masked)

    def test_every_public_path_family_and_parameter_is_masked(self):
        for line, secret in SECRETS:
            with self.subTest(line=line):
                masked = mask_access_tokens(line)
                self.assertNotIn(secret, masked)
                self.assertIn('***', masked)
                # The method, the route and the protocol survive, so the log stays usable.
                self.assertTrue(masked.startswith(line.split(' ')[0] + ' '))
                self.assertTrue(masked.endswith('HTTP/1.1'))

    def test_buy_landing_path_masks_every_nonempty_token_segment(self):
        for line, expected in (
            ('GET /pay/buy/a HTTP/1.1', 'GET /pay/buy/*** HTTP/1.1'),
            ('GET /pay/buy/opaque_token-123?lang=ar HTTP/1.1', 'GET /pay/buy/***?lang=ar HTTP/1.1'),
            ('GET /pay/buy/%ZZ!#receipt HTTP/1.1', 'GET /pay/buy/***#receipt HTTP/1.1'),
            ('GET /PAY/BUY/tiny HTTP/1.1', 'GET /PAY/BUY/*** HTTP/1.1'),
            ('landing="https://example.test/pay/buy/secret"', 'landing="https://example.test/pay/buy/***"'),
        ):
            with self.subTest(line=line):
                self.assertEqual(mask_access_tokens(line), expected)

    def test_buy_path_mask_preserves_other_routes_and_path_boundaries(self):
        for line in (
            'GET /pay/buy/ HTTP/1.1', 'GET /pay/order/a HTTP/1.1',
            'GET /pay/buying/a HTTP/1.1', 'GET /repay/buy/a HTTP/1.1',
            'GET /nested/pay/buy/a HTTP/1.1', 'GET /pay/buy HTTP/1.1',
        ):
            with self.subTest(line=line):
                self.assertEqual(mask_access_tokens(line), line)

    def test_a_line_without_a_token_is_unchanged(self):
        for line in (
            'GET /api/v1/appointments/bookings?state=confirmed HTTP/1.1',
            'GET /pay/invoice/7?lang=ar HTTP/1.1',
            'GET /api/v1/public/appointments/bookings/42 HTTP/1.1',
            'GET /api/v1/inbox/hooks/whatsapp?hub.mode=subscribe&hub.challenge=42 HTTP/1.1',
            # A lookalike parameter name is not a secret.
            'GET /api/v1/public/x?monkey=2&key2=3 HTTP/1.1',
        ):
            with self.subTest(line=line):
                self.assertEqual(mask_access_tokens(line), line)

    def test_the_payer_return_line_keeps_its_route_and_loses_the_payer_data(self):
        masked = mask_access_tokens(PAYER_RETURN_LINE)
        self.assertIn('/api/v1/public/payments/hooks/paymob/return', masked)
        for parameter in READABLE_PARAMETERS:
            self.assertIn(parameter, masked)
        for name, value in PAYER_PARAMETERS:
            self.assertNotIn(value, masked)
            self.assertIn(f'{name}=***', masked)
        self.assertIn('hmac=***', masked)
        self.assertTrue(masked.endswith('HTTP/1.1'))

    def test_a_parameter_that_merely_contains_a_payer_word_is_kept(self):
        """A name that contains 'pan', 'email' or 'phone' by accident is not payer data: the match is a whole segment."""
        line = (
            'GET /api/v1/public/payments/hooks/paymob/return?company=Layla&panorama=riyadh&emailbox=2&phonebook=3'
            '&span=1h&japan=2&microphone=4 HTTP/1.1'
        )
        self.assertEqual(mask_access_tokens(line), line)

    def test_a_payer_field_is_masked_in_any_namespace_and_with_any_separator(self):
        """The field segment counts in any namespace and with any separator: brackets, hyphen, dots, percent-encoded."""
        for line, name, value in (
            ('GET /r?source_data[pan]=5123456789012345 HTTP/1.1', 'source_data[pan]', '5123456789012345'),
            ('GET /r?billing-data[pan]=5123456789012345 HTTP/1.1', 'billing-data[pan]', '5123456789012345'),
            (
                'GET /r?order.billing_data[email]=nawaf.alqahtani@example.sa HTTP/1.1',
                'order.billing_data[email]', 'nawaf.alqahtani@example.sa',
            ),
            (
                'GET /r?order.billing_data.email=nawaf.alqahtani@example.sa HTTP/1.1',
                'order.billing_data.email', 'nawaf.alqahtani@example.sa',
            ),
            ('GET /r?billing_data%5Bfirst_name%5D=Nawaf HTTP/1.1', 'billing_data%5Bfirst_name%5D', 'Nawaf'),
        ):
            with self.subTest(line=line):
                masked = mask_access_tokens(line)
                self.assertIn(f'{name}=***', masked)
                self.assertNotIn(value, masked)
                self.assertTrue(masked.endswith('HTTP/1.1'))

    def test_the_payer_and_card_field_names_are_masked_wherever_they_appear(self):
        """A field the gateway names for the card or the payer carries payer data outside the billing-data namespace."""
        for name, value in (
            ('first_name', 'Nawaf'),
            ('last_name', 'Al-Qahtani'),
            ('phone_number', '%2B966501234567'),
            ('pan_number', '5123456789012345'),
            ('card_number', '5123456789012345'),
            ('expiry', '12%2F28'),
            ('cvv', '123'),
        ):
            with self.subTest(name=name):
                masked = mask_access_tokens(f'GET /r?{name}={value} HTTP/1.1')
                self.assertIn(f'{name}=***', masked)
                self.assertNotIn(value, masked)

    def test_a_name_without_a_separator_is_still_masked(self):
        """A technical suffix matches with any prefix, any casing and a trailing digit run, so main's coverage holds."""
        for name in (
            'accessToken', 'apiKey', 'apikey', 'verifyToken', 'mytoken', 'cardPan',
            'accesstoken', 'verifytoken', 'cardpan', 'clientsecret', 'webhookhmac', 'userpassword',
            'otpsecret', 'xsignature', 'token2', 'apikeyv2',
        ):
            with self.subTest(name=name):
                masked = mask_access_tokens(f'GET /r?{name}=SECRETVALUE HTTP/1.1')
                self.assertIn(f'{name}=***', masked)
                self.assertNotIn('SECRETVALUE', masked)

    def test_a_payer_namespace_dict_loses_every_value(self):
        """A payer namespace loses every value it carries: dict or list, quoted, a bare number, an apostrophe.

        The field names inside it are the gateway's to choose, so no name rule can cover them.
        """
        for text, name, value in (
            ("{'billing_data': {'street': '7712 King Fahd Road'}}", 'street', '7712 King Fahd Road'),
            ("{'source_data': {'type': 'card'}}", 'type', 'card'),
            ("{'billing%5Fdata': {'street': '7712 King Fahd Road'}}", 'street', '7712 King Fahd Road'),
            ("{'billing_data': {'last_name': \"O'Brien\"}}", 'last_name', "O'Brien"),
            ("{'billing_data': {'pan': 5123456789012345}}", 'pan', '5123456789012345'),
            ("{'billing_data': [{'street': 'A B'}]}", 'street', 'A B'),
        ):
            with self.subTest(text=text):
                masked = mask_access_tokens(text)
                self.assertNotIn(value, masked)
                self.assertIn(name, masked)
                self.assertIn('***', masked)

    def test_a_payer_namespace_keeps_its_printed_shape_at_any_depth(self):
        """Every value inside the region is masked at any depth, and the braces, brackets, commas and colons stay."""
        for text, expected in (
            ("{'billing_data': {'nested': {'pan': 'x'}}}", "{'billing_data': {'nested': {'pan': '***'}}}"),
            ("{'billing_data': ['a@b.sa', '+966501234567']}", "{'billing_data': ['***', '***']}"),
            ("{'billing_data': [1, 2]}", "{'billing_data': [***, ***]}"),
            ("{'billing_data': {'note': 'a { b'}}", "{'billing_data': {'note': '***'}}"),
        ):
            with self.subTest(text=text):
                self.assertEqual(mask_access_tokens(text), expected)

    def test_a_quoted_pair_is_masked_and_keeps_its_name(self):
        """`pprint` writes the payload dicts stock logs as ``'name': 'value'``; the pair is masked, the name stays."""
        for text, name, value in (
            ("{'source_data': {'pan': '5123456789012345'}}", 'pan', '5123456789012345'),
            (
                '{"billing_data": {"email": "nawaf.alqahtani@example.sa", "phone_number": "+966501234567"}}',
                'email', 'nawaf.alqahtani@example.sa',
            ),
            ("{'billing_data': {'first_name': 'Nawaf', 'amount_cents': 11500}}", 'first_name', 'Nawaf'),
        ):
            with self.subTest(text=text):
                masked = mask_access_tokens(text)
                self.assertNotIn(value, masked)
                self.assertIn(name, masked)
                self.assertIn('***', masked)

    def test_the_filter_masks_the_formatted_arguments_of_a_record(self):
        record = logging.LogRecord('werkzeug', logging.INFO, __file__, 1, '"%s" %s %s', (
            'GET /api/v1/public/appointments/bookings/9?access_token=secret-value HTTP/1.1', '200', '-',
        ), None)
        AccessTokenLogFilter().filter(record)
        self.assertNotIn('secret-value', record.getMessage())
        self.assertEqual(record.getMessage(), '"GET /api/v1/public/appointments/bookings/9?access_token=*** HTTP/1.1" 200 -')
        # The filter never drops a record.
        self.assertTrue(AccessTokenLogFilter().filter(record))

    def test_the_filter_masks_a_pay_link_and_a_gateway_hmac_too(self):
        for message, secret in (
            ('"GET /pay/invoice/7?access_token=pays-secret HTTP/1.1" 200 -', 'pays-secret'),
            ('"GET /api/v1/public/payments/hooks/paymob/webhook?hmac=hook-secret HTTP/1.1" 200 -', 'hook-secret'),
        ):
            with self.subTest(message=message):
                record = logging.LogRecord('werkzeug', logging.INFO, __file__, 1, message, None, None)
                AccessTokenLogFilter().filter(record)
                self.assertNotIn(secret, record.getMessage())

    def test_the_filter_is_installed_once_on_the_werkzeug_logger(self):
        filters = [item for item in logging.getLogger('werkzeug').filters if isinstance(item, AccessTokenLogFilter)]
        self.assertEqual(len(filters), 1)
        # A second install (an upgrade) does not stack a duplicate filter.
        post_load()
        filters = [item for item in logging.getLogger('werkzeug').filters if isinstance(item, AccessTokenLogFilter)]
        self.assertEqual(len(filters), 1)


@tagged('post_install', '-at_install', 'liwan')
class TestRequestLineLogsNoSecret(HttpCase):
    """#543 end to end: a request line reaches the werkzeug log masked, with no application installed beyond the platform."""

    def _logged(self, path):
        """The werkzeug lines written while ``path`` is requested, captured on the real logger."""
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        logger = logging.getLogger('werkzeug')
        handler = Capture()
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        self.url_open(path)
        return [line for line in records if path.split('?')[0] in line]

    def test_the_access_token_is_masked_and_other_parameters_are_kept(self):
        lines = self._logged('/liwan-log-mask-probe?lang=ar&access_token=probe-secret&page=2')
        self.assertTrue(lines)
        for line in lines:
            self.assertNotIn('probe-secret', line)
            self.assertIn('access_token=***', line)
            self.assertIn('lang=ar', line)
            self.assertIn('page=2', line)
