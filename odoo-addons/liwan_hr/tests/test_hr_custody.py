# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from .common import LiwanHrCase, set_hr_feature
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_hr.models.expense_constants import WRITE_CONTEXT, WRITE_TOKEN

CUSTODY = '/api/v1/hr/expenses/custody'
KEYS = {
    'id', 'name', 'employee', 'amount', 'purpose', 'state', 'issued_at', 'balance', 'currency', 'returns',
    'allowed_actions', 'finance', 'revision',
}


@tagged('post_install', '-at_install', 'liwan')
class TestHrCustody(LiwanHrCase):
    """Custody on the HR side: drafting, the limit, the on/off option, who reads what and how the balance is counted."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.holder = cls._user('cus_holder', ['liwan_core.role_employee'])
        cls.manager = cls._user('cus_manager', ['liwan_core.role_employee'])
        cls.colleague = cls._user('cus_colleague', ['liwan_core.role_employee'])
        cls.hr = cls._user('cus_hr', ['liwan_core.role_employee', 'liwan_hr.role_hr_manager'])
        cls.officer = cls._user('cus_officer', ['liwan_core.role_employee', 'liwan_hr.role_expense_officer'])
        Employee = cls.env['hr.employee']
        cls.manager_emp = Employee.create({'name': 'Cus Manager', 'user_id': cls.manager.id, 'company_id': cls.company.id})
        cls.holder_emp = Employee.create({
            'name': 'Expense Claimant', 'user_id': cls.holder.id, 'parent_id': cls.manager_emp.id, 'company_id': cls.company.id,
        })
        cls.colleague_emp = Employee.create({'name': 'Cus Colleague', 'user_id': cls.colleague.id, 'company_id': cls.company.id})
        cls.other_company = cls.env['res.company'].create({'name': 'Custody other company'})
        cls.stranger_emp = Employee.create({'name': 'Cus Stranger', 'company_id': cls.other_company.id})

    @classmethod
    def _user(cls, login, roles):
        user = new_test_user(cls.env, login=login, password=f'{login}_pass_123', name=login, groups='base.group_user')
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': cls.env.ref(role).id, 'company_id': cls.company.id} for role in roles
        ])
        return user

    def setUp(self):
        super().setUp()
        self.settings = self.env['liwan.hr.expense.settings'].search([('company_id', '=', self.company.id)])
        self.settings.write({'custody': 'on', 'custody_limit_per_employee': 1000})

    def call(self, user, method, path='', body=None):
        self.authenticate(user.login, f'{user.login}_pass_123')
        return self.api(method, f'{CUSTODY}{path}', json=body)

    def assert_status(self, res, status, code=None):
        self.assertEqual(res.status_code, status, res.text)
        if code:
            self.assertEqual(res.json()['code'], code, res.text)
        return res

    def draft(self, employee=None, amount=500, user=None):
        res = self.call(user or self.officer, 'POST', body={
            'employee_id': (employee or self.holder_emp).id, 'amount': amount, 'purpose': 'Site visits',
        })
        return self.assert_status(res, 201).json()

    def record(self, body):
        return self.env['liwan.hr.custody'].browse(body['id'])

    # --- drafting, reading, editing, cancelling --------------------------------------------------------------

    def test_a_manager_drafts_reads_edits_and_cancels_a_custody(self):
        body = self.draft(amount=1000)
        self.assertEqual(set(body), KEYS)
        self.assertEqual(
            {name: body[name] for name in ('name', 'amount', 'balance', 'state', 'purpose', 'returns', 'finance', 'issued_at')},
            {
                'name': self.record(body).name, 'amount': 1000.0, 'balance': 1000.0, 'state': 'draft',
                'purpose': 'Site visits', 'returns': [], 'finance': None, 'issued_at': None,
            },
        )
        self.assertEqual(
            (body['employee'], body['currency'], body['allowed_actions'][:2], body['revision']),
            ({'id': self.holder_emp.id, 'name': 'Expense Claimant'}, self.company.currency_id.name, ['edit', 'cancel'], 1),
        )
        listed = self.assert_status(self.call(self.officer, 'GET'), 200).json()
        self.assertEqual((listed['total'], listed['items']), (1, [body]))
        self.assertEqual(self.assert_status(self.call(self.officer, 'GET', f"/{body['id']}"), 200).json(), body)
        edited = self.assert_status(
            self.call(self.officer, 'PATCH', f"/{body['id']}", {'purpose': 'Client visits', 'revision': 1}), 200,
        ).json()
        self.assertEqual((edited['purpose'], edited['amount'], edited['revision']), ('Client visits', 1000.0, 2))
        cancelled = self.assert_status(self.call(self.officer, 'POST', f"/{body['id']}/cancel", {'revision': 2}), 200).json()
        self.assertEqual((cancelled['state'], cancelled['allowed_actions'], cancelled['revision']), ('cancelled', [], 3))

    def test_a_save_carries_the_revision_it_read_and_only_a_draft_is_changed(self):
        body = self.draft()
        self.assert_status(self.call(self.officer, 'PATCH', f"/{body['id']}", {'amount': 600, 'revision': 1}), 200)
        self.assert_status(self.call(self.officer, 'PATCH', f"/{body['id']}", {'amount': 700, 'revision': 1}), 409, 'conflict')
        self.assert_status(self.call(self.officer, 'POST', f"/{body['id']}/cancel", {'revision': 1}), 409, 'conflict')
        self.assert_status(self.call(self.officer, 'POST', f"/{body['id']}/cancel", {'revision': 2}), 200)
        for method, path, extra in (('PATCH', '', {'amount': 100}), ('POST', '/cancel', {})):
            with self.subTest(route=f'{method} {path}'):
                res = self.call(self.officer, method, f"/{body['id']}{path}", {**extra, 'revision': 3})
                self.assert_status(res, 409, 'conflict')

    def test_the_input_is_validated(self):
        base = {'employee_id': self.holder_emp.id, 'amount': 100, 'purpose': 'Trip'}
        for patch in (
            {'amount': 0}, {'amount': -5}, {'amount': '100'}, {'amount': True}, {'amount': 0.001}, {'purpose': '  '},
            {'purpose': 5}, {'employee_id': 'x'}, {'employee_id': self.stranger_emp.id}, {'state': 'issued'}, {'revision': 1},
        ):
            with self.subTest(patch=patch):
                self.assert_status(self.call(self.officer, 'POST', body={**base, **patch}), 422, 'invalid')
        existing = self.draft()['id']
        for body in ({'revision': 1}, {'amount': 5}, {'amount': 0, 'revision': 1}, {'name': 'x', 'revision': 1}, {'revision': 0}):
            with self.subTest(patch=body):
                self.assert_status(self.call(self.officer, 'PATCH', f'/{existing}', body), 422, 'invalid')
        self.assert_status(self.call(self.officer, 'POST', f'/{existing}/cancel', {}), 422, 'invalid')
        self.assert_status(self.call(self.officer, 'GET', '?state=paid'), 422, 'invalid')
        self.assert_status(self.call(self.officer, 'GET', '?employee_id=x'), 422, 'invalid')
        archived = self.env['hr.employee'].create({'name': 'Cus Gone', 'company_id': self.company.id, 'active': False})
        self.assert_status(self.call(self.officer, 'POST', body={**base, 'employee_id': archived.id}), 422, 'invalid')

    def test_the_list_filters_by_state_employee_and_page(self):
        first, second = self.draft(amount=100), self.draft(self.colleague_emp, amount=200)
        self.assert_status(self.call(self.officer, 'POST', f"/{second['id']}/cancel", {'revision': 1}), 200)
        for query, ids in (
            ('?state=draft', [first['id']]), ('?state=cancelled', [second['id']]),
            (f'?employee_id={self.colleague_emp.id}', [second['id']]), ('?state=draft&employee_id=%d' % self.colleague_emp.id, []),
        ):
            with self.subTest(query=query):
                body = self.assert_status(self.call(self.officer, 'GET', query), 200).json()
                self.assertEqual(([item['id'] for item in body['items']], body['total']), (ids, len(ids)))
        page = self.assert_status(self.call(self.officer, 'GET', '?limit=1&offset=1'), 200).json()
        self.assertEqual(([item['id'] for item in page['items']], page['total']), ([first['id']], 2))

    # --- the limit ----------------------------------------------------------------------------------------

    def test_an_employee_never_holds_more_than_the_limit_in_open_custody(self):
        first = self.draft(amount=600)
        body = {'employee_id': self.holder_emp.id, 'purpose': 'More'}
        self.assert_status(self.call(self.officer, 'POST', body={**body, 'amount': 500}), 422, 'custody_limit_exceeded')
        second = self.assert_status(self.call(self.officer, 'POST', body={**body, 'amount': 400}), 201).json()
        self.assertEqual(self.record(second).amount, 400)
        # A colleague has their own room.
        self.draft(self.colleague_emp, amount=1000)
        # An edit counts the other custody but not itself.
        self.assert_status(self.call(self.officer, 'PATCH', f"/{first['id']}", {'amount': 700, 'revision': 1}), 422, 'custody_limit_exceeded')
        self.assert_status(self.call(self.officer, 'PATCH', f"/{first['id']}", {'amount': 600.0, 'revision': 1}), 200)
        # A cancelled custody frees its room.
        self.assert_status(self.call(self.officer, 'POST', f"/{second['id']}/cancel", {'revision': 1}), 200)
        self.assert_status(self.call(self.officer, 'PATCH', f"/{first['id']}", {'amount': 1000, 'revision': 2}), 200)

    def test_an_issued_custody_counts_by_its_balance_and_no_limit_means_no_check(self):
        issued = self.record(self.draft(amount=800))
        self.env.cr.execute("UPDATE liwan_hr_custody SET state = 'issued' WHERE id = %s", [issued.id])
        self.env.invalidate_all()
        body = {'employee_id': self.holder_emp.id, 'purpose': 'More'}
        self.assert_status(self.call(self.officer, 'POST', body={**body, 'amount': 300}), 422, 'custody_limit_exceeded')
        self.env.cr.execute("UPDATE liwan_hr_custody SET state = 'closed' WHERE id = %s", [issued.id])
        self.env.invalidate_all()
        self.assert_status(self.call(self.officer, 'POST', body={**body, 'amount': 300}), 201)
        self.settings.write({'custody_limit_per_employee': 0})
        self.assert_status(self.call(self.officer, 'POST', body={**body, 'amount': 5000000}), 201)

    def test_the_limit_helper_the_bridge_uses_at_issue_leaves_the_custody_out_of_its_own_count(self):
        custody = self.record(self.draft(amount=900))
        Custody = self.env['liwan.hr.custody']
        Custody._liwan_check_limit(self.holder_emp, custody.amount, exclude=custody)
        with self.assertRaises(ApiError) as caught:
            Custody._liwan_check_limit(self.holder_emp, custody.amount)
        self.assertEqual(caught.exception.code, 'custody_limit_exceeded')

    # --- the option ---------------------------------------------------------------------------------------

    def test_the_list_answers_empty_and_every_other_route_409_while_custody_is_off(self):
        body = self.draft()
        self.settings.write({'custody': 'off'})
        listed = self.call(self.officer, 'GET', '', None)
        self.assertEqual((listed.status_code, listed.json()), (200, {'items': [], 'total': 0}), listed.text)
        for method, path, payload in (
            ('GET', f"/{body['id']}", None),
            ('POST', '', {'employee_id': self.holder_emp.id, 'amount': 5, 'purpose': 'x'}),
            ('PATCH', f"/{body['id']}", {'amount': 5, 'revision': 1}), ('POST', f"/{body['id']}/cancel", {'revision': 1}),
        ):
            with self.subTest(route=f'{method} {path}'):
                self.assert_status(self.call(self.officer, method, path, payload), 409, 'custody_off')

    def test_every_route_is_refused_when_the_tenant_does_not_hold_custody(self):
        body = self.draft()
        for key in ('hr.custody', 'hr.expenses', 'hr.enabled'):
            set_hr_feature(self, key, False)
            for method, path, payload in (
                ('GET', '', None), ('GET', f"/{body['id']}", None), ('POST', '', {}),
                ('PATCH', f"/{body['id']}", {}), ('POST', f"/{body['id']}/cancel", {}),
            ):
                with self.subTest(key=key, route=f'{method} {path}'):
                    self.assert_status(self.call(self.officer, method, path, payload), 403, 'feature_not_included')
            set_hr_feature(self, 'hr.custody', True)

    # --- who may do and read what -------------------------------------------------------------------------

    def test_only_the_custody_manager_writes(self):
        body = self.draft()
        create = {'employee_id': self.holder_emp.id, 'amount': 5, 'purpose': 'x'}
        for user in (self.holder, self.manager, self.hr):
            with self.subTest(user=user.login):
                self.assert_status(self.call(user, 'POST', body=create), 403, 'forbidden')
                self.assert_status(self.call(user, 'PATCH', f"/{body['id']}", {'amount': 5, 'revision': 1}), 403, 'forbidden')
                self.assert_status(self.call(user, 'POST', f"/{body['id']}/cancel", {'revision': 1}), 403, 'forbidden')
        nothing = new_test_user(self.env, login='cus_nothing', password='cus_nothing_pass_123', groups='base.group_user')
        self.assert_status(self.call(nothing, 'GET'), 403, 'forbidden')
        self.assertEqual((self.record(body).amount, self.record(body).state), (500, 'draft'))

    def test_an_employee_reads_their_own_custody_and_no_one_elses(self):
        mine, theirs = self.draft(), self.draft(self.colleague_emp)
        for user, ids in ((self.holder, [mine['id']]), (self.colleague, [theirs['id']])):
            with self.subTest(user=user.login):
                body = self.assert_status(self.call(user, 'GET'), 200).json()
                self.assertEqual(sorted(item['id'] for item in body['items']), ids)
                self.assertEqual(body['total'], 1)
        self.assertEqual(self.assert_status(self.call(self.holder, 'GET', f"/{mine['id']}"), 200).json()['allowed_actions'], [])
        self.assert_status(self.call(self.holder, 'GET', f"/{theirs['id']}"), 404, 'not_found')
        self.assert_status(self.call(self.colleague, 'GET', f"/{mine['id']}"), 404, 'not_found')

    def test_a_manager_reads_their_reports_and_the_officers_read_the_company(self):
        mine, theirs = self.draft(), self.draft(self.colleague_emp)
        manager = self.assert_status(self.call(self.manager, 'GET'), 200).json()
        self.assertEqual([item['id'] for item in manager['items']], [mine['id']])
        for user in (self.officer, self.hr):
            with self.subTest(user=user.login):
                body = self.assert_status(self.call(user, 'GET'), 200).json()
                self.assertEqual({item['id'] for item in body['items']}, {mine['id'], theirs['id']})
        own = self.assert_status(self.call(self.officer, 'GET', '?mine=1'), 200).json()
        self.assertEqual(own['total'], 0)
        self.assert_status(self.call(self.manager, 'GET', f"/{theirs['id']}"), 404, 'not_found')

    def test_a_custody_of_another_company_is_not_found(self):
        foreign = self.env['liwan.hr.custody'].create({'employee_id': self.stranger_emp.id, 'amount': 5, 'purpose': 'x'})
        self.assert_status(self.call(self.officer, 'GET', f'/{foreign.id}'), 404, 'not_found')
        self.assert_status(self.call(self.officer, 'POST', f'/{foreign.id}/cancel', {'revision': 1}), 404, 'not_found')
        self.assertEqual(self.assert_status(self.call(self.officer, 'GET'), 200).json()['total'], 0)

    # --- the balance ----------------------------------------------------------------------------------------

    def test_the_balance_is_the_amount_less_posted_claims_and_posted_returns(self):
        body = self.draft(amount=1000)
        custody = self.record(body)
        category = self.env['liwan.hr.expense.category'].search([('company_id', '=', self.company.id), ('code', '=', 'transport')])
        claim = self.env['liwan.hr.expense.claim'].create({
            'employee_id': self.holder_emp.id, 'funding': 'custody', 'custody_id': custody.id,
            'line_ids': [Command.create({
                'date': fields.Date.today(), 'category_id': category.id, 'description': 'Taxi', 'amount': 40,
            })],
        })
        # A return that never posted moved no money: it neither counts nor shows.
        self.env['liwan.hr.custody.return'].with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).create({
            'custody_id': custody.id, 'amount': 25,
        })
        giving_back = self.env['liwan.hr.custody.return'].with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).create({
            'custody_id': custody.id, 'amount': 150, 'note': 'Unused cash',
        })
        self.assertEqual(self.assert_status(self.call(self.holder, 'GET', f"/{body['id']}"), 200).json()['balance'], 1000.0)
        # The finance bridge adds the posted state; it is set here as the bridge's actions leave it.
        self.env.cr.execute('UPDATE liwan_hr_expense_claim SET state = %s WHERE id = %s', ['posted', claim.id])
        self.env.cr.execute('UPDATE liwan_hr_custody_return SET state = %s WHERE id = %s', ['posted', giving_back.id])
        self.env.invalidate_all()
        shown = self.assert_status(self.call(self.holder, 'GET', f"/{body['id']}"), 200).json()
        self.assertEqual(shown['balance'], 1000.0 - 40 - 150)
        self.assertEqual(
            shown['returns'],
            [{'id': giving_back.id, 'date': giving_back.date.isoformat(), 'amount': 150.0, 'note': 'Unused cash', 'finance': None}],
        )
