# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
from datetime import date, datetime, timedelta
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .common import LiwanApiCase
from odoo.addons.liwan_api.serializers.company_profile import (
    parse_company_profile_vals,
)
from odoo.addons.liwan_core.testing import skip_unless_vat_checked
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

PASSWORD = 'company_profile_pass_123'
ADMIN = 'company_profile_admin'
SETTINGS_MANAGER = 'company_profile_settings_manager'
SUPPORT = 'company_profile_support'
SYSTEM_ADMIN = 'company_profile_system_admin'
READER = 'company_profile_reader'
EMPLOYEE = 'company_profile_employee'
ROUTE = '/api/v1/admin/company'
VALID_VAT = '300000000000003'
OTHER_VAT = '310000000000003'
PROFILE_KEYS = {
    'id', 'name', 'logo_url', 'report_header', 'company_registry', 'vat_registered',
    'vat_registration_editable', 'is_root_company', 'vat', 'address', 'email', 'phone', 'website', 'currency',
    'completeness', 'extensions',
}
# The root company of the fixture's establishment, with a branch and a branch-only administrator.
BRANCH = 'company_profile_branch'
BRANCH_ADMIN = 'company_profile_branch_admin'
ADDRESS_KEYS = {'street', 'street2', 'city', 'zip', 'state', 'country'}
# A selection field of res.company stands in for what an application adds through the extension point.
EXTENSION_SPEC = {'name': 'font', 'section': 'identity', 'kind': 'selection'}


def image_base64(image_format='PNG', size=(1, 1)):
    stream = BytesIO()
    Image.new('RGB', size, (0, 85, 255)).save(stream, format=image_format)
    return base64.b64encode(stream.getvalue()).decode()


