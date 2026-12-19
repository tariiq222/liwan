# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2 import IntegrityError

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_hr.models.expense_constants import WRITE_CONTEXT, WRITE_TOKEN

CLAIM = 'liwan.hr.expense.claim'
LINE = 'liwan.hr.expense.line'
CUSTODY = 'liwan.hr.custody'
RETURN = 'liwan.hr.custody.return'


@tagged('post_install', '-at_install', 'liwan')
class TestHrExpenseRecords(TransactionCase):
    """The expense models: who reads and writes which row, the write gate, the constraints and the custody balance."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.other = cls.env['res.company'].create({'name': 'Expense other company'})
        cls.category = cls._category(cls.company)
        cls.claimant = cls._user('rec_claimant', ['liwan_core.role_employee'])
        cls.manager = cls._user('rec_manager', ['liwan_core.role_employee'])
        cls.colleague = cls._user('rec_colleague', ['liwan_core.role_employee'])
        cls.hr = cls._user('rec_hr', ['liwan_core.role_employee', 'liwan_hr.role_hr_manager'])
        cls.officer = cls._user('rec_officer', ['liwan_core.role_employee', 'liwan_hr.role_expense_officer'])
        Employee = cls.env['hr.employee']
        cls.manager_emp = Employee.create({'name': 'Rec Manager', 'user_id': cls.manager.id, 'company_id': cls.company.id})
        cls.claimant_emp = Employee.create({
            'name': 'Rec Claimant', 'user_id': cls.claimant.id, 'parent_id': cls.manager_emp.id, 'company_id': cls.company.id,
        })
        cls.colleague_emp = Employee.create({'name': 'Rec Colleague', 'user_id': cls.colleague.id, 'company_id': cls.company.id})

    @classmethod
    def _category(cls, company):
        return cls.env['liwan.hr.expense.category'].search([('company_id', '=', company.id), ('code', '=', 'transport')])

    @classmethod
    def _user(cls, login, roles, company=None, companies=None):
        company = company or cls.company
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='base.group_user',
            company_id=company.id, company_ids=[Command.set((companies or company).ids)],
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': cls.env.ref(role).id, 'company_id': company.id} for role in roles
        ])
        return user

    def model(self, name, user, companies=None):
        return self.env[name].with_user(user).with_context(allowed_company_ids=(companies or self.company).ids)

    def line(self, amount=40, category=None):
        return Command.create({
            'date': fields.Date.today(), 'category_id': (category or self.category).id, 'description': 'Taxi', 'amount': amount,
        })

    def claim(self, user=None, employee=None, **extra):
        user = user or self.claimant
        return self.model(CLAIM, user).create({
            'employee_id': (employee or self.claimant_emp).id, 'date': fields.Date.today(), 'line_ids': [self.line()], **extra,
        })

    def move(self, claim, state, user=None):
        """The state change an action method makes: past the editing gate, through the write token."""
        record = claim.sudo() if user is None else claim.with_user(user)
        record.with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).write({'state': state})
        return claim

    def visible(self, user, name, companies=None):
        return self.model(name, user, companies).search([])

    # --- the claimant's own draft -----------------------------------------------------------------------

    def test_a_claimant_files_and_edits_their_own_draft(self):
        claim = self.claim()
        self.assertEqual((claim.state, claim.total, claim.line_count), ('draft', 40, 1))
        self.assertTrue(claim.name.startswith('EXP/'))
        self.assertEqual(claim.company_id, self.company)
        mine = self.model(CLAIM, self.claimant).browse(claim.id)
        mine.write({'date': fields.Date.today(), 'line_ids': [self.line(25)]})
        self.assertEqual(mine.total, 65)
        mine.line_ids[:1].write({'amount': 50})
        mine.line_ids[1:].unlink()
        self.assertEqual(mine.total, 50)
        self.assertNotEqual(self.claim().name, claim.name)

    def test_a_user_never_writes_a_state_a_decision_or_an_accounting_link(self):
        claim = self.claim()
        for user in (self.claimant, self.hr):
            for vals in ({'state': 'approved'}, {'approval_mode': 'auto'}, {'decided_by_id': user.id}):
                with self.subTest(user=user.login, vals=vals), self.assertRaises(AccessError):
                    self.model(CLAIM, user).browse(claim.id).write(vals)
        self.move(claim, 'submitted', self.claimant)
        self.assertEqual(claim.state, 'submitted')

    def test_a_claim_is_filed_by_its_own_employee_only(self):
        for user, employee in ((self.claimant, self.colleague_emp), (self.hr, self.claimant_emp)):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.claim(user, employee)
        with self.assertRaises(AccessError):
            self.claim(state='approved')
        nothing = new_test_user(self.env, login='rec_nothing', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.claim(nothing)

    def test_a_submitted_claim_is_frozen_for_its_claimant(self):
        claim = self.move(self.claim(), 'submitted')
        mine = self.model(CLAIM, self.claimant).browse(claim.id)
        with self.assertRaises(AccessError):
            mine.write({'date': fields.Date.today()})
        with self.assertRaises(AccessError):
            mine.line_ids.write({'amount': 1})
        with self.assertRaises(AccessError):
            mine.line_ids.unlink()
        with self.assertRaises(AccessError):
            self.model(LINE, self.claimant).create({
                'claim_id': claim.id, 'date': fields.Date.today(), 'category_id': self.category.id,
                'description': 'Late', 'amount': 5,
            })

    def test_a_claim_is_cancelled_never_deleted(self):
        claim = self.claim()
        with self.assertRaises(AccessError):
            self.model(CLAIM, self.claimant).browse(claim.id).unlink()

    # --- who reads a claim -------------------------------------------------------------------------------

    def test_a_draft_is_read_by_its_claimant_only(self):
        claim = self.claim()
        self.assertEqual(self.visible(self.claimant, CLAIM), claim)
        for user in (self.manager, self.colleague, self.hr, self.officer):
            with self.subTest(user=user.login):
                self.assertFalse(self.visible(user, CLAIM))
                self.assertFalse(self.visible(user, LINE))

    def test_a_submitted_claim_is_read_by_the_manager_and_the_approvers_but_not_the_officer(self):
        claim = self.move(self.claim(), 'submitted')
        for user in (self.claimant, self.manager, self.hr):
            with self.subTest(user=user.login):
                self.assertEqual(self.visible(user, CLAIM), claim)
                self.assertEqual(self.visible(user, LINE), claim.line_ids)
        for user in (self.colleague, self.officer):
            with self.subTest(user=user.login):
                self.assertFalse(self.visible(user, CLAIM))
                self.assertFalse(self.visible(user, LINE))

    def test_an_approved_claim_reaches_the_officer_and_a_refused_one_does_not(self):
        approved = self.move(self.claim(), 'approved')
        refused = self.move(self.claim(), 'refused')
        self.assertEqual(self.visible(self.officer, CLAIM), approved)
        self.assertEqual(self.visible(self.hr, CLAIM), approved | refused)
        self.assertFalse(self.visible(self.colleague, CLAIM))

    def test_a_cancelled_draft_is_never_shown_to_a_reviewer(self):
        self.move(self.claim(), 'cancelled')
        self.assertFalse(self.visible(self.hr, CLAIM))
        self.assertFalse(self.visible(self.manager, CLAIM))

    def test_an_approver_of_one_company_does_not_read_the_claims_of_another(self):
        both = self.company | self.other
        dual = self._user('rec_dual', ['liwan_hr.role_hr_manager'], companies=both)
        self.env['liwan.access.assignment'].create({
            'user_id': dual.id, 'company_id': self.other.id, 'role_id': self.env.ref('liwan_core.role_employee').id,
        })
        foreign_user = self._user('rec_foreign', ['liwan_core.role_employee'], company=self.other)
        foreign_emp = self.env['hr.employee'].create({'name': 'Rec Foreign', 'user_id': foreign_user.id, 'company_id': self.other.id})
        foreign = self.model(CLAIM, foreign_user, self.other).create({
            'employee_id': foreign_emp.id, 'date': fields.Date.today(),
            'line_ids': [self.line(category=self._category(self.other))],
        })
        self.move(foreign, 'submitted')
        own_company = self.move(self.claim(), 'submitted')
        self.assertEqual(self.visible(dual, CLAIM, both), own_company)
        self.assertEqual(self.visible(dual, LINE, both), own_company.line_ids)

    # --- constraints -------------------------------------------------------------------------------------

    def test_a_line_amount_is_positive(self):
        claim = self.claim()
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            claim.sudo().write({'line_ids': [self.line(0)]})

    def test_a_line_category_belongs_to_the_claim_company(self):
        claim = self.claim()
        with self.assertRaises(ValidationError):
            claim.sudo().write({'line_ids': [self.line(category=self._category(self.other))]})

    def test_a_custody_claim_names_its_custody_and_an_out_of_pocket_claim_names_none(self):
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            self.claim(funding='custody')
        custody = self.draft_custody()
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            self.claim(funding='out_of_pocket', custody_id=custody.id)

    def test_a_claim_is_paid_from_its_claimants_own_custody(self):
        with self.assertRaises(ValidationError):
            self.claim(funding='custody', custody_id=self.draft_custody(self.colleague_emp).id)
        claim = self.claim(funding='custody', custody_id=self.draft_custody().id)
        self.assertEqual(claim.custody_id.employee_id, self.claimant_emp)

    def test_an_archived_employee_neither_claims_nor_holds_custody(self):
        gone = self.env['hr.employee'].create({'name': 'Rec Gone', 'company_id': self.company.id, 'active': False})
        with self.assertRaises(ValidationError):
            self.env[CLAIM].create({'employee_id': gone.id, 'date': fields.Date.today()})
        with self.assertRaises(ValidationError):
            self.env[CUSTODY].create({'employee_id': gone.id, 'amount': 10, 'purpose': 'x'})

    # --- custody -----------------------------------------------------------------------------------------

    def draft_custody(self, employee=None, amount=1000):
        return self.model(CUSTODY, self.officer).create({
            'employee_id': (employee or self.claimant_emp).id, 'amount': amount, 'purpose': 'Site visits',
        })

    def test_the_custody_manager_drafts_and_edits_custody_and_nobody_else_does(self):
        custody = self.draft_custody()
        self.assertEqual((custody.state, custody.balance), ('draft', 1000))
        self.assertTrue(custody.name.startswith('CUS/'))
        self.model(CUSTODY, self.officer).browse(custody.id).write({'amount': 1200, 'purpose': 'Site and client visits'})
        self.assertEqual(custody.balance, 1200)
        for user in (self.claimant, self.hr, self.manager):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.model(CUSTODY, user).create({'employee_id': self.claimant_emp.id, 'amount': 10, 'purpose': 'x'})
        for vals in ({'state': 'cancelled'}, {'issued_at': fields.Datetime.now()}, {'employee_id': self.colleague_emp.id}):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                self.model(CUSTODY, self.officer).browse(custody.id).write(vals)
        with self.assertRaises(AccessError):
            self.model(CUSTODY, self.officer).browse(custody.id).unlink()

    def test_custody_is_read_by_its_employee_their_manager_and_the_officers_only(self):
        custody = self.draft_custody()
        for user in (self.claimant, self.manager, self.hr, self.officer):
            with self.subTest(user=user.login):
                self.assertEqual(self.visible(user, CUSTODY), custody)
        self.assertFalse(self.visible(self.colleague, CUSTODY))

    def test_an_employee_reads_the_balance_of_their_own_custody_after_posted_claims_and_returns(self):
        custody = self.draft_custody()
        claim = self.claim(funding='custody', custody_id=custody.id)
        giving_back = self.model(RETURN, self.officer).with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).create({
            'custody_id': custody.id, 'amount': 150,
        })
        mine = self.model(CUSTODY, self.claimant).browse(custody.id)
        self.assertEqual(mine.balance, 1000)
        # The finance bridge adds the posted state; it is set here as the bridge's action leaves it.
        self.env.cr.execute('UPDATE liwan_hr_expense_claim SET state = %s WHERE id = %s', ['posted', claim.id])
        self.env.cr.execute('UPDATE liwan_hr_custody_return SET state = %s WHERE id = %s', ['posted', giving_back.id])
        self.env.invalidate_all()
        self.assertEqual(mine.balance, 1000 - 40 - 150)

    def test_a_custody_return_is_recorded_by_the_custody_actions_only(self):
        custody = self.draft_custody()
        with self.assertRaises(AccessError):
            self.model(RETURN, self.officer).create({'custody_id': custody.id, 'amount': 10})
        giving_back = self.model(RETURN, self.officer).with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).create({
            'custody_id': custody.id, 'amount': 10,
        })
        with self.assertRaises(AccessError):
            self.model(RETURN, self.officer).browse(giving_back.id).write({'amount': 20})
        with self.assertRaises(AccessError):
            self.model(RETURN, self.officer).browse(giving_back.id).unlink()
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            giving_back.sudo().write({'amount': 0})
        self.assertEqual(self.visible(self.claimant, RETURN), giving_back)
        self.assertFalse(self.visible(self.colleague, RETURN))

    def test_a_custody_amount_is_positive(self):
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            self.draft_custody(amount=0)
