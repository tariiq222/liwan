# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import struct
import zlib
from io import BytesIO
from unittest.mock import patch

import psycopg2
from PIL import Image

from odoo.exceptions import AccessError, LockError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.serializers.company_profile import dump_company_profile
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

VALID_VAT = '300000000000003'
PROFILE = {
    'legalName': 'شركة التأسيس المحدودة', 'taxNumber': VALID_VAT, 'commercialRegistration': '1010000000',
    'street': 'طريق الملك فهد', 'street2': 'العليا', 'city': 'الرياض', 'zip': '12211', 'phone': '+966110000000',
    'website': 'founding.example', 'email': 'info@founding.example',
}
LOGGER = 'odoo.addons.liwan_api.models.tenant_founding'
TEAM_PASSWORD = 'founding_team_pass_123'
USERS = '/api/v1/admin/users'


# The signature and header of an 8x8 PNG, without its pixels, and the chunk that ends a PNG.
PNG_HEADER_BYTES = 33
PNG_END = b'\x00\x00\x00\x00IEND\xaeB`\x82'


def upload(raw, content_type='image/png'):
    return {'contentType': content_type, 'dataBase64': base64.b64encode(raw).decode()}


def image(image_format='PNG'):
    stream = BytesIO()
    Image.effect_noise((8, 8), 90).convert('RGB').save(stream, format=image_format)
    return stream.getvalue()


def png_with(kind, data, *, after_pixels=True):
    """A valid 8x8 PNG with one more chunk, whose content is broken but whose checksum is right."""
    raw = image()
    chunk = struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    at = len(raw) - len(PNG_END) if after_pixels else PNG_HEADER_BYTES
    return raw[:at] + chunk + raw[at:]


def logo(image_format='PNG'):
    return upload(image(image_format), f'image/{image_format.lower()}')