@tagged('post_install', '-at_install', 'liwan')
class TestCompanyProfile(LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.country = cls.env.ref('base.sa')
        cls.company.country_id = cls.country
        cls.state = cls.env['res.country.state'].search([('country_id', '=', cls.country.id)], limit=1)
        new_test_user(cls.env, login=ADMIN, password=PASSWORD, groups='liwan_core.group_customer_admin')
        new_test_user(cls.env, login=EMPLOYEE, password=PASSWORD, groups='liwan_core.group_employee')
        reader = new_test_user(cls.env, login=READER, password=PASSWORD, groups='liwan_core.group_employee')
        role = cls.env['liwan.access.role'].create({
            'key': 'company_profile_reader', 'name_ar': 'قارئ', 'name_en': 'Reader', 'type': 'custom',
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', '=', 'settings.company.read')]).ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(
            reader, [{'role_id': role.id, 'company_id': cls.company.id}],
        )
        # A custom role holds the company profile right but not the VAT one, which no custom role may hold.
        manager_role = cls.env['liwan.access.role'].create({
            'key': 'company_profile_settings_manager', 'name_ar': 'مدير إعدادات', 'name_en': 'Settings manager', 'type': 'custom',
            'company_id': cls.company.id,
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([
                ('key', 'in', ['settings.company.read', 'settings.company.manage']),
            ]).ids)],
        })
        manager = new_test_user(cls.env, login=SETTINGS_MANAGER, password=PASSWORD, groups='liwan_core.group_employee')
        system_admin = new_test_user(cls.env, login=SYSTEM_ADMIN, password=PASSWORD, groups='liwan_core.group_employee')
        service = cls.env['liwan.access.service']
        service._liwan_replace_assignments(manager, [{'role_id': manager_role.id, 'company_id': cls.company.id}])
        service._liwan_replace_assignments(system_admin, [{
            'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.company.id,
        }])
        new_test_user(
            cls.env, login=SUPPORT, password=PASSWORD, groups='liwan_core.group_employee,liwan_core.group_vendor_support',
        )
        cls.branch = cls.env['res.company'].create({'name': 'Profile branch', 'parent_id': cls.company.id})
        branch_admin = new_test_user(
            cls.env, login=BRANCH_ADMIN, password=PASSWORD, groups='liwan_core.group_employee',
            company_id=cls.branch.id, company_ids=[Command.set(cls.branch.ids)],
        )
        service._liwan_replace_assignments(branch_admin, [{
            'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.branch.id,
        }])
        cls.branch_admin = branch_admin

    def _patch(self, body):
        return self.api('PATCH', ROUTE, body)

    def test_the_capabilities_gate_every_route(self):
        for login, allowed in ((EMPLOYEE, ()), (READER, ('GET',)), (ADMIN, ('GET', 'PATCH', 'POST'))):
            self.authenticate(login, PASSWORD)
            for method, path, body in (
                ('GET', ROUTE, None), ('PATCH', ROUTE, {'city': 'Riyadh'}), ('POST', f'{ROUTE}/logo', {'data': image_base64()}),
            ):
                with self.subTest(login=login, method=method):
                    status = self.api(method, path, body).status_code
                    if method in allowed:
                        self.assertEqual(status, 200)
                    else:
                        self.assertEqual(status, 403)

    def test_get_returns_the_whitelisted_profile(self):
        self.company.write({'name': 'Erada', 'vat': VALID_VAT, 'country_id': self.country.id, 'street': 'King Fahd Road'})
        self.authenticate(ADMIN, PASSWORD)
        body = self.api('GET', ROUTE).json()
        self.assertEqual(set(body), PROFILE_KEYS)
        self.assertIs(body['vat_registration_editable'], True)
        self.assertEqual(set(body['address']), ADDRESS_KEYS)
        self.assertEqual((body['id'], body['name'], body['vat']), (self.company.id, 'Erada', VALID_VAT))
        self.assertEqual(body['address']['country'], {'id': self.country.id, 'name': self.country.name, 'code': 'SA'})
        self.assertEqual(set(body['currency']), {'id', 'name', 'symbol'})
        self.assertEqual(body['currency']['id'], self.company.currency_id.id)
        self.assertEqual([item['name'] for item in body['extensions']], [
            spec['name'] for spec in self.company._liwan_company_profile_extensions()
        ])
        self.assertIsNone(body['logo_url'])
        self.assertIsNone(body['phone'])

    def test_patch_writes_every_editable_field_and_returns_the_profile(self):
        self.company.country_id = self.country
        self.authenticate(ADMIN, PASSWORD)
        payload = {
            'name': 'Erada Co', 'report_header': 'Built to last', 'company_registry': '1010000000', 'vat': VALID_VAT,
            'street': 'King Fahd Road', 'street2': 'Al Olaya', 'city': 'Riyadh', 'zip': '12211',
            'state_id': self.state.id,
            'email': 'info@erada.example', 'phone': '+966110000000', 'website': 'https://erada.example',
        }
        response = self._patch(payload)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['name'], body['report_header'], body['vat']), ('Erada Co', 'Built to last', VALID_VAT))
        self.assertEqual(body['address']['state'], {'id': self.state.id, 'name': self.state.name})
        self.assertEqual((body['address']['street2'], body['email']), ('Al Olaya', 'info@erada.example'))
        self.assertEqual(self.api('GET', ROUTE).json(), body)
        self.env.invalidate_all()
        self.assertEqual((self.company.name, self.company.partner_id.name, self.company.vat), ('Erada Co', 'Erada Co', VALID_VAT))

    def test_a_declared_extension_is_returned_and_written_generically(self):
        self.authenticate(ADMIN, PASSWORD)
        options = [key for key, _label in self.company._fields['font']._description_selection(self.env)]
        other = next(key for key in options if key != self.company.font)
        with patch.object(
            type(self.env['res.company']), '_liwan_company_profile_extensions', return_value=[EXTENSION_SPEC],
        ):
            extension = self.api('GET', ROUTE).json()['extensions'][0]
            self.assertEqual({key: extension[key] for key in ('name', 'section', 'kind')}, EXTENSION_SPEC)
            self.assertEqual([option['value'] for option in extension['options']], options)
            self.assertTrue(extension['label'])
            self.assertEqual(self._patch({'font': other}).json()['extensions'][0]['value'], other)
            for bad in ('not-a-font', ['x'], {'a': 1}, 3):
                response = self._patch({'font': bad})
                self.assertEqual((response.status_code, response.json()['field']), (422, 'font'), bad)
        self.env.invalidate_all()
        self.assertEqual(self.company.font, other)
        # An empty string clears like null.
        with patch.object(
            type(self.env['res.company']), '_liwan_company_profile_extensions', return_value=[EXTENSION_SPEC],
        ):
            self.assertEqual(parse_company_profile_vals({'font': ''}, self.company), {'font': False})
            self.assertEqual(parse_company_profile_vals({'font': None}, self.company), {'font': False})

    def test_null_and_blank_clear_an_optional_field_but_not_the_name(self):
        self.company.write({'phone': '123', 'website': 'https://x.example'})
        self.authenticate(ADMIN, PASSWORD)
        body = self._patch({'phone': None, 'website': '  '}).json()
        self.assertEqual((body['phone'], body['website']), (None, None))
        response = self._patch({'name': ' '})
        self.assertEqual((response.status_code, response.json()['field']), (422, 'name'))

    def test_invalid_bodies_are_422_and_change_nothing(self):
        other_state = self.env['res.country.state'].search([('country_id', '!=', self.country.id)], limit=1)
        self.company.write({'country_id': self.country.id, 'city': 'Before'})
        self.authenticate(ADMIN, PASSWORD)
        before = self.api('GET', ROUTE).json()
        for body, code, field in (
            ({}, 'invalid', None),
            ({'currency': 'USD'}, 'invalid', 'currency'),
            ({'logo': image_base64()}, 'invalid', 'logo'),
            ({'completeness': 1}, 'invalid', 'completeness'),
            ({'city': 'After', 'vat': 12}, 'invalid', 'vat'),
            ({'city': 'After', 'email': 'nope'}, 'invalid', 'email'),
            ({'city': 'After', 'phone': 'x' * 300}, 'invalid', 'phone'),
            ({'city': 'After', 'country_id': self.country.id}, 'invalid', 'country_id'),
            ({'country_id': None}, 'invalid', 'country_id'),
            ({'city': 'After', 'state_id': 999999999}, 'invalid', 'state_id'),
            ({'city': 'After', 'state_id': other_state.id}, 'invalid', 'state_id'),
            ({'city': 'After', 'undeclared_extension': 'x'}, 'invalid', 'undeclared_extension'),
        ):
            with self.subTest(body=body):
                response = self._patch(body)
                self.assertEqual((response.status_code, response.json()['code']), (422, code), response.text)
                if field:
                    self.assertEqual(response.json()['field'], field)
        self.assertEqual(self.api('GET', ROUTE).json(), before)

    def test_the_country_is_read_only_and_the_state_must_belong_to_it(self):
        self.company.write({'country_id': self.country.id, 'state_id': False})
        self.authenticate(ADMIN, PASSWORD)
        other_country = self.env['res.country.state'].search([('country_id', '!=', self.country.id)], limit=1).country_id
        response = self._patch({'country_id': other_country.id})
        self.assertEqual((response.status_code, response.json()['field']), (422, 'country_id'))
        self.assertEqual(self._patch({'state_id': self.state.id}).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(self.company.country_id, self.country)

    def test_the_logo_upload_sets_the_logo_and_counts_toward_completeness(self):
        self.authenticate(ADMIN, PASSWORD)
        before = self.api('GET', ROUTE).json()
        response = self.api('POST', f'{ROUTE}/logo', {'data': image_base64('PNG', (8, 8))})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertRegex(body['logo_url'], rf'^/web/binary/company_logo\?company={self.company.id}&v=.+$')
        self.assertEqual(body['completeness']['done'], before['completeness']['done'] + 1)
        self.assertEqual(self.api('POST', f'{ROUTE}/logo', {'data': image_base64('JPEG', (8, 8))}).status_code, 200)

    def test_the_logo_upload_refuses_bad_data(self):
        self.authenticate(ADMIN, PASSWORD)
        too_big = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'0' * (2 * 1024 * 1024)).decode()
        for body in (
            {}, {'data': ''}, {'data': 12}, {'data': '***not base64***'},
            {'data': base64.b64encode(b'plain text').decode()},
            {'data': image_base64('GIF')}, {'data': too_big}, {'data': image_base64(), 'name': 'logo.png'},
        ):
            with self.subTest(body=str(body)[:40]):
                response = self.api('POST', f'{ROUTE}/logo', body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertIsNone(self.api('GET', ROUTE).json()['logo_url'])

    def test_the_completeness_counts_the_filled_profile_fields(self):
        self.company.write({
            'company_registry': False, 'vat': False, 'street': False, 'city': False, 'zip': False,
            'email': False, 'phone': False, 'country_id': self.country.id,
        })
        self.authenticate(ADMIN, PASSWORD)
        empty = self.api('GET', ROUTE).json()['completeness']
        self.assertEqual(empty['done'], 2)
        full = self._patch({
            'company_registry': '1', 'vat': VALID_VAT, 'street': 's', 'city': 'c', 'zip': '12345',
            'email': 'a@b.co', 'phone': '1',
        }).json()['completeness']
        self.assertEqual((full['done'], full['total']), (empty['total'] - 1, empty['total']))

    def test_a_contact_under_the_company_partner_does_not_block_a_vat_change(self):
        self.company.country_id = self.country
        self.env['res.partner'].create({'name': 'Accountant', 'parent_id': self.company.partner_id.id})
        self.authenticate(ADMIN, PASSWORD)
        response = self._patch({'company_registry': '1010000001', 'vat': VALID_VAT})
        self.assertEqual(response.status_code, 200, response.text)

    def test_the_profile_write_goes_through_the_whole_write_chain(self):
        company_model = type(self.env['res.company'])
        original = company_model.write
        written = []

        def spy(records, vals):
            written.append(set(vals))
            return original(records, vals)

        self.authenticate(ADMIN, PASSWORD)
        with patch.object(company_model, 'write', spy):
            self.assertEqual(self._patch({'city': 'Riyadh'}).status_code, 200)
        self.assertEqual(written, [{'city'}])

    def test_the_address_lookup_lists_the_states_of_a_country(self):
        self.authenticate(READER, PASSWORD)
        states = self.api('GET', f'{ROUTE}/countries/{self.country.id}/states').json()
        self.assertIn(self.state.id, [state['id'] for state in states['items']])
        self.assertEqual(set(states['items'][0]), {'id', 'name', 'code'})
        self.assertEqual(self.api('GET', f'{ROUTE}/countries/999999999/states').status_code, 404)
        self.authenticate(EMPLOYEE, PASSWORD)
        self.assertEqual(self.api('GET', f'{ROUTE}/countries/{self.country.id}/states').status_code, 403)
        self.authenticate(READER, PASSWORD)
        # The company country is fixed at provisioning, so there is no country list for the profile.
        self.assertEqual(self.api('GET', f'{ROUTE}/countries').status_code, 404)

    def test_the_orm_still_refuses_profile_writes_outside_the_protected_helper(self):
        admin = self.env['res.users'].search([('login', '=', ADMIN)])
        company = self.company.with_user(admin)
        for vals in ({'name': 'Direct'}, {'vat': VALID_VAT}, {'logo': image_base64()}, {'city': 'Direct'}):
            with self.assertRaises(AccessError), self.cr.savepoint():
                company.write(vals)
        with self.assertRaises(AccessError), self.cr.savepoint():
            company.partner_id.write({'name': 'Direct', 'vat': VALID_VAT})

    def test_the_helper_acts_on_the_current_company_only_and_on_whitelisted_fields(self):
        admin = self.env['res.users'].search([('login', '=', ADMIN)])
        sibling = self.env['res.company'].create({'name': 'Profile Sibling'})
        with self.assertRaises(AccessError):
            sibling.with_user(admin)._liwan_write_company_profile({'city': 'Elsewhere'})
        for vals in ({}, {'currency_id': 1}, {'primary_color': '#123456'}, {'city': 'Riyadh', 'parent_id': sibling.id}):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                self.company.with_user(admin)._liwan_write_company_profile(vals)
        employee = self.env['res.users'].search([('login', '=', EMPLOYEE)])
        with self.assertRaises(AccessError):
            self.company.with_user(employee)._liwan_write_company_profile({'city': 'Riyadh'})
        self.assertNotEqual(self.company.city, 'Riyadh')

    def test_vat_registration_is_read_and_written_through_the_profile(self):
        skip_unless_vat_checked(self)
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(ADMIN, PASSWORD)
        self.assertFalse(self.api('GET', ROUTE).json()['vat_registered'])
        response = self._patch({'vat': VALID_VAT, 'vat_registered': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()['vat_registered'], response.json()['vat']), (True, VALID_VAT))
        self.assertEqual(self.api('GET', ROUTE).json()['vat_registered'], True)
        self.env.invalidate_all()
        self.assertTrue(self.company._liwan_vat_registered())
        self.assertFalse(self._patch({'vat_registered': False}).json()['vat_registered'])

    def test_registering_without_a_valid_vat_number_is_a_422_and_changes_nothing(self):
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(ADMIN, PASSWORD)
        for body in ({'vat_registered': True}, {'vat': '', 'vat_registered': True}):
            with self.subTest(body=body):
                response = self._patch(body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_vat'), response.text)
                self.assertEqual(response.json()['field'], 'vat')
        self.assertFalse(self.api('GET', ROUTE).json()['vat_registered'])
        self.env.invalidate_all()
        self.assertFalse(self.company._liwan_vat_registered())

    def test_registering_with_a_number_the_country_check_rejects_is_a_422_and_changes_nothing(self):
        skip_unless_vat_checked(self)
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(ADMIN, PASSWORD)
        response = self._patch({'vat': 'not-a-vat', 'vat_registered': True})
        self.assertEqual((response.status_code, response.json()['code'], response.json()['field']), (422, 'invalid_vat', 'vat'))
        self.assertFalse(self.api('GET', ROUTE).json()['vat_registered'])
        self.env.invalidate_all()
        self.assertFalse(self.company._liwan_vat_registered())

    def test_saving_a_number_the_country_check_rejects_is_a_422_and_changes_nothing(self):
        skip_unless_vat_checked(self)
        self.company.write({'country_id': self.country.id, 'city': 'Before', 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(ADMIN, PASSWORD)
        response = self._patch({'city': 'After', 'vat': 'not-a-vat'})
        self.assertEqual((response.status_code, response.json()['code'], response.json()['field']), (422, 'invalid_vat', 'vat'))
        self.env.invalidate_all()
        self.assertEqual((self.company.city, self.company.vat), ('Before', False))

    def test_a_saved_number_the_check_refuses_is_resent_but_never_registered(self):
        skip_unless_vat_checked(self)
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.env.flush_all()
        self.env.cr.execute('UPDATE res_partner SET vat = %s WHERE id IN %s', [
            '12345', tuple((self.company | self.branch).partner_id.ids),
        ])
        self.env.invalidate_all()
        for login in (SYSTEM_ADMIN, BRANCH_ADMIN):
            with self.subTest(login=login):
                self.authenticate(login, PASSWORD)
                response = self._patch({'city': login, 'vat': '12345'})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual((response.json()['address']['city'], response.json()['vat']), (login, '12345'))
        self.authenticate(SYSTEM_ADMIN, PASSWORD)
        response = self._patch({'vat': '12345', 'vat_registered': True})
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_vat'), response.text)
        self.env.invalidate_all()
        self.assertFalse(self.company.liwan_vat_registered)

    def test_registering_where_no_number_check_exists_is_refused_rather_than_accepting_any_text(self):
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(ADMIN, PASSWORD)
        with patch.object(type(self.env['res.company']), '_liwan_vat_number_is_checked', return_value=False):
            for body in ({'vat': VALID_VAT, 'vat_registered': True}, {'vat': 'any text', 'vat_registered': True}):
                with self.subTest(body=body):
                    response = self._patch(body)
                    self.assertEqual(
                        (response.status_code, response.json()['code'], response.json()['field']),
                        (422, 'vat_check_unavailable', 'vat'), response.text,
                    )
            # A number only saved, for a company that stays unregistered, is not relied on.
            self.assertEqual(self._patch({'vat': VALID_VAT}).status_code, 200)
            # Nor is an edit of a company already registered.
            self.company.write({'liwan_vat_registered': True})
            self.assertEqual(self._patch({'city': 'Jeddah'}).status_code, 200)
        self.env.invalidate_all()
        self.assertTrue(self.company.liwan_vat_registered)

    def test_clearing_the_vat_number_of_a_registered_company_is_a_422_on_the_vat_field(self):
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': True})
        self.authenticate(ADMIN, PASSWORD)
        for body in ({'vat': ''}, {'vat': None}):
            with self.subTest(body=body):
                response = self._patch(body)
                self.assertEqual((response.status_code, response.json()['code'], response.json()['field']), (422, 'invalid_vat', 'vat'))
        self.env.invalidate_all()
        self.assertEqual((self.company.liwan_vat_registered, self.company.vat), (True, VALID_VAT))

    def test_clearing_the_number_while_deregistering_in_one_request_is_allowed(self):
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': True})
        self.authenticate(ADMIN, PASSWORD)
        response = self._patch({'vat': '', 'vat_registered': False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()['vat_registered'], response.json()['vat']), (False, None))

    def test_a_custom_role_with_the_company_profile_right_cannot_change_the_vat_registration(self):
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': False})
        self.authenticate(SETTINGS_MANAGER, PASSWORD)
        for body in ({'vat_registered': True}, {'vat': VALID_VAT, 'vat_registered': True}):
            with self.subTest(body=body):
                response = self._patch(body)
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        self.env.invalidate_all()
        self.assertFalse(self.company.liwan_vat_registered)
        self.company.write({'liwan_vat_registered': True})
        self.authenticate(SETTINGS_MANAGER, PASSWORD)
        response = self._patch({'vat_registered': False})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        self.env.invalidate_all()
        self.assertTrue(self.company.liwan_vat_registered)

    def test_a_company_editor_without_the_vat_right_cannot_change_the_number(self):
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': True, 'city': 'Before'})
        for login in (SUPPORT, SETTINGS_MANAGER):
            self.authenticate(login, PASSWORD)
            self.assertIs(self.api('GET', ROUTE).json()['vat_registration_editable'], False)
            # The refusal comes before the number is checked, so an invalid one is refused for the same reason.
            for vat in (OTHER_VAT, '12345', '', None):
                with self.subTest(login=login, vat=vat):
                    response = self._patch({'city': 'Refused', 'vat': vat})
                    self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
            self.env.invalidate_all()
            self.assertEqual((self.company.city, self.company.vat, self.branch.vat), ('Before', VALID_VAT, VALID_VAT))

    def test_the_same_editor_resends_the_number_with_another_field(self):
        for vat, sent in ((VALID_VAT, VALID_VAT), (False, None), (False, '')):
            self.company.write({'country_id': self.country.id, 'vat': vat, 'liwan_vat_registered': False})
            for login in (SUPPORT, SETTINGS_MANAGER):
                with self.subTest(login=login, sent=sent):
                    self.authenticate(login, PASSWORD)
                    response = self._patch({'city': login, 'vat': sent})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual((response.json()['address']['city'], response.json()['vat']), (login, vat or None))

    def test_the_same_editor_cannot_give_the_first_number(self):
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(SETTINGS_MANAGER, PASSWORD)
        response = self._patch({'vat': VALID_VAT})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        self.env.invalidate_all()
        self.assertFalse(self.company.vat)

    def test_a_holder_of_the_vat_right_changes_the_number_and_the_branches_follow(self):
        skip_unless_vat_checked(self)
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': True})
        self.authenticate(SYSTEM_ADMIN, PASSWORD)
        response = self._patch({'vat': OTHER_VAT})
        self.assertEqual((response.status_code, response.json()['vat']), (200, OTHER_VAT), response.text)
        self.env.invalidate_all()
        self.assertEqual((self.company.vat, self.branch.vat, self.branch.partner_id.vat), (OTHER_VAT,) * 3)

    def test_the_refusal_comes_before_any_validation_of_the_request(self):
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(SETTINGS_MANAGER, PASSWORD)
        response = self._patch({'vat_registered': True})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)

    def test_the_same_custom_role_still_edits_the_rest_of_the_profile_and_may_resend_the_flag_it_already_has(self):
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': True})
        self.authenticate(SETTINGS_MANAGER, PASSWORD)
        response = self._patch({'city': 'Jeddah', 'vat_registered': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['address']['city'], 'Jeddah')

    def test_the_system_administrator_role_changes_the_vat_registration(self):
        skip_unless_vat_checked(self)
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(SYSTEM_ADMIN, PASSWORD)
        response = self._patch({'vat': VALID_VAT, 'vat_registered': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['vat_registered'])
        self.assertFalse(self._patch({'vat_registered': False}).json()['vat_registered'])

    def test_registering_with_the_saved_valid_number_needs_no_resend(self):
        skip_unless_vat_checked(self)
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': False})
        self.authenticate(ADMIN, PASSWORD)
        self.assertEqual(self._patch({'vat_registered': True}).status_code, 200)
        self.env.invalidate_all()
        self.assertTrue(self.company._liwan_vat_registered())

    def test_the_vat_number_is_required_as_a_boolean_and_the_registration_is_not_an_extension(self):
        self.authenticate(ADMIN, PASSWORD)
        for body in ({'vat_registered': 'yes'}, {'vat_registered': 1}, {'vat_registered': None}):
            with self.subTest(body=body):
                response = self._patch(body)
                self.assertEqual((response.status_code, response.json()['field']), (422, 'vat_registered'))

    def switch(self, company):
        response = self.api('POST', '/api/v1/me/company', {'company_id': company.id})
        self.assertEqual(response.status_code, 200, response.text)

    def test_a_branch_session_reads_the_establishment_value_and_cannot_change_it_there(self):
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': True})
        self.authenticate(BRANCH_ADMIN, PASSWORD)
        self.switch(self.branch)
        body = self.api('GET', ROUTE).json()
        self.assertEqual((body['id'], body['vat_registered'], body['vat_registration_editable']),
                         (self.branch.id, True, False))
        self.assertIs(body['is_root_company'], False)
        response = self._patch({'vat_registered': False})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'vat_registration_is_set_on_the_root'), response.text)
        self.env.invalidate_all()
        self.assertTrue(self.company.liwan_vat_registered)
        self.assertTrue(self.branch._liwan_vat_registered())
        # The rest of the profile stays open, and so does resending the value the establishment already has.
        response = self._patch({'city': 'Jeddah', 'vat_registered': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertEqual(self.branch.city, 'Jeddah')
        self.assertFalse(self.branch.liwan_vat_registered, 'the branch row never stores the decision')

    def test_a_branch_session_shows_the_number_and_country_of_its_root_and_cannot_change_them(self):
        self.company.write({'country_id': self.country.id, 'vat': VALID_VAT, 'liwan_vat_registered': True})
        self.authenticate(BRANCH_ADMIN, PASSWORD)
        self.switch(self.branch)
        body = self.api('GET', ROUTE).json()
        self.assertEqual((body['vat'], body['address']['country']['id']), (VALID_VAT, self.country.id))
        # The refusal comes before the number is checked, so an invalid one is refused for the same reason.
        for vat in (OTHER_VAT, '12345', None):
            with self.subTest(vat=vat):
                response = self._patch({'city': 'Riyadh', 'vat': vat})
                self.assertEqual(
                    (response.status_code, response.json()['code'], response.json()['field']),
                    (403, 'vat_is_set_on_the_root', 'vat'), response.text,
                )
        response = self._patch({'country_id': self.env.ref('base.ae').id})
        self.assertEqual((response.status_code, response.json()['field']), (422, 'country_id'), response.text)
        response = self._patch({'city': 'Jeddah', 'vat': VALID_VAT})
        self.assertEqual((response.status_code, response.json()['vat']), (200, VALID_VAT), response.text)
        self.env.invalidate_all()
        self.assertEqual((self.company.vat, self.branch.vat, self.branch.city), (VALID_VAT, VALID_VAT, 'Jeddah'))

    def test_the_root_saves_its_number_with_an_active_and_an_archived_branch(self):
        archived = self.env['res.company'].create({'name': 'Profile archived branch', 'parent_id': self.company.id})
        self.env.flush_all()
        archived.active = False
        self.env.flush_all()
        self.authenticate(SYSTEM_ADMIN, PASSWORD)
        response = self._patch({'vat': VALID_VAT})
        self.assertEqual((response.status_code, response.json()['vat']), (200, VALID_VAT), response.text)
        self.env.invalidate_all()
        self.assertEqual((self.branch.vat, self.branch.partner_id.vat), (VALID_VAT, VALID_VAT))
        archived.active = True
        self.assertEqual((archived.vat, archived.partner_id.vat), (VALID_VAT, VALID_VAT))

    def _bind_branch(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile._liwan_initialize_legacy_policy(self.env['liwan.feature.registry']._liwan_installed_module_ids())
        self.env['liwan.tenant.branch'].create({
            'branch_uid': 'profile-branch', 'company_id': self.branch.id, 'operation_id': 'fixture',
        })
        return profile.with_context(**{OPERATOR_CONTEXT: True})

    def _assert_the_root_registers_with_its_first_number(self):
        """The first registration sends the number with it, and the read-only branch still follows its root."""
        skip_unless_vat_checked(self)
        self.company.write({'vat': False, 'liwan_vat_registered': False})
        self.authenticate(SYSTEM_ADMIN, PASSWORD)
        response = self._patch({'vat': VALID_VAT, 'vat_registered': True})
        self.assertEqual((response.status_code, response.json().get('vat')), (200, VALID_VAT), response.text)
        self.env.invalidate_all()
        self.assertEqual((self.branch.vat, self.branch.partner_id.vat), (VALID_VAT, VALID_VAT))
        self.assertTrue(self.branch._liwan_vat_registered())

    def test_the_root_registers_with_a_branch_read_only_by_the_limit(self):
        profile = self._bind_branch()
        profile.write({'features': {**profile.features, 'branches.extra_limit': 0}})
        self.assertTrue(self.branch.liwan_read_only)
        self._assert_the_root_registers_with_its_first_number()

    def test_the_root_registers_with_a_branch_read_only_by_the_end_of_the_trial(self):
        ends = datetime(2026, 11, 15, 12)
        service = type(self.env['liwan.entitlement.service'])
        profile = self._bind_branch()
        profile.write({'features': {**profile.features, 'branches.extra_limit': 1}})
        self.patch(service, '_liwan_trial_now', lambda _service: ends - timedelta(seconds=1))
        profile.write({
            'trial_ends_at': ends, 'post_trial_features': {**profile.features, 'branches.extra_limit': 0},
            'post_trial_modules': [], 'post_trial_digest': 'b' * 64, 'commercial_revision_id': 'profile-trial',
            'commercial_digest': 'a' * 64, 'commercial_valid_until_revision': 1,
        })
        self.patch(service, '_liwan_trial_now', lambda _service: ends)
        self.assertFalse(self.branch.liwan_read_only, 'the flag is not stored yet: the end of the trial alone decides')
        self._assert_the_root_registers_with_its_first_number()

    def test_an_unregistered_establishment_shows_a_branch_not_registered(self):
        self.company.write({'country_id': self.country.id, 'vat': False, 'liwan_vat_registered': False})
        self.authenticate(BRANCH_ADMIN, PASSWORD)
        self.switch(self.branch)
        body = self.api('GET', ROUTE).json()
        self.assertEqual((body['vat_registered'], body['vat_registration_editable']), (False, False))

    def test_the_only_root_session_with_the_vat_right_sees_it_editable(self):
        self.authenticate(ADMIN, PASSWORD)
        self.assertIs(self.api('GET', ROUTE).json()['vat_registration_editable'], True)
        self.authenticate(SETTINGS_MANAGER, PASSWORD)
        self.assertIs(self.api('GET', ROUTE).json()['vat_registration_editable'], False)

    def test_the_profile_says_whether_the_session_company_is_the_root(self):
        self.authenticate(ADMIN, PASSWORD)
        self.assertIs(self.api('GET', ROUTE).json()['is_root_company'], True)
        self.authenticate(BRANCH_ADMIN, PASSWORD)
        self.switch(self.branch)
        self.assertIs(self.api('GET', ROUTE).json()['is_root_company'], False)

    def _editable_as_admin(self):
        self.authenticate(ADMIN, PASSWORD)
        response = self.api('GET', ROUTE)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['vat_registration_editable']

    def test_a_read_only_seat_is_not_told_it_can_edit_the_registration(self):
        self.assertIs(self._editable_as_admin(), True)
        admin = self.env['res.users'].search([('login', '=', ADMIN)])
        self.env['liwan.entitlement.service'].sudo()._liwan_apply_flags(admin, {'liwan_read_only': True})
        self.assertIs(self._editable_as_admin(), False)

    def test_a_read_only_company_is_not_told_it_can_edit_the_registration(self):
        """The branch fence reads ``liwan_read_only`` of the session company, a flag of its tenant branch binding."""
        self.assertIs(self._editable_as_admin(), True)
        binding = self.env['liwan.tenant.branch'].sudo().create({
            'branch_uid': 'profile-read-only', 'company_id': self.company.id, 'operation_id': 'fixture',
        })
        self.env['liwan.entitlement.service'].sudo()._liwan_apply_flags(binding, {'read_only': True})
        self.assertTrue(self.company.liwan_read_only)
        self.assertIs(self._editable_as_admin(), False)

    def test_an_expired_tenant_is_not_told_it_can_edit_the_registration(self):
        """Expiry compares ``valid_until`` with the UTC day, so the clock is pinned and both sides of the boundary are checked."""
        self.assertIs(self._editable_as_admin(), True)
        service = type(self.env['liwan.entitlement.service'])
        utc_today = date(2026, 11, 15)
        self.env.cr.execute('UPDATE liwan_tenant_profile SET valid_until = %s', [utc_today])
        self.env.invalidate_all()
        with patch.object(service, '_liwan_utc_today', return_value=utc_today):
            self.assertIs(self._editable_as_admin(), True)
        with patch.object(service, '_liwan_utc_today', return_value=utc_today + timedelta(days=1)):
            self.assertIs(self._editable_as_admin(), False)
