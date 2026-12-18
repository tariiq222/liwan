# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64

from odoo import fields
from odoo.tests import new_test_user

from .common import LiwanHrCase
from odoo.addons.liwan_hr.models.expense_approval_process import APPROVERS, MANAGER
from odoo.addons.liwan_hr.models.expense_constants import KIND

CLAIMS = '/api/v1/hr/expenses/claims'
# One transparent pixel: a file the upload check sniffs as a PNG.
PIXEL = base64.b64encode(
    base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='),
).decode()
CLAIM_KEYS = {
    'id', 'name', 'employee', 'date', 'state', 'funding', 'custody', 'total', 'currency', 'line_count',
    'approval_mode', 'submitted_at', 'revision', 'lines', 'approval', 'decided_by', 'decided_at', 'refused_by', 'refused_at', 'refusal_reason',
    'allowed_actions', 'finance',
}
SUMMARY_KEYS = {
    'id', 'name', 'employee', 'date', 'state', 'funding', 'custody', 'total', 'currency', 'line_count',
    'approval_mode', 'submitted_at', 'revision',
}


class ExpenseClaimCase(LiwanHrCase):
    """The people of an expense claim and the calls on its routes: a claimant with a manager, a colleague, HR and an officer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.category = cls.env['liwan.hr.expense.category'].search([('company_id', '=', cls.company.id), ('code', '=', 'transport')])
        cls.meals = cls.env['liwan.hr.expense.category'].search([('company_id', '=', cls.company.id), ('code', '=', 'meals')])
        cls.claimant = cls._user('clm_claimant', ['liwan_core.role_employee'])
        cls.manager = cls._user('clm_manager', ['liwan_core.role_employee'])
        cls.colleague = cls._user('clm_colleague', ['liwan_core.role_employee'])
        cls.hr = cls._user('clm_hr', ['liwan_core.role_employee', 'liwan_hr.role_hr_manager'])
        cls.officer = cls._user('clm_officer', ['liwan_core.role_employee', 'liwan_hr.role_expense_officer'])
        Employee = cls.env['hr.employee']
        cls.manager_emp = Employee.create({'name': 'Clm Manager', 'user_id': cls.manager.id, 'company_id': cls.company.id})
        cls.claimant_emp = Employee.create({
            'name': 'Clm Claimant', 'user_id': cls.claimant.id, 'parent_id': cls.manager_emp.id, 'company_id': cls.company.id,
        })
        cls.colleague_emp = Employee.create({'name': 'Clm Colleague', 'user_id': cls.colleague.id, 'company_id': cls.company.id})
        cls.hr_emp = Employee.create({'name': 'Clm HR', 'user_id': cls.hr.id, 'company_id': cls.company.id})

    @classmethod
    def _user(cls, login, roles):
        user = new_test_user(cls.env, login=login, password=f'{login}_pass_123', name=login, groups='base.group_user')
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': cls.env.ref(role).id, 'company_id': cls.company.id} for role in roles
        ])
        return user

    # --- the policy ---------------------------------------------------------------------------------------

    def policy(self, **vals):
        """Change the company's expense policy (a test starts from the default: manager approval, receipts always)."""
        self.env['liwan.hr.expense.settings'].search([('company_id', '=', self.company.id)]).write(vals)

    def publish_process(self, steps=None):
        """A published expense approval process (the direct manager, then the approvers) and the policy that uses it."""
        process = self.env['liwan.operation.process']._operations_seed(
            self.company,
            {'name': 'Expense approval', 'execution_kind': KIND, 'purpose': 'employee'},
            steps or [
                {'name': 'Direct manager', 'reviewer_ids': [], 'resolver': MANAGER},
                {'name': 'HR', 'reviewer_ids': [], 'resolver': APPROVERS},
            ],
        )
        self.policy(claim_approval='process', process_id=process.id)
        return process

    # --- the calls ----------------------------------------------------------------------------------------

    def call(self, user, method, path, body=None):
        self.authenticate(user.login, f'{user.login}_pass_123')
        return self.api(method, path, json=body)

    def ok(self, res, status=200):
        self.assertEqual(res.status_code, status, res.text)
        return res.json() if res.content else None

    def refused(self, res, status, code=None):
        self.assertEqual(res.status_code, status, res.text)
        if code:
            self.assertEqual(res.json()['code'], code, res.text)
        return res

    @staticmethod
    def line(amount=40, category=None, **extra):
        return {
            'date': fields.Date.today().isoformat(), 'category_id': category.id, 'description': 'Taxi to the client',
            'amount': amount, **extra,
        }

    def draft(self, user=None, lines=None, **extra):
        """File a draft claim through the route as ``user`` (the claimant by default)."""
        body = {'date': fields.Date.today().isoformat(), 'funding': 'out_of_pocket', **extra}
        body['lines'] = [self.line(category=self.category)] if lines is None else lines
        return self.ok(self.call(user or self.claimant, 'POST', CLAIMS, body), 201)

    def receipt(self, user, claim, line=None, name='receipt.png'):
        line = line or claim['lines'][0]
        path = f"{CLAIMS}/{claim['id']}/lines/{line['id']}/attachments"
        return self.ok(self.call(user, 'POST', path, {'name': name, 'data': PIXEL}), 201)

    def step(self, user, claim, action, **body):
        """Post ``action`` on ``claim`` at the revision it holds; ``claim`` is the last answer the caller read."""
        return self.call(user, 'POST', f"{CLAIMS}/{claim['id']}/{action}", {'revision': claim['revision'], **body})

    def submitted(self, user=None, **extra):
        """A claim with a receipt, submitted by its claimant: the last answer."""
        claim = self.draft(**extra)
        self.receipt(user or self.claimant, claim)
        return self.ok(self.step(user or self.claimant, claim, 'submit'))

    def get(self, user, claim_id):
        return self.ok(self.call(user, 'GET', f'{CLAIMS}/{claim_id}'))

    def row(self, claim):
        return self.env['liwan.hr.expense.claim'].browse(claim['id'])