@tagged('post_install', '-at_install', 'liwan')
class TestTenantFounding(LiwanApiCase):
    """What enrolment writes to the root company, and what a refused value costs: its own field and nothing else."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant = cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        cls.founding = cls.env['liwan.tenant.founding'].with_context(**{OPERATOR_CONTEXT: True})
        cls.company = cls.tenant.root_company_id
        cls.company.write({
            'name': 'التأسيس', 'country_id': cls.env.ref('base.sa').id, 'liwan_vat_registered': False,
            **dict.fromkeys(('vat', 'company_registry', 'street', 'street2', 'city', 'zip', 'phone', 'website', 'email', 'logo'), False),
        })
        cls.checked = cls.company._liwan_vat_number_is_checked()
        cls.has_legal_name = 'liwan_legal_name' in cls.company._fields
        # What this installation cannot take, whatever the values are.
        cls.unavailable = {
            *(() if cls.has_legal_name else ('legalName',)), *(() if cls.checked else ('vatRegistered',)),
        }

    def dump(self):
        self.env.invalidate_all()
        return dump_company_profile(self.company)

    def audits(self):
        return self.env['liwan.access.audit'].search_count([])

    def test_a_complete_founding_shows_on_the_company_profile(self):
        skipped = self.founding._liwan_apply_founding(PROFILE, logo())
        self.assertEqual(set(skipped), self.unavailable)
        profile = self.dump()
        self.assertEqual((profile['name'], profile['vat'], profile['company_registry']), ('التأسيس', VALID_VAT, '1010000000'))
        self.assertEqual(
            [profile['address'][key] for key in ('street', 'street2', 'city', 'zip')],
            [PROFILE[key] for key in ('street', 'street2', 'city', 'zip')],
        )
        self.assertEqual((profile['email'], profile['phone']), (PROFILE['email'], PROFILE['phone']))
        self.assertIn('founding.example', profile['website'])
        self.assertTrue(profile['logo_url'])
        self.assertEqual(profile['vat_registered'], self.checked)
        extensions = {item['name']: item['value'] for item in profile['extensions']}
        self.assertEqual(extensions.get('liwan_legal_name'), PROFILE['legalName'] if self.has_legal_name else None)

    def test_a_second_call_changes_nothing(self):
        first, picture = logo(), logo('JPEG')
        self.founding._liwan_apply_founding(PROFILE, first)
        before, audits = self.dump(), self.audits()
        self.env.cr.execute('SELECT write_date FROM res_partner WHERE id = %s', [self.company.partner_id.id])
        written = self.env.cr.fetchone()
        self.assertEqual(set(self.founding._liwan_apply_founding(PROFILE, first)), self.unavailable)
        # A logo the customer has by now is never replaced.
        self.assertEqual(self.founding._liwan_apply_founding({}, picture), [])
        self.assertEqual((self.dump(), self.audits()), (before, audits))
        self.env.flush_all()
        self.env.cr.execute('SELECT write_date FROM res_partner WHERE id = %s', [self.company.partner_id.id])
        self.assertEqual(self.env.cr.fetchone(), written)

    def test_nothing_given_changes_nothing(self):
        before, audits = self.dump(), self.audits()
        self.assertEqual(self.founding._liwan_apply_founding({}, None), [])
        self.assertEqual((self.dump(), self.audits()), (before, audits))

    def test_each_refused_value_is_named_and_the_others_are_written(self):
        for name, value in (
            ('email', 'not an address'), ('phone', '9' * 300), ('street', 12), ('street2', None), ('zip', '   '),
            ('commercialRegistration', 'a\x00b'), ('city', '\ud800'), ('website', ['x']),
        ):
            with self.subTest(name=name):
                self.company.write({'street': False, 'zip': False, 'city': False})
                skipped = self.founding._liwan_apply_founding({**PROFILE, name: value}, None)
                self.assertEqual(set(skipped), self.unavailable | {name})
                other = 'street' if name != 'street' else 'zip'
                self.assertEqual(self.dump()['address'][other], PROFILE[other])

    def test_a_tax_number_the_country_refuses_saves_no_number_and_no_registration(self):
        if not self.checked:
            self.skipTest('base_vat is not installed: no number format is checked')
        skipped = self.founding._liwan_apply_founding({'taxNumber': '123', 'city': 'جدة'}, None)
        self.assertEqual(skipped, ['taxNumber'])
        profile = self.dump()
        self.assertEqual((profile['vat'], profile['vat_registered'], profile['address']['city']), (None, False, 'جدة'))

    def test_a_text_that_stock_accepts_without_checking_it_is_no_tax_number(self):
        if not self.checked:
            self.skipTest('base_vat is not installed: no number format is checked')
        # ``/`` says there is no number, an EU prefix is taken unchecked and the last one is a real German number.
        for number in ('/', 'EU123', 'EU', 'eu300000000000003', 'DE123456788'):
            with self.subTest(number=number):
                self.assertEqual(self.founding._liwan_apply_founding({'taxNumber': number, 'city': 'جدة'}, None), ['taxNumber'])
                profile = self.dump()
                self.assertEqual((profile['vat'], profile['vat_registered'], profile['address']['city']), (None, False, 'جدة'))
        self.assertEqual(self.founding._liwan_apply_founding({'taxNumber': VALID_VAT}, None), [])
        self.assertTrue(self.dump()['vat_registered'])

    def test_without_a_number_check_the_number_is_saved_and_the_registration_is_not(self):
        with patch.object(type(self.company), '_liwan_vat_number_is_checked', lambda company: False):
            skipped = self.founding._liwan_apply_founding({'taxNumber': VALID_VAT}, None)
        self.assertEqual(skipped, ['vatRegistered'])
        profile = self.dump()
        self.assertEqual((profile['vat'], profile['vat_registered']), (VALID_VAT, False))

    def test_a_logo_that_is_no_readable_png_or_jpeg_is_skipped(self):
        for label, bad in (
            ('type', upload(image('PNG'), 'image/jpeg')), ('format', upload(image('GIF'))),
            ('no pixels', upload(image()[:PNG_HEADER_BYTES] + PNG_END)), ('signature only', upload(image()[:8])),
            ('text', upload(b'text')), ('not base64', {'contentType': 'image/png', 'dataBase64': '***'}),
        ):
            with self.subTest(logo=label):
                self.assertEqual(self.founding._liwan_apply_founding({'city': 'الرياض'}, bad), ['logo'])
        profile = self.dump()
        self.assertEqual((profile['logo_url'], profile['address']['city']), (None, 'الرياض'))
        self.assertEqual(self.founding._liwan_apply_founding({}, logo('JPEG')), [])
        self.assertTrue(self.dump()['logo_url'])

    def test_a_value_that_makes_stock_or_the_image_library_fail_costs_only_itself(self):
        wide = BytesIO()
        Image.new('RGB', (3000, 1), (0, 85, 255)).save(wide, format='PNG')
        for label, profile, picture, name in (
            ('website open bracket', {'website': 'http://[x'}, None, 'website'),
            ('website closed bracket', {'website': 'https://exa]mple.com'}, None, 'website'),
            ('website without a scheme', {'website': '//a]b'}, None, 'website'),
            ('eXIf', {}, png_with(b'eXIf', b'not exif at all'), 'logo'),
            ('eXIf before the pixels', {}, png_with(b'eXIf', b'not exif at all', after_pixels=False), 'logo'),
            ('gAMA', {}, png_with(b'gAMA', b'\x00'), 'logo'),
            ('cHRM', {}, png_with(b'cHRM', b'\x00\x00\x00'), 'logo'),
            ('tRNS', {}, png_with(b'tRNS', b'\x00'), 'logo'),
            ('iCCP', {}, png_with(b'iCCP', b''), 'logo'),
            ('one pixel high', {}, wide.getvalue(), 'logo'),
        ):
            with self.subTest(label=label), self.assertLogs(LOGGER, 'WARNING') as logs:
                self.company.write({'city': False})
                skipped = self.founding._liwan_apply_founding(
                    {**profile, 'city': 'الرياض'}, picture and upload(picture),
                )
                self.assertEqual(skipped, [name])
                founded = self.dump()
                self.assertEqual((founded['address']['city'], founded['website'], founded['logo_url']), ('الرياض', None, None))
                self.assertTrue(any(record.args[0] == name for record in logs.records))
                for value in profile.values():
                    self.assertNotIn(value, ''.join(logs.output))

    def refuse_writes(self, field, error):
        model = type(self.company)
        original = model.write

        def write(records, vals):
            if field in vals:
                raise error
            return original(records, vals)
        self.patch(model, 'write', write)

    def test_a_value_the_write_itself_refuses_costs_only_that_value(self):
        for error in (ValidationError('refused'), UserError('refused')):
            with self.subTest(error=type(error).__name__):
                self.company.write({'city': False})
                self.refuse_writes('street', error)
                self.assertEqual(set(self.founding._liwan_apply_founding(PROFILE, None)), self.unavailable | {'street'})
                address = self.dump()['address']
                self.assertEqual((address['street'], address['city']), (None, PROFILE['city']))

    def test_a_number_the_write_refuses_registers_nothing(self):
        self.refuse_writes('vat', ValidationError('refused'))
        skipped = self.founding._liwan_apply_founding({'taxNumber': VALID_VAT, 'city': 'الرياض'}, None)
        self.assertIn('taxNumber', skipped)
        profile = self.dump()
        self.assertEqual((profile['vat'], profile['vat_registered'], profile['address']['city']), (None, False, 'الرياض'))

    def test_any_other_failure_of_a_value_is_logged_by_name_and_kind_alone(self):
        self.refuse_writes('street', TypeError('طريق الملك فهد'))
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            self.assertEqual(set(self.founding._liwan_apply_founding(PROFILE, None)), self.unavailable | {'street'})
        self.assertIn('street refused (TypeError)', ''.join(logs.output))
        self.assertNotIn(PROFILE['street'], ''.join(logs.output))
        self.assertEqual(self.dump()['address']['city'], PROFILE['city'])

    def test_a_failure_that_is_not_the_values_stops_the_founding(self):
        for error in (
            AccessError('no right'), LockError('locked'), psycopg2.errors.SerializationFailure(),
            psycopg2.OperationalError('connection lost'), psycopg2.InterfaceError('cursor already closed'),
        ):
            with self.subTest(error=type(error).__name__), self.assertRaises(type(error)):
                self.refuse_writes('street', error)
                self.founding._liwan_apply_founding(PROFILE, None)

    def test_only_the_trusted_operator_founds_and_only_with_the_known_fields(self):
        admin = new_test_user(self.env, login='founding_admin', groups='liwan_core.group_customer_admin')
        for founding in (self.env['liwan.tenant.founding'], self.founding.with_user(admin)):
            with self.assertRaises(AccessError):
                founding._liwan_apply_founding({'city': 'الرياض'}, None)
        for name in ('name', 'country_id', 'group_ids', 'login', 'vatRegistered'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.founding._liwan_apply_founding({name: 'x'}, None)
        self.assertIsNone(self.dump()['address']['city'])


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestTeamAccountApi(LiwanApiCase):
    """The team account through the routes: listed and protected, closed to the customer, out of its export."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant = cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        cls.tenant.write({'support_access_enabled': True})
        cls.company = cls.tenant.root_company_id
        cls.account = cls.tenant._liwan_ensure_support_account('Vendor team', 'team@vendor.example')
        cls.service = cls.env['liwan.access.service']
        cls.admin = new_test_user(
            cls.env, login='team_api_admin', password=TEAM_PASSWORD, groups='base.group_user,base.group_system',
        )
        cls.service._liwan_replace_assignments(cls.admin, [
            {'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.company.id},
        ])

    def state(self):
        self.env.invalidate_all()
        account = self.account.with_context(active_test=False)
        return (
            account.name, account.login, account.email, account.active, account.liwan_read_only, account.group_ids.ids,
            account.company_ids.ids, account.liwan_access_version, account.liwan_access_assignment_ids.ids,
            self.env['liwan.account.token'].search_count([('user_id', '=', account.id)]),
        )

    def test_the_team_page_lists_it_as_protected_and_counts_no_seat(self):
        self.authenticate(self.admin.login, TEAM_PASSWORD)
        listed = {item['id']: item for item in self.api('GET', f'{USERS}?limit=100').json()['items']}
        self.assertIs(listed[self.account.id]['protected'], True)
        self.assertIs(listed[self.admin.id]['protected'], False)
        self.assertEqual(
            self.api('GET', f'{USERS}/seats').json()['used'], self.env['liwan.entitlement.service']._liwan_count_held_seats(),
        )

    def test_every_account_route_refuses_the_customers_administrator(self):
        self.authenticate(self.admin.login, TEAM_PASSWORD)
        role = {'role_id': self.env.ref('liwan_core.role_employee').id, 'scope': {'kind': 'company', 'id': self.company.id}}
        path, before = f'{USERS}/{self.account.id}', self.state()
        version = {'expected_version': self.service._liwan_user_version(self.account)}
        for method, url, body in (
            ('PATCH', f'{path}/access', {'assignments': [role], **version}),
            ('PATCH', f'{path}/seat', {'read_only': True, **version}),
            ('POST', f'{path}/reset-link', version), ('POST', f'{path}/second-step/reset', version),
            ('POST', f'{path}/disable', version), ('POST', f'{path}/reactivate', version),
            ('POST', f'{path}/invitation/resend', version), ('POST', f'{path}/invitation/cancel', version),
            ('PATCH', f'{path}/invitation', {'login': 'moved@example.com', **version}),
            ('PATCH', f'{path}/branches', {
                'branches': [], 'expected_version': self.service._liwan_user_branch_version(self.account),
            }),
            ('POST', USERS, {'name': 'Taken', 'login': self.account.login, 'assignments': [role]}),
            ('POST', '/api/v1/admin/memberships', {'login': self.account.login, 'assignments': []}),
            ('PATCH', f'/api/v1/admin/memberships/{self.account.id}', {'assignments': [], 'expected_version': 'x'}),
            ('DELETE', f'/api/v1/admin/memberships/{self.account.id}', None),
        ):
            with self.subTest(method=method, url=url):
                self.assertIn(self.api(method, url, body).status_code, (403, 404, 409))
                self.assertEqual(self.state(), before)

    def test_a_forgotten_password_request_issues_nothing(self):
        before = self.state()
        response = self.api('POST', '/api/v1/public/account/password/forgot', {'email': self.account.login})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.state(), before)

    def test_the_tenant_export_hides_it(self):
        datasets = {item['key']: item for item in self.env['liwan.tenant.export.hooks']._liwan_export_datasets()}
        for key, column in (('users', 'id'), ('role_assignments', 'user_id')):
            header = datasets[key]['header']
            rows, _last, _done = datasets[key]['rows'](0, 10_000)
            ids = [row[header.index(column)] for row in rows]
            self.assertNotIn(self.account.id, ids, key)
            self.assertIn(self.admin.id, ids, key)
