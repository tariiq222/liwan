# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .payroll_common import PayrollCase

SETTINGS_KEYS = {
    'day_divisor', 'structure', 'unpaid_leave_types', 'annual_leave_type', 'unpaid_leave_service_rule',
    'absence_service_rule', 'revision',
}
RATE_KEYS = {
    'id', 'branch', 'nationality_class', 'date_from', 'employee_rate', 'employer_rate',
    'wage_min', 'wage_max', 'shared', 'revision',
}
GCC_RATE = {
    'branch': 'annuities', 'nationality_class': 'gcc', 'date_from': '2026-01-01',
    'employee_rate': 9, 'employer_rate': 9, 'wage_min': 1500, 'wage_max': 45000,
}


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollSettings(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.reader = cls.payroll_user(cls, 'set_reader', ['hr.payroll.read', 'hr.employees.read'])
        cls.manager = cls.payroll_user(cls, 'set_manager', ['hr.payroll.read', 'hr.payroll.manage', 'hr.employees.read'])
        cls.config = cls.payroll_user(cls, 'set_config', ['hr.payroll.read', 'hr.payroll.config', 'hr.employees.read'])

    def _login(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def test_settings_defaults_without_record(self):
        self.env['liwan.hr.payroll.settings'].search([]).unlink()
        self._login(self.reader)
        res = self.api('GET', '/api/v1/hr/payroll/settings')
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(set(body), SETTINGS_KEYS)
        self.assertEqual((body['day_divisor'], body['revision']), (30, 0))
        self.assertEqual(body['unpaid_leave_service_rule'], 'beyond_20_per_leave')
        self.assertEqual(body['absence_service_rule'], 'all_days')
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        self.assertIn(unpaid.id, [item['id'] for item in body['unpaid_leave_types']])
        self.assertEqual(body['annual_leave_type']['id'], self.env.ref('hr_holidays.leave_type_paid_time_off').id)
        self.assertFalse(self.env['liwan.hr.payroll.settings'].search_count([]))

    def test_the_structure_picker_lists_the_company_structures_only(self):
        other = self.env['res.company'].create({'name': 'Picker Other Co'})
        foreign = self.env['hr.payroll.structure'].search([('company_id', '=', other.id)], limit=1)
        own = self.env['hr.payroll.structure'].create({'name': 'Own extra', 'code': 'OWN', 'company_id': self.env.company.id})
        self._login(self.reader)
        listed = self.api('GET', '/api/v1/hr/payroll/structures')
        self.assertEqual(listed.status_code, 200, listed.text)
        body = listed.json()
        ids = {item['id'] for item in body['items']}
        self.assertIn(own.id, ids)
        self.assertIn(self.env.ref('liwan_hr.structure_saudi').id, ids)
        self.assertNotIn(foreign.id, ids)
        self.assertEqual(set(body['items'][0]), {'id', 'name', 'code'})
        self.assertEqual(body['total'], len(body['items']))
        self._login(self.config)
        revision = self.api('GET', '/api/v1/hr/payroll/settings').json()['revision']
        picked = self.api('PATCH', '/api/v1/hr/payroll/settings', json={'structure_id': own.id, 'revision': revision})
        self.assertEqual(picked.status_code, 200, picked.text)
        self.assertEqual(picked.json()['structure']['id'], own.id)
        refused = self.api('PATCH', '/api/v1/hr/payroll/settings', json={'structure_id': foreign.id, 'revision': picked.json()['revision']})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'structure_id'))

    def test_only_config_edits_settings_and_rates(self):
        path = '/api/v1/hr/payroll/settings'
        self._login(self.manager)
        self.assertEqual(self.api('PATCH', path, json={'day_divisor': 28, 'revision': 0}).status_code, 403)
        self.assertEqual(self.api('POST', '/api/v1/hr/payroll/gosi-rates', json=GCC_RATE).status_code, 403)
        self._login(self.config)
        revision = self.api('GET', path).json()['revision']
        res = self.api('PATCH', path, json={'day_divisor': 28, 'revision': revision})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(set(res.json()), SETTINGS_KEYS)
        self.assertEqual(res.json()['day_divisor'], 28)
        self.assertEqual(self.env['liwan.hr.payroll.settings'].search_count([('company_id', '=', self.env.company.id)]), 1)
        revision = res.json()['revision']
        res = self.api('PATCH', path, json={'day_divisor': 27, 'revision': revision})
        self.assertEqual((res.status_code, res.json()['field']), (422, 'day_divisor'))
        res = self.api('PATCH', path, json={'structure_id': 0, 'revision': revision})
        self.assertEqual((res.status_code, res.json()['field']), (422, 'structure_id'))

    def test_the_unpaid_leave_service_rule_reads_writes_each_mode_and_bumps_the_revision(self):
        path = '/api/v1/hr/payroll/settings'
        self._login(self.config)
        revision = self.api('GET', path).json()['revision']
        for rule in ('all_days', 'none', 'beyond_20_per_leave'):
            with self.subTest(rule=rule):
                res = self.api('PATCH', path, json={'unpaid_leave_service_rule': rule, 'revision': revision})
                self.assertEqual(res.status_code, 200, res.text)
                self.assertEqual(res.json()['unpaid_leave_service_rule'], rule)
                self.assertEqual(res.json()['revision'], revision + 1)
                self.assertEqual(self.api('GET', path).json()['unpaid_leave_service_rule'], rule)
                revision = res.json()['revision']
        # A save that leaves the rule alone keeps it.
        res = self.api('PATCH', path, json={'day_divisor': 29, 'revision': revision})
        self.assertEqual((res.status_code, res.json()['unpaid_leave_service_rule']), (200, 'beyond_20_per_leave'))

    def test_an_unknown_unpaid_leave_service_rule_is_refused_and_changes_nothing(self):
        path = '/api/v1/hr/payroll/settings'
        self._login(self.config)
        revision = self.api('GET', path).json()['revision']
        for bad in ('everything', '', None, 20, ['all_days']):
            with self.subTest(value=bad):
                res = self.api('PATCH', path, json={'unpaid_leave_service_rule': bad, 'revision': revision})
                self.assertEqual((res.status_code, res.json()['code'], res.json()['field']), (422, 'invalid', 'unpaid_leave_service_rule'))
        self.assertEqual(self.api('GET', path).json()['unpaid_leave_service_rule'], 'beyond_20_per_leave')
        self.assertEqual(self.api('GET', path).json()['revision'], revision)

    def test_the_absence_service_rule_reads_writes_each_mode_and_bumps_the_revision(self):
        path = '/api/v1/hr/payroll/settings'
        self._login(self.config)
        revision = self.api('GET', path).json()['revision']
        for rule in ('none', 'all_days'):
            with self.subTest(rule=rule):
                res = self.api('PATCH', path, json={'absence_service_rule': rule, 'revision': revision})
                self.assertEqual(res.status_code, 200, res.text)
                self.assertEqual((res.json()['absence_service_rule'], res.json()['revision']), (rule, revision + 1))
                self.assertEqual(self.api('GET', path).json()['absence_service_rule'], rule)
                revision = res.json()['revision']
        # The two rules are written independently: a save of one keeps the other.
        res = self.api('PATCH', path, json={'unpaid_leave_service_rule': 'none', 'revision': revision})
        self.assertEqual(
            (res.json()['unpaid_leave_service_rule'], res.json()['absence_service_rule']), ('none', 'all_days'),
        )

    def test_an_unknown_absence_service_rule_is_refused_and_changes_nothing(self):
        path = '/api/v1/hr/payroll/settings'
        self._login(self.config)
        revision = self.api('GET', path).json()['revision']
        # ``beyond_20_per_leave`` is a value of the other rule, not of this one.
        for bad in ('beyond_20_per_leave', 'everything', '', None, 1, ['none']):
            with self.subTest(value=bad):
                res = self.api('PATCH', path, json={'absence_service_rule': bad, 'revision': revision})
                self.assertEqual((res.status_code, res.json()['code'], res.json()['field']), (422, 'invalid', 'absence_service_rule'))
        self.assertEqual(self.api('GET', path).json()['absence_service_rule'], 'all_days')
        self.assertEqual(self.api('GET', path).json()['revision'], revision)

    def test_only_config_writes_the_absence_service_rule(self):
        path = '/api/v1/hr/payroll/settings'
        for user in (self.manager, self.reader):
            self._login(user)
            res = self.api('PATCH', path, json={'absence_service_rule': 'none', 'revision': 0})
            self.assertEqual((res.status_code, res.json()['code']), (403, 'forbidden'))
        self.assertEqual(self.api('GET', path).json()['absence_service_rule'], 'all_days')

    def test_only_config_writes_the_unpaid_leave_service_rule(self):
        path = '/api/v1/hr/payroll/settings'
        self._login(self.manager)
        res = self.api('PATCH', path, json={'unpaid_leave_service_rule': 'none', 'revision': 0})
        self.assertEqual((res.status_code, res.json()['code']), (403, 'forbidden'))
        self._login(self.reader)
        self.assertEqual(self.api('PATCH', path, json={'unpaid_leave_service_rule': 'none', 'revision': 0}).status_code, 403)
        self.assertEqual(self.api('GET', path).json()['unpaid_leave_service_rule'], 'beyond_20_per_leave')

    def test_gosi_rates_list_envelope_and_crud(self):
        base = '/api/v1/hr/payroll/gosi-rates'
        self._login(self.reader)
        res = self.api('GET', base)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(set(body), {'items', 'total'})
        self.assertEqual(body['total'], len(body['items']))
        self.assertTrue(body['items'] and all(set(item) == RATE_KEYS and item['shared'] for item in body['items']))
        self._login(self.config)
        res = self.api('POST', base, json=GCC_RATE)
        self.assertEqual(res.status_code, 201, res.text)
        created = res.json()
        self.assertEqual(set(created), RATE_KEYS)
        self.assertFalse(created['shared'])
        res = self.api('POST', base, json=GCC_RATE)
        self.assertEqual((res.status_code, res.json()['field']), (422, 'date_from'))
        self.assertEqual(created['revision'], 1)
        res = self.api('PATCH', f'{base}/{created["id"]}', json={'employer_rate': 10, 'revision': 1})
        self.assertEqual((res.status_code, res.json()['employer_rate'], res.json()['revision']), (200, 10.0, 2))
        res = self.api('PATCH', f'{base}/{created["id"]}', json={'wage_max': 100, 'revision': 2})
        self.assertEqual((res.status_code, res.json()['field']), (422, 'wage_max'))
        res = self.api('DELETE', f'{base}/{created["id"]}', json={'revision': 2})
        self.assertEqual(res.status_code, 204, res.text)
        self.assertEqual(self.api('DELETE', f'{base}/{created["id"]}', json={'revision': 2}).status_code, 404)

    def test_shared_gosi_rate_is_read_only(self):
        base = '/api/v1/hr/payroll/gosi-rates'
        shared = self.env['liwan.hr.gosi.rate'].search([('company_id', '=', False), ('branch', '=', 'annuities')], limit=1)
        before = (shared.employee_rate, shared.employer_rate)
        self._login(self.config)
        self.assertEqual(self.api('PATCH', f'{base}/{shared.id}', json={'employee_rate': 0, 'revision': shared.revision}).status_code, 403)
        self.assertEqual(self.api('DELETE', f'{base}/{shared.id}', json={'revision': shared.revision}).status_code, 403)
        shared.invalidate_recordset()
        self.assertTrue(shared.exists())
        self.assertEqual((shared.employee_rate, shared.employer_rate), before)
        self.assertEqual(self.env.user.env['liwan.hr.gosi.rate'].browse(shared.id).exists(), shared)

    def test_a_rate_of_another_company_is_not_found(self):
        other = self.env['res.company'].create({'name': 'Other GOSI Co'})
        foreign = self.env['liwan.hr.gosi.rate'].create({
            **{key: GCC_RATE[key] for key in ('branch', 'nationality_class', 'employee_rate', 'employer_rate', 'wage_min', 'wage_max')},
            'date_from': '2026-01-01', 'company_id': other.id,
        })
        base = '/api/v1/hr/payroll/gosi-rates'
        self._login(self.config)
        self.assertEqual(self.api('PATCH', f'{base}/{foreign.id}', json={'employer_rate': 1, 'revision': 1}).status_code, 404)
        self.assertEqual(self.api('DELETE', f'{base}/{foreign.id}', json={'revision': 1}).status_code, 404)
        self.assertTrue(foreign.exists())

    def test_the_orm_refuses_a_payroll_user_writing_a_shared_rate(self):
        shared = self.env['liwan.hr.gosi.rate'].search([('company_id', '=', False)], limit=1)
        with self.assertRaises(AccessError):
            shared.with_user(self.config).write({'employee_rate': 0})
        with self.assertRaises(AccessError):
            shared.with_user(self.config).unlink()

    def test_the_rate_and_profile_lists_are_scoped_to_the_current_company_and_the_shared_rows(self):
        base = '/api/v1/hr/payroll/gosi-rates'
        other = self.env['res.company'].create({'name': 'Lists Other Co'})
        foreign_rate = self.env['liwan.hr.gosi.rate'].create({
            **{key: GCC_RATE[key] for key in ('branch', 'nationality_class', 'employee_rate', 'employer_rate', 'wage_min', 'wage_max')},
            'date_from': '2026-01-01', 'company_id': other.id,
        })
        foreign_profile = self.env['liwan.hr.payroll.bank.profile'].create({
            'name': 'Other bank file', 'company_id': other.id,
        })
        self._login(self.reader)
        rates = self.api('GET', base)
        self.assertEqual(rates.status_code, 200, rates.text)
        rate_ids = {item['id'] for item in rates.json()['items']}
        self.assertNotIn(foreign_rate.id, rate_ids)
        self.assertTrue(all(item['shared'] for item in rates.json()['items']))
        profiles = self.api('GET', '/api/v1/hr/payroll/bank-profiles')
        self.assertEqual(profiles.status_code, 200, profiles.text)
        profile_ids = {item['id'] for item in profiles.json()['items']}
        self.assertNotIn(foreign_profile.id, profile_ids)
        self.assertTrue(profile_ids and all(item['shared'] for item in profiles.json()['items']))
        self._login(self.config)
        own = self.api('POST', base, json=GCC_RATE)
        self.assertEqual(own.status_code, 201, own.text)
        own_profile = self.api('POST', '/api/v1/hr/payroll/bank-profiles', json={
            'name': 'Own bank file', 'kind': 'bank', 'columns': [{'source': 'iban', 'label': 'IBAN'}],
        })
        self.assertEqual(own_profile.status_code, 201, own_profile.text)
        self.assertIn(own.json()['id'], {item['id'] for item in self.api('GET', base).json()['items']})
        self.assertIn(own_profile.json()['id'], {item['id'] for item in self.api('GET', '/api/v1/hr/payroll/bank-profiles').json()['items']})
