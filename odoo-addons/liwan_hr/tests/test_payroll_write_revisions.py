# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from unittest.mock import patch

from odoo.exceptions import LockError
from odoo.tests import tagged

from .payroll_common import PayrollCase

COMPENSATION = '/api/v1/hr/payroll/compensation'
EOS = '/api/v1/hr/payroll/eos'
IBAN = 'SA0380000000608010167519'
NEW_IBAN = 'SA4420000001234567891234'
DEPARTURE = date(2026, 11, 30)
LATER_DEPARTURE = date(2026, 12, 31)
PAY = {
    'basic_wage': 10000, 'housing_allowance': 2500, 'transport_allowance': 1000, 'other_allowance': 0,
    'iban': IBAN, 'bank_id': None, 'gosi_number': None, 'gosi_registration_date': '2024-01-01',
    'relationship_type': 'employee', 'statutory_benefits_apply': True,
}
DRAFT = {'case': 'resignation', 'open_deductions': 0}


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollWriteRevisions(PayrollCase):
    """Compensation and final settlements: a writer or an approver who read an older revision answers 409."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        manage = ['hr.payroll.read', 'hr.payroll.manage', 'hr.employees.read']
        cls.first = cls.payroll_user(cls, 'write_rev_first', manage)
        cls.second = cls.payroll_user(cls, 'write_rev_second', manage)
        cls.approver = cls.payroll_user(cls, 'write_rev_approver', ['hr.payroll.read', 'hr.payroll.approve', 'hr.employees.read'])
        cls.leaver = cls.make_employee(cls, 'Revision Leaver', start=date(2023, 12, 1))
        cls.pay = cls.set_compensation(cls, cls.leaver, 8000, 2000, 500, gosi_registration_date=date(2020, 1, 1))
        cls.leaver.write({'departure_date': DEPARTURE, 'departure_reason_id': cls.env.ref('hr.departure_resigned').id})
        cls.pay_path = f'{COMPENSATION}/{cls.leaver.id}'
        cls.eos_path = f'{EOS}/{cls.leaver.id}/settlement'
        cls.Settlement = cls.env['liwan.hr.payroll.eos.settlement']
        cls.Event = cls.env['liwan.hr.audit.event']

    def _as(self, user, method, path, body=None):
        self.authenticate(user.login, f'{user.login}_pass_123')
        return self.api(method, path, json=body)

    def assertRefused(self, res, status, code, field=None):
        self.assertEqual((res.status_code, res.json()['code']), (status, code), res.text)
        if field:
            self.assertEqual(res.json()['field'], field)

    def _events(self, action):
        return self.Event.search_count([('action', '=', action)])

    def _settlement(self):
        return self.Settlement.search([('employee_id', '=', self.leaver.id)])

    def _raced(self, record):
        """Patch the row lock so another request's committed change lands just before it is taken."""
        cls = type(record)
        original = cls.lock_for_update

        def lock(records, *args, **kwargs):
            self.env.cr.execute(f'UPDATE {record._table} SET revision = revision + 1 WHERE id = %s', [record.id])
            return original(records, *args, **kwargs)
        return patch.object(cls, 'lock_for_update', lock)

    # --- compensation ------------------------------------------------------------------------------

    def test_a_stale_compensation_form_writes_nothing(self):
        self.assertEqual(self._as(self.first, 'GET', self.pay_path).json()['revision'], 1)
        saved = self._as(self.first, 'PUT', self.pay_path, {**PAY, 'iban': NEW_IBAN, 'basic_wage': 12000, 'revision': 1})
        self.assertEqual((saved.status_code, saved.json()['revision']), (200, 2), saved.text)
        self.assertRefused(self._as(self.second, 'PUT', self.pay_path, {**PAY, 'revision': 1}), 409, 'conflict')
        kept = self._as(self.second, 'GET', self.pay_path).json()
        self.assertEqual((kept['basic_wage'], kept['iban'], kept['revision']), (12000.0, NEW_IBAN, 2))
        self.assertEqual(self._events('compensation_changed'), 1)

    def test_the_first_compensation_starts_at_0_and_the_next_save_uses_the_answer(self):
        newcomer = self.make_employee('Revision Newcomer')
        path = f'{COMPENSATION}/{newcomer.id}'
        created = self._as(self.first, 'PUT', path, {**PAY, 'revision': 0})
        self.assertEqual((created.status_code, created.json()['revision']), (200, 1), created.text)
        again = self._as(self.first, 'PUT', path, {**PAY, 'basic_wage': 11000, 'revision': created.json()['revision']})
        self.assertEqual((again.status_code, again.json()['revision'], again.json()['basic_wage']), (200, 2, 11000.0), again.text)
        self.assertRefused(self._as(self.second, 'PUT', path, {**PAY, 'revision': 0}), 409, 'conflict')
        unsaved = self.make_employee('Revision Unsaved')
        self.assertRefused(self._as(self.first, 'PUT', f'{COMPENSATION}/{unsaved.id}', {**PAY, 'revision': 1}), 409, 'conflict')
        self.assertFalse(self.env['liwan.hr.compensation'].search([('employee_id', '=', unsaved.id)]))

    def test_a_compensation_write_without_a_revision_is_invalid(self):
        for body in (PAY, {**PAY, 'revision': -1}, {**PAY, 'revision': True}, {**PAY, 'revision': '1'}, {**PAY, 'revision': None}):
            self.assertRefused(self._as(self.first, 'PUT', self.pay_path, body), 422, 'invalid', 'revision')
        self.assertEqual((self.pay.basic_wage, self._events('compensation_changed')), (8000, 0))

    def test_every_model_write_raises_the_compensation_revision(self):
        self.pay.basic_wage = 8100
        self.assertEqual(self.pay.revision, 2)
        self.pay.write({'relationship_type': 'consultant'})
        self.assertEqual((self.pay.revision, self.pay.statutory_benefits_apply), (3, False))
        other = self.set_compensation(self.make_employee('Revision Other'), 5000)
        (self.pay | other).write({'other_allowance': 100, 'revision': 1})
        self.assertEqual((self.pay.revision, other.revision), (4, 2))
        self.assertRefused(self._as(self.first, 'PUT', self.pay_path, {**PAY, 'revision': 1}), 409, 'conflict')

    def test_a_compensation_change_landing_before_the_lock_is_seen(self):
        with self._raced(self.pay):
            res = self._as(self.first, 'PUT', self.pay_path, {**PAY, 'revision': 1})
        self.assertRefused(res, 409, 'conflict')
        self.assertEqual((self.pay.basic_wage, self._events('compensation_changed')), (8000, 0))

    def test_a_row_another_request_holds_answers_409(self):
        self.assertEqual(self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 0}).status_code, 200)
        for record, user, method, path, body in (
            (self.pay, self.first, 'PUT', self.pay_path, {**PAY, 'revision': 1}),
            (self._settlement(), self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 1}),
            (self._settlement(), self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': 1}),
        ):
            with self.subTest(path=path, method=method), patch.object(type(record), 'lock_for_update', side_effect=LockError('busy')):
                self.assertRefused(self._as(user, method, path, body), 409, 'conflict')
        self.assertEqual((self.pay.basic_wage, self._settlement().state, self._settlement().revision), (8000, 'draft', 1))

    # --- final settlement --------------------------------------------------------------------------

    def test_a_stale_settlement_save_writes_nothing(self):
        saved = self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 0})
        self.assertEqual((saved.status_code, saved.json()['revision']), (200, 1), saved.text)
        again = self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'open_deductions': 300, 'revision': 1})
        self.assertEqual((again.status_code, again.json()['revision']), (200, 2), again.text)
        for revision in (0, 1):
            res = self._as(self.second, 'PUT', self.eos_path, {'case': 'termination', 'open_deductions': 900, 'revision': revision})
            self.assertRefused(res, 409, 'conflict')
        kept = self._as(self.second, 'GET', self.eos_path).json()
        self.assertEqual((kept['case'], kept['open_deductions'], kept['revision']), ('resignation', 300, 2))
        self.assertEqual(self._events('settlement_saved'), 2)

    def test_an_approver_does_not_confirm_a_draft_another_officer_changed(self):
        self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 0})
        opened = self._as(self.approver, 'GET', self.eos_path).json()
        changed = self._as(self.second, 'PUT', self.eos_path, {**DRAFT, 'open_deductions': 500, 'revision': 1}).json()
        self.assertNotEqual(changed['total'], opened['total'])
        res = self._as(self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': opened['revision']})
        self.assertRefused(res, 409, 'conflict')
        self.assertEqual((self._settlement().state, self._events('settlement_confirmed')), ('draft', 0))
        seen = self._as(self.approver, 'GET', self.eos_path).json()
        confirmed = self._as(self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': seen['revision']})
        self.assertEqual((confirmed.status_code, confirmed.json()['state'], confirmed.json()['revision']), (200, 'confirmed', 3), confirmed.text)
        self.assertRefused(self._as(self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': 3}), 403, 'transition_forbidden')
        self.assertRefused(self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 3}), 403, 'transition_forbidden')

    def test_a_settlement_change_landing_before_the_lock_is_not_confirmed(self):
        self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 0})
        with self._raced(self._settlement()):
            res = self._as(self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': 1})
        self.assertRefused(res, 409, 'conflict')
        self.assertEqual(self._settlement().state, 'draft')

    def test_settlement_writes_without_a_revision_are_invalid(self):
        self.assertRefused(self._as(self.first, 'PUT', self.eos_path, DRAFT), 422, 'invalid', 'revision')
        self.assertFalse(self._settlement())
        self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 0})
        for body in (None, {}, {'revision': 0}, {'revision': True}):
            self.assertRefused(self._as(self.approver, 'POST', f'{self.eos_path}/confirm', body), 422, 'invalid', 'revision')
        res = self._as(self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': 1, 'open_deductions': 0})
        self.assertRefused(res, 422, 'invalid', 'open_deductions')
        self.assertEqual(self._settlement().state, 'draft')

    def _new_draft_after_a_confirmed_one(self):
        """The first settlement is read at revision 1 and confirmed, the departure moves, and a new draft is saved."""
        first = self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 0}).json()
        confirmed = self._as(self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': first['revision']})
        self.assertEqual((confirmed.status_code, confirmed.json()['revision']), (200, 2), confirmed.text)
        self.leaver.departure_date = LATER_DEPARTURE
        self.assertEqual(self._as(self.first, 'GET', self.eos_path).json()['revision'], 0)
        new = self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'open_deductions': 700, 'revision': 0})
        self.assertEqual((new.status_code, new.json()['state'], new.json()['revision']), (200, 'draft', 3), new.text)
        self.assertNotEqual(new.json()['id'], first['id'])
        return first, new.json()

    def assertUntouched(self, first, new, events):
        old, draft = self.Settlement.browse([first['id'], new['id']])
        self.assertEqual((old.state, old.revision, old.open_deductions), ('confirmed', 2, 0))
        self.assertEqual(
            (draft.state, draft.revision, draft.case, draft.open_deductions, draft.departure_date),
            ('draft', 3, 'resignation', 700, LATER_DEPARTURE),
        )
        self.assertEqual((self._events('settlement_saved'), self._events('settlement_confirmed')), events)

    def test_a_confirmation_read_on_an_earlier_settlement_does_not_confirm_the_next_one(self):
        first, new = self._new_draft_after_a_confirmed_one()
        for revision in (first['revision'], 2):
            res = self._as(self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': revision})
            self.assertRefused(res, 409, 'conflict')
        self.assertUntouched(first, new, (2, 1))
        res = self._as(self.approver, 'POST', f'{self.eos_path}/confirm', {'revision': new['revision']})
        self.assertEqual((res.status_code, res.json()['id'], res.json()['state']), (200, new['id'], 'confirmed'), res.text)

    def test_a_save_read_on_an_earlier_settlement_does_not_overwrite_the_next_one(self):
        first, new = self._new_draft_after_a_confirmed_one()
        for revision in (0, first['revision'], 2):
            res = self._as(self.second, 'PUT', self.eos_path, {'case': 'termination', 'open_deductions': 900, 'revision': revision})
            self.assertRefused(res, 409, 'conflict')
        self.assertUntouched(first, new, (2, 1))
        res = self._as(self.second, 'PUT', self.eos_path, {**DRAFT, 'revision': new['revision']})
        self.assertEqual((res.status_code, res.json()['id'], res.json()['revision']), (200, new['id'], 4), res.text)

    def test_a_new_settlement_starts_above_one_the_caller_cannot_see(self):
        hidden = self.Settlement._liwan_save_draft(self.leaver, 'resignation', 0)
        hidden.write({'state': 'confirmed'})
        self.leaver.departure_date = LATER_DEPARTURE
        self.env.flush_all()
        elsewhere = self.env['res.company'].create({'name': 'Revision Elsewhere'})
        self.env.cr.execute('UPDATE liwan_hr_payroll_eos_settlement SET company_id = %s WHERE id = %s', [elsewhere.id, hidden.id])
        self.env.invalidate_all()
        self.assertFalse(self.Settlement.with_user(self.first).search([('employee_id', '=', self.leaver.id)]))
        res = self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 0})
        self.assertEqual((res.status_code, res.json()['revision']), (200, hidden.revision + 1), res.text)

    def test_a_first_settlement_is_refused_while_another_request_holds_the_departure(self):
        for model in ('hr.employee', 'hr.version'):
            with self.subTest(model=model), patch.object(type(self.env[model]), 'lock_for_update', side_effect=LockError('busy')):
                self.assertRefused(self._as(self.first, 'PUT', self.eos_path, {**DRAFT, 'revision': 0}), 409, 'conflict')
        self.assertFalse(self._settlement())
        self.assertEqual(self._events('settlement_saved'), 0)
