# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The ZATCA environment is one for the establishment: the root company's, on every branch, nested and archived ones included."""
import importlib.util
from pathlib import Path
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .write_common import PASSWORD
from .zatca_common import FAKE_SECRET, LiwanZatcaCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.res_company import ZATCA_MODE_CHANGE_CONTEXT
from odoo.addons.liwan_finance.serializers.zatca import zatca_document

STATUS = '/api/v1/finance/zatca/status'
MODE = '/api/v1/finance/zatca/mode'
CONFIRMATIONS = {'preprod': 'SIMULATION', 'prod': 'PRODUCTION'}
ROOT_ONLY = 'zatca_environment_is_set_on_the_root'
ENVIRONMENT_KEYS = ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment']
ADDONS = Path(__file__).parents[2]
MIGRATION = ADDONS / 'liwan_finance' / 'migrations' / '19.0.1.31.0'
REFUSAL, COPY = MIGRATION / 'post-one-zatca-environment.py', MIGRATION / 'end-one-zatca-environment.py'
IDENTITY_MIGRATION = ADDONS / 'liwan_core' / 'migrations' / '19.0.1.26.0' / 'end-branch-identity.py'


class ZatcaEstablishmentCase(LiwanZatcaCase):
    """The root company with a branch, a branch of that branch and an archived branch, all with a complete address."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.environment_holder = cls.user_with('zatca_root_environment', ENVIRONMENT_KEYS)
        cls.branch = cls._branch('Jeddah', cls.company)
        cls.nested = cls._branch('Jeddah North', cls.branch)
        cls.archived = cls._branch('Dammam', cls.company)
        cls.branches = cls.branch | cls.nested | cls.archived
        cls.establishment = cls.company | cls.branches
        cls.env.flush_all()
        cls.archived.active = False

    @classmethod
    def _branch(cls, name, parent, **values):
        branch = cls.env['res.company'].create({'name': name, 'parent_id': parent.id, **values})
        branch.write({'street': 'Main St', 'city': name, 'state_id': cls.company.state_id.id})
        return branch

    def setUp(self):
        super().setUp()
        # Authentication flushes stock's deferred branch chart loading, which can restore the ZATCA format.
        # Detach it afterwards: these fixtures post ordinary invoices and add their historical EDI documents by hand.
        for branch in self.branches:
            self._unlink_zatca(branch)

    def _certify(self, *companies):
        """Give the sales journal of each company a certificate, as a finished onboarding leaves it."""
        for company in companies:
            self._journal(company, 'sale').sudo().write({
                'l10n_sa_production_csid_json': FAKE_SECRET, 'l10n_sa_compliance_checks_passed': True,
                'l10n_sa_latest_submission_hash': 'hash',
            })

    def _certified(self):
        """The companies whose sales journal still has a certificate."""
        self.env.invalidate_all()
        return self.establishment.filtered(lambda company: self._journal(company, 'sale').sudo().l10n_sa_production_csid_json)

    def _modes(self):
        self.env.invalidate_all()
        return {company.name: company.l10n_sa_api_mode for company in self.establishment}

    def _all_in(self, mode):
        return {company.name: mode for company in self.establishment}

    def _document(self, company, state='to_send', chain_index=0):
        """A posted invoice of ``company`` with a ZATCA document of its present environment."""
        move = self.env['account.move'].with_company(company).create({
            'move_type': 'out_invoice', 'partner_id': self.b2b_buyer.id, 'invoice_date': self.today(),
            'journal_id': self._journal(company, 'sale').id,
            'invoice_line_ids': [Command.create({'name': 'Service', 'quantity': 1, 'price_unit': 100, 'tax_ids': []})],
        })
        move.action_post()
        self.assertEqual(move.state, 'posted')
        self.assertFalse(move.edi_document_ids)
        document = self.env['account.edi.document'].create({
            'move_id': move.id, 'edi_format_id': self.env.ref('l10n_sa_edi.edi_sa_zatca').id, 'state': state,
        })
        move.l10n_sa_chain_index = chain_index
        return document

    def _force(self, company, mode):
        """Put ``company`` in ``mode`` behind the ORM, as an old database row would hold it."""
        self.env.flush_all()
        self.env.cr.execute('UPDATE res_company SET l10n_sa_api_mode = %s WHERE id = %s', [mode, company.id])
        self.env.invalidate_all()

    def _switch(self, mode, **extra):
        self.login_as(self.environment_holder.login)
        body = {'mode': mode, 'confirmation': CONFIRMATIONS[mode], **extra}
        if mode == 'prod':
            body['acknowledge_responsibility'] = True
        return self.api('POST', MODE, json=body)

    def assertRootOnly(self, action):  # noqa: N802
        with self.assertRaises(LiwanAccessRule) as refused, self.env.cr.savepoint():
            action()
        self.assertEqual((refused.exception.code, refused.exception.status), (ROOT_ONLY, 403))


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaEnvironmentSwitchOfTheEstablishment(ZatcaEstablishmentCase):

    def test_a_session_on_a_branch_reads_the_environment_and_never_switches_it(self):
        role = self.env['liwan.access.role'].with_company(self.branch).create({
            'key': 'zatca_branch_environment', 'name_ar': 'فرع', 'name_en': 'Branch', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', 'in', ENVIRONMENT_KEYS)]).ids)],
        })
        user = new_test_user(
            self.env, login='zatca_branch_environment', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=self.branch.id, company_ids=[Command.set(self.branch.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': self.branch.id}])
        self.authenticate(user.login, PASSWORD)
        status = self.api('GET', STATUS)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual((status.json()['api_mode'], status.json()['environment_editable']), ('sandbox', False))
        refused = self.api('POST', MODE, json={'mode': 'preprod', 'confirmation': 'SIMULATION'})
        self.assertRefused(refused, 403, ROOT_ONLY)
        self.assertEqual(self._modes(), self._all_in('sandbox'))
        self.login_as(self.environment_holder.login)
        self.assertTrue(self.api('GET', STATUS).json()['environment_editable'])

    def test_a_switch_on_the_root_reaches_every_branch_and_clears_their_certificates(self):
        self._certify(*self.establishment)
        self.assertEqual(self._certified(), self.establishment)
        # The archived branch missed a change of the root, which stock would refuse to leave behind.
        self.company.vat = '310000000000003'
        self.env.flush_all()
        self.assertNotEqual(self.archived.vat, self.company.vat)
        response = self._switch('preprod')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._modes(), self._all_in('preprod'))
        self.assertFalse(self._certified())
        self.assertFalse(self.archived.active)
        self.assertEqual(self.archived.vat, self.company.vat)
        # One decision, one row: on the root.
        events = self.env['liwan.finance.audit.event'].search([('action', '=', 'company_written'), ('res_model', '=', 'res.company')])
        self.assertEqual([(event.res_id, event.outcome) for event in events], [(self.company.id, 'sandbox>preprod')])
        self.assertEqual(self._switch('prod').status_code, 200)
        self.assertEqual(self._modes(), self._all_in('prod'))

    def test_a_switch_reaches_a_read_only_branch(self):
        self._certify(self.branch)
        binding = self.env['liwan.tenant.branch'].create({
            'branch_uid': 'zatca-read-only', 'company_id': self.branch.id, 'operation_id': 'fixture',
        })
        self.env['liwan.entitlement.service']._liwan_apply_flags(binding, {'read_only': True})
        self.assertTrue(self.branch.liwan_read_only)
        self.env.flush_all()
        response = self._switch('preprod')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._modes(), self._all_in('preprod'))
        self.assertFalse(self._certified())
        # The fence itself stays: the same user still writes nothing else on the branch.
        with self.assertRaises(LiwanAccessRule) as refused, self.env.cr.savepoint():
            self._journal(self.branch, 'sale').with_user(self.environment_holder).sudo().write({'name': 'Renamed'})
        self.assertEqual(refused.exception.code, 'branch_read_only')

    def test_a_branch_without_its_address_stops_the_switch_and_is_named(self):
        for branch in self.branches:
            with self.subTest(branch=branch.name):
                branch.write({'street': False})
                self.env.flush_all()
                refused = self._switch('preprod')
                self.assertRefused(refused, 422, 'company_profile_incomplete')
                self.assertEqual(refused.json()['details'], {'missing': ['street'], 'branch': {'id': branch.id, 'name': branch.name}})
                branch.write({'street': 'Main St'})
                self.env.flush_all()
        self.assertEqual(self._modes(), self._all_in('sandbox'))

    def test_a_document_that_waits_in_a_branch_stops_the_switch_and_the_branch_is_named(self):
        self.archived.active = True
        documents = {branch: self._document(branch, chain_index=7) for branch in self.branches}
        self.env.flush_all()
        self.archived.active = False
        for branch in (self.nested, self.branch, self.archived):
            for other, document in documents.items():
                document.state = 'to_send' if other == branch else 'sent'
            self.env.flush_all()
            with self.subTest(branch=branch.name):
                refused = self._switch('preprod')
                self.assertRefused(refused, 422, 'zatca_backlog_pending')
                self.assertEqual(refused.json()['details'], {
                    'to_send': 1, 'retry': 0, 'rejected': 0, 'blocked': 0, 'in_flight': 1,
                    'branch': {'id': branch.id, 'name': branch.name},
                })
        self.assertEqual(self._modes(), self._all_in('sandbox'))

    def test_the_test_documents_of_the_branches_are_counted_and_acknowledged(self):
        self.archived.active = True
        for branch in self.branches:
            self._document(branch, state='sent')
        self.env.flush_all()
        self.archived.active = False
        self.env.flush_all()
        self.login_as(self.environment_holder.login)
        self.assertEqual(self.api('GET', STATUS).json()['test_documents'], 3)
        refused = self._switch('preprod')
        self.assertRefused(refused, 422, 'zatca_test_documents_not_acknowledged')
        self.assertEqual(refused.json()['details'], {'test_documents': 3})
        response = self._switch('preprod', acknowledge_test_documents=True, test_documents=3)
        self.assertEqual(response.json(), {'api_mode': 'preprod', 'changed': True, 'test_documents': 3})

    def test_a_branch_with_an_accepted_production_document_is_refused_by_our_own_check(self):
        self._force(self.nested, 'prod')
        self._document(self.nested, state='sent')
        self.nested.l10n_sa_edi_is_production = True
        self.env.flush_all()
        refused = self._switch('preprod')
        self.assertRefused(refused, 422, 'zatca_mode_not_allowed')
        self.assertEqual(refused.json()['details'], {'branch': {'id': self.nested.id, 'name': self.nested.name}})
        self.assertEqual(self._modes(), {**self._all_in('sandbox'), self.nested.name: 'prod'})

    def test_a_branch_where_another_operation_runs_holds_the_switch(self):
        free = type(self.company)._liwan_try_lock_zatca
        with patch.object(
            type(self.company), '_liwan_try_lock_zatca', autospec=True,
            side_effect=lambda company: company != self.nested and free(company),
        ):
            self.assertRefused(self._switch('preprod'), 409, 'zatca_environment_busy')
        self.assertEqual(self._modes(), self._all_in('sandbox'))


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaEnvironmentOfABranch(ZatcaEstablishmentCase):

    def test_a_new_branch_is_created_in_the_environment_of_its_root(self):
        for company in self.establishment:
            self._force(company, 'prod')
        Company = self.env['res.company']
        self.assertEqual(Company.create({'name': 'Tabuk', 'parent_id': self.company.id}).l10n_sa_api_mode, 'prod')
        # Neither a parent nor an environment that only the context names changes that.
        named = Company.with_context(default_parent_id=self.company.id, default_l10n_sa_api_mode='sandbox').create({
            'name': 'Abha', 'account_price_include': self.company.account_price_include,
        })
        self.assertEqual((named.parent_id, named.l10n_sa_api_mode), (self.company, 'prod'))
        self.assertEqual(
            Company.create({'name': 'Hail', 'parent_id': self.branch.id, 'l10n_sa_api_mode': 'prod'}).l10n_sa_api_mode, 'prod',
        )
        for context in ({}, {ZATCA_MODE_CHANGE_CONTEXT: True}):
            with self.subTest(context=context):
                self.assertRootOnly(lambda: Company.with_context(**context).create({
                    'name': 'Najran', 'parent_id': self.company.id, 'l10n_sa_api_mode': 'sandbox',
                }))

    def test_a_write_of_another_environment_on_a_branch_is_refused(self):
        self._certify(self.branch)
        for context in ({}, {ZATCA_MODE_CHANGE_CONTEXT: True}):
            with self.subTest(context=context):
                self.assertRootOnly(lambda: self.branch.with_context(**context).write({'l10n_sa_api_mode': 'preprod'}))
        # The environment it has already is no change: its journals keep their certificates.
        self.branch.write({'l10n_sa_api_mode': 'sandbox', 'email': 'jeddah@example.com'})
        self.assertEqual((self.branch.email, self._certified()), ('jeddah@example.com', self.branch))

    def test_a_restored_branch_takes_the_environment_of_its_root_and_loses_its_certificates(self):
        self._certify(self.archived)
        # What reaches the active branches only: base's own copy of a root value.
        self.company.vat = '310000000000003'
        self.company.with_context(**{ZATCA_MODE_CHANGE_CONTEXT: True}).write({'l10n_sa_api_mode': 'preprod'})
        self.assertEqual(self._modes(), {**self._all_in('preprod'), self.archived.name: 'sandbox'})
        self.assertEqual(self._certified(), self.archived)
        self.archived.active = True
        self.env.flush_all()
        self.assertEqual(self._modes(), self._all_in('preprod'))
        self.assertFalse(self._certified())
        self.assertEqual(self.archived.vat, self.company.vat)
        # Restored with the environment of its root, a branch keeps its certificates.
        self._certify(self.archived)
        self.archived.active = False
        self.archived.active = True
        self.assertEqual(self._certified(), self.archived)

    def test_a_restored_branch_in_production_never_moves_back(self):
        self._force(self.archived, 'prod')
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.archived.active = True
        self.assertEqual(self._modes()[self.archived.name], 'prod')


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaOneEnvironmentMigration(ZatcaEstablishmentCase):
    """19.0.1.31.0 gives every branch the environment of its root."""

    def _run(self, script, version):
        spec = importlib.util.spec_from_file_location(script.stem.replace('-', '_'), script)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env.flush_all()
        migration.migrate(self.env.cr, version)
        self.env.flush_all()
        self.env.invalidate_all()

    def _migrate(self, version='19.0.1.29.0', *, with_identity=False):
        """The scripts in the order an upgrade runs them; ``with_identity`` when it also brings liwan_core to 19.0.1.26.0."""
        self._run(REFUSAL, version)
        if with_identity:
            self._run(IDENTITY_MIGRATION, '19.0.1.25.0')
        self._run(COPY, version)

    def test_every_branch_takes_the_environment_of_its_root(self):
        # The nested branch is in the environment of the root already.
        waiting, accepted = self._document(self.branch, chain_index=7), self._document(self.branch, state='sent', chain_index=6)
        for company in (self.company, self.nested):
            self._force(company, 'preprod')
        equal = self._document(self.nested, chain_index=5)
        self._certify(*self.establishment)
        self._migrate()
        self.assertEqual(self._modes(), self._all_in('preprod'))
        self.assertEqual(self._certified(), self.company | self.nested)
        self.assertEqual([document.move_id.l10n_sa_chain_index for document in (waiting, accepted, equal)], [0, 6, 5])
        self.assertEqual((waiting.state, waiting.liwan_zatca_environment), ('to_send', 'sandbox'))
        # A second run changes nothing, not even a certificate made since.
        self._certify(*self.establishment)
        self._migrate()
        self.assertEqual((self._modes(), self._certified()), (self._all_in('preprod'), self.establishment))
        self.assertEqual([document.move_id.l10n_sa_chain_index for document in (waiting, accepted, equal)], [0, 6, 5])

    def test_a_branch_in_production_under_a_root_that_is_not_stops_the_upgrade_and_is_named(self):
        self._force(self.archived, 'prod')
        self._force(self.branch, 'preprod')
        with self.assertRaisesRegex(UserError, rf'{self.archived.name} \(company {self.archived.id}\), branch of {self.company.name}') as refused:
            self._migrate()
        self.assertNotIn(f'company {self.branch.id}', str(refused.exception))
        self.assertEqual(self._modes()[self.branch.name], 'preprod')

    def _miss_identity(self):
        """The branches as they were before liwan_core 19.0.1.26.0: one without a number, one without a country as well."""
        self._force(self.company, 'preprod')
        self.env.cr.execute('UPDATE res_partner SET vat = NULL WHERE id = %s', [self.branch.partner_id.id])
        self.env.cr.execute('UPDATE res_partner SET vat = NULL, country_id = NULL WHERE id = %s', [self.archived.partner_id.id])
        self.env.invalidate_all()

    def assertMigrated(self, waiting):  # noqa: N802
        self.assertEqual(self._modes(), self._all_in('preprod'))
        self.assertFalse(self._certified())
        for branch in self.branches:
            self.assertEqual((branch.country_id, branch.vat), (self.company.country_id, self.company.vat), branch.name)
        self.assertEqual([document.move_id.l10n_sa_chain_index for document in waiting], [0, 0])

    def _waiting_in_both(self):
        self.archived.active = True
        waiting = [self._document(branch, chain_index=3) for branch in (self.branch, self.archived)]
        self.env.flush_all()
        self.archived.active = False
        self._certify(self.branch, self.archived)
        return waiting

    def test_an_upgrade_that_brings_the_identity_too_gives_every_branch_both(self):
        waiting = self._waiting_in_both()
        self._miss_identity()
        self._migrate(with_identity=True)
        self.assertMigrated(waiting)

    def test_a_rerun_after_the_refusal_leaves_no_branch_behind(self):
        """The refusal stops the upgrade with liwan_core already stored, so its own ``end-`` script never runs again."""
        waiting = self._waiting_in_both()
        self._miss_identity()
        self._force(self.nested, 'prod')
        with self.assertRaisesRegex(UserError, 'first move the root company to the ZATCA production environment'), self.env.cr.savepoint():
            self._migrate(with_identity=True)
        self._force(self.nested, 'sandbox')
        self._migrate()
        self.assertMigrated(waiting)

    def test_a_document_of_production_or_without_a_stamp_keeps_its_place_in_the_chain(self):
        documents = [self._document(self.branch, chain_index=8) for _stamp in range(3)]
        for document, stamp in zip(documents, (False, 'prod', 'sandbox')):
            document.liwan_zatca_environment = stamp
        self._force(self.company, 'preprod')
        self._migrate()
        self.assertEqual([document.move_id.l10n_sa_chain_index for document in documents], [8, 8, 0])

    def test_a_branch_in_the_environment_of_its_root_takes_the_identity_it_misses(self):
        self._waiting_in_both()
        self._miss_identity()
        for branch in self.branches:
            self._force(branch, 'preprod')
        self._migrate()
        for branch in self.branches:
            self.assertEqual((branch.country_id, branch.vat), (self.company.country_id, self.company.vat), branch.name)
        # No switch, so the certificates stay; and a branch equal to its root is not written again.
        self.assertEqual(self._certified(), self.branch | self.archived)
        with patch.object(type(self.company), 'write', autospec=True) as write:
            self._migrate()
        write.assert_not_called()

    def _other_price_mode(self):
        """The archived branch with booked journal items, another price mode than its root and no VAT number."""
        self.archived.active = True
        self._document(self.archived, state='sent')
        self.env.flush_all()
        self.archived.active = False
        other = 'tax_included' if self.company.account_price_include == 'tax_excluded' else 'tax_excluded'
        self.env.flush_all()
        self.env.cr.execute('UPDATE res_company SET account_price_include = %s WHERE id = %s', [other, self.archived.id])
        self.env.cr.execute('UPDATE res_partner SET vat = NULL WHERE id = %s', [self.archived.partner_id.id])
        self.env.invalidate_all()
        return other

    def test_a_branch_that_keeps_its_price_mode_takes_the_number_it_misses(self):
        other = self._other_price_mode()
        self._migrate()
        self.assertEqual((self.archived.account_price_include, self.archived.vat), (other, self.company.vat))

    def test_a_branch_that_cannot_move_with_its_price_mode_stops_the_upgrade_by_name(self):
        self._other_price_mode()
        self._force(self.company, 'preprod')
        with self.assertRaisesRegex(UserError, rf'price mode[\s\S]*{self.archived.name} \(company {self.archived.id}\)') as refused:
            self._run(REFUSAL, '19.0.1.29.0')
        self.assertNotIn(f'company {self.branch.id}', str(refused.exception))

    def test_a_fresh_install_has_nothing_to_copy(self):
        self._force(self.company, 'preprod')
        self._migrate(False)
        self.assertEqual(self._modes()[self.branch.name], 'sandbox')

    def test_an_invoice_of_the_environment_left_behind_can_be_issued_again(self):
        document = self._document(self.branch, chain_index=4)
        move = document.move_id
        self._force(self.company, 'preprod')
        self._migrate()
        move.button_draft()
        move.action_post()
        self.assertFalse(zatca_document(move))
