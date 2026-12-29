# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import INVOICES, PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused
from odoo.addons.liwan_finance.serializers.settings import dump_settings

SETTINGS = '/api/v1/finance/settings'
PROCESS = '/api/v1/finance/approval-processes/customer_invoice'
REVIEWER = 'finance_flow_reviewer'
POSTER = 'finance_flow_poster'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestFinanceApprovalFlow(LiwanFinanceWriteCase):

    def call(self, method, path, payload=None, status=200):
        response = self.api(method, path, json=payload or {})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def configure(self, **policy):
        revision = self.call('GET', SETTINGS)['revision']
        active = self.call('PATCH', SETTINGS, {'revision': revision, 'modules': {'approvals': True}})
        binding = self.call('POST', f'{PROCESS}/default', {'revision': active['revision']}, 201)
        self.process = binding['process']
        self.reviewer = self.user_with(REVIEWER, ['finance.invoices.read', 'finance.approvals.review'])
        self.settings = self.call('PATCH', SETTINGS, {
            'revision': self.call('GET', SETTINGS)['revision'],
            'policy': {'customer_invoice': {'approval': 'always', **policy}},
        })

    def submit(self):
        draft = self.create_invoice()
        self.invoice_url = f"{INVOICES}/{draft['id']}"
        self.flow = f'{self.invoice_url}/approval'
        response = self.call('POST', f'{self.flow}/submit', {
            'document_revision': draft['approval']['document_revision'],
        }, 201)
        self.assertEqual(response['approval']['status'], 'pending')
        return self.decision(response['approval'])

    @staticmethod
    def decision(summary):
        return {key: summary[key] for key in ('request_id', 'revision')}

    def test_three_actors_approve_a_draft_then_post_exactly_once(self):
        self.assertRefused(self.api('GET', PROCESS), 403, 'module_disabled')
        self.configure(segregation='create_approve_post')
        self.user_with(POSTER, ['finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post'])
        decision = self.submit()
        self.assertRefused(self.api('POST', f'{self.flow}/approve', json=decision), 403, 'forbidden')
        self.authenticate(REVIEWER, PASSWORD)
        self.assertIn('approve', self.call('GET', self.flow)['allowed_actions'])
        result = self.call('POST', f'{self.flow}/approve', decision)
        self.assertEqual((result['state'], result['approval']['status']), ('draft', 'approved'))
        self.assertTrue(result['approval']['frozen'])
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.assertRefused(self.api('POST', f'{self.invoice_url}/post', json={}), 403, 'segregation_violation')
        self.authenticate(POSTER, PASSWORD)
        self.assertIsNone(self.call('GET', self.flow)['events'])
        self.assertEqual(self.call('POST', f'{self.invoice_url}/post')['state'], 'posted')
        self.assertEqual(self.env['liwan.operation.request'].browse(decision['request_id']).execution_count, 1)

    def test_an_approval_submitted_in_arabic_is_approved_and_posted_in_english(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.env['account.chart.template']._load_translations(langs=['ar_001'], companies=self.company)
        self.partner.country_id = self.env.ref('base.sa')
        self.configure()
        self.opener.headers['X-Liwan-Ui-Locale'] = 'ar'
        decision = self.submit()
        position = self.env['liwan.operation.request'].browse(decision['request_id']).finance_move_id.fiscal_position_id
        self.assertNotEqual(position.with_context(lang='ar_001').name, position.with_context(lang='en_US').name)
        self.authenticate(REVIEWER, PASSWORD)
        self.opener.headers['X-Liwan-Ui-Locale'] = 'en'
        self.assertEqual(self.call('POST', f'{self.flow}/approve', decision)['approval']['status'], 'approved')
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.opener.headers['X-Liwan-Ui-Locale'] = 'en'
        self.assertEqual(self.call('POST', f'{self.invoice_url}/post')['state'], 'posted')

    def test_published_stages_are_snapshots_and_decisions_require_current_revision(self):
        self.configure()
        editor = f'{PROCESS}/editor'
        process_id = self.process['id']
        options = self.call('GET', f'{editor}/resolvers')
        self.assertEqual([item['key'] for item in options['items']], ['finance_reviewers'])
        steps = [{'name': label, 'reviewer_ids': [self.reviewer.id]} for label in ('Check', 'Confirm')]
        changes = {'process_id': process_id, 'revision': self.process['revision'], 'name': 'Two', 'steps': steps}
        updated = self.call('PATCH', editor, changes)
        self.assertEqual(updated, self.call('GET', f'{editor}?process_id={process_id}'))
        self.assertRefused(self.api('PATCH', editor, json=changes), 409, 'conflict')
        self.assertEqual(self.api('DELETE', f'{PROCESS}/{process_id}', json={'revision': updated['revision']}).status_code, 422)
        first = self.submit()
        self.call('PATCH', editor, {**changes, 'revision': updated['revision'], 'steps': steps[:1]})
        self.authenticate(REVIEWER, PASSWORD)
        pending = self.call('POST', f'{self.flow}/approve', first)['approval']
        self.assertEqual(pending['status'], 'pending')
        self.assertEqual(pending['process_revision'], updated['revision'])
        self.assertRefused(self.api('POST', f'{self.flow}/approve', json=first), 409, 'conflict')
        done = self.call('POST', f'{self.flow}/approve', self.decision(pending))['approval']
        self.assertEqual([step['status'] for step in done['steps']], ['approved', 'approved'])
        self.assertEqual([event['kind'] for event in done['events']], ['submitted', 'approved', 'approved', 'executed'])

    def test_reject_resubmit_and_withdraw_never_revive_an_old_stamp(self):
        self.configure()
        first = self.submit()
        self.authenticate(REVIEWER, PASSWORD)
        reject = f'{self.flow}/reject'
        self.assertRefused(self.api('POST', reject, json={**first, 'comment': ' '}), 422, 'invalid')
        rejected = self.call('POST', reject, {**first, 'comment': 'Wrong amount'})['approval']
        self.assertFalse(rejected['frozen'])
        self.assertEqual(rejected['status'], 'rejected')
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.call('PATCH', self.invoice_url, {'invoice_date': '2026-10-19'})
        draft = self.call('GET', self.flow)
        second = self.call('POST', f'{self.flow}/submit', {'document_revision': draft['document_revision']}, 201)['approval']
        self.assertNotEqual(first['request_id'], second['request_id'])
        self.authenticate(REVIEWER, PASSWORD)
        self.assertRefused(self.api('POST', f'{self.flow}/approve', json=first), 404, 'not_found')
        done = self.call('POST', f'{self.flow}/approve', self.decision(second))['approval']
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.assertRefused(self.api('PATCH', self.invoice_url, json={'invoice_date': '2026-10-20'}), 422, 'approval_frozen')
        released = self.call('POST', f'{self.flow}/withdraw', {**self.decision(done), 'reason': 'Correct date'})['approval']
        self.assertFalse(released['frozen'])
        self.assertEqual(released['status'], 'withdrawn')
        self.assertEqual(self.env['liwan.operation.request'].browse(done['request_id']).state, 'done')
        self.assertRefused(self.api('POST', f'{self.invoice_url}/post', json={}), 422, 'approval_required')

    def test_ordinary_operations_and_tier_routes_cannot_access_bound_requests(self):
        self.configure()
        decision = self.submit()
        request = self.env['liwan.operation.request'].browse(decision['request_id'])
        review = request.review_ids
        ordinary = request.with_user(self.reviewer).with_company(self.company)
        self.assertFalse(ordinary.search([('id', '=', request.id)]))
        self.assertFalse(review.with_env(ordinary.env).search([('id', '=', review.id)]))
        with self.assertRaises(AccessError):
            ordinary.action_return(decision['revision'], 'Unapproved channel')
        with self.assertRaises(AccessError):
            ordinary.action_approve(decision['revision'])
        with self.assertRaises(UserError):
            ordinary.export_data(['name', 'stage_snapshot'])
        with self.assertRaises(AccessError):
            ordinary.read(['stage_snapshot'])
        with self.assertRaises(AccessError):
            review.with_env(ordinary.env).write({'status': 'approved'})
        with self.assertRaises(AccessError):
            ordinary.env['ir.attachment'].create({'name': 'file', 'res_model': request._name, 'res_id': request.id})
        self.assertEqual(request.state, 'pending')
        self.call('POST', f'{self.flow}/withdraw', {**decision, 'reason': 'Replace draft'})
        self.assertEqual(self.call('GET', self.flow)['status'], 'withdrawn')

    def test_finance_only_acl_does_not_expose_generic_processes(self):
        self.configure()
        submitter = self.user_with('approval_submitter_only', ['finance.invoices.read', 'finance.invoices.manage'])
        reviewer = self.user_with('service_reviewer', ['operations.requests.read', 'operations.requests.review'])
        process = self.env['liwan.operation.process']._operations_seed(self.company, {
            'name': 'Unrelated process', 'execution_kind': 'approval',
        }, [{'name': 'Check', 'reviewer_ids': [reviewer.id]}])
        self.assertTrue(process.with_user(reviewer).search([('id', '=', process.id)]))
        self.assertFalse(process.with_user(submitter).search([('id', '=', process.id)]))

    def test_disable_releases_pending_and_approved_while_preserving_evidence(self):
        self.configure()
        first = self.submit()
        self.authenticate(REVIEWER, PASSWORD)
        self.call('POST', f'{self.flow}/approve', first)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        second = self.submit()
        self.call('PATCH', SETTINGS, {'revision': self.settings['revision'], 'modules': {'approvals': False}})
        requests = self.env['liwan.operation.request'].browse([first['request_id'], second['request_id']])
        self.assertEqual(requests.mapped('state'), ['done', 'withdrawn'])
        self.assertFalse(requests.finance_move_id.liwan_approval_request_id)
        self.assertRefused(self.api('GET', self.flow), 403, 'module_disabled')

    def test_attachments_freeze_with_the_draft_until_its_approval_is_released(self):
        self.configure()
        draft = self.create_invoice()
        path = f"{INVOICES}/{draft['id']}/approval"
        attachments = self.env['ir.attachment'].with_user(self.manager).with_company(self.company)
        vals = {'name': 'receipt.txt', 'raw': b'receipt', 'res_model': 'account.move', 'res_id': draft['id']}
        receipt = attachments.create(vals)
        other = attachments.create({**vals, 'res_id': self.create_invoice()['id']})
        revision = self.call('GET', path)['document_revision']
        approval = self.call('POST', f'{path}/submit', {'document_revision': revision}, 201)['approval']
        for state in ('pending', 'approved'):
            self.assertEqual(approval['status'], state)
            for mutate in (lambda: attachments.create(vals), lambda: receipt.write({'raw': b'changed'}),
                           lambda: receipt.write({'res_id': other.res_id}), lambda: other.write({'res_id': draft['id']}), receipt.unlink):
                with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
                    mutate()
                self.assertEqual(caught.exception.code, 'approval_frozen')
            if state == 'pending':
                self.authenticate(REVIEWER, PASSWORD)
                approval = self.call('POST', f'{path}/approve', self.decision(approval))['approval']
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.call('POST', f'{path}/withdraw', {**self.decision(approval), 'reason': 'Replace receipt'})
        receipt.write({'raw': b'changed'})
        self.assertEqual(receipt.raw, b'changed')
        receipt.unlink()

    def test_named_stage_cannot_gain_approval_from_the_requester_or_a_revoked_grant(self):
        self.configure()
        payload = {'process_id': self.process['id'], 'revision': self.process['revision'], 'name': 'Check',
                   'steps': [{'name': 'Check', 'reviewer_ids': [self.manager.id, self.reviewer.id]}]}
        self.call('PATCH', f'{PROCESS}/editor', payload)
        decision = self.submit()
        self.env['liwan.access.service']._liwan_replace_assignments(self.reviewer, [])
        self.authenticate(REVIEWER, PASSWORD)
        self.assertRefused(self.api('POST', f'{self.flow}/approve', json=decision), 403, 'forbidden')
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        draft = self.create_invoice()
        submit = f"{INVOICES}/{draft['id']}/approval/submit"
        self.assertRefused(self.api('POST', submit, json={
            'document_revision': draft['approval']['document_revision'],
        }), 422, 'invalid')
        self.assertFalse(self.env['account.move'].browse(draft['id']).liwan_approval_request_id)

    def publish_named_review(self):
        self.process = self.call('PATCH', f'{PROCESS}/editor', {
            'process_id': self.process['id'], 'revision': self.process['revision'], 'name': 'Named review',
            'steps': [{'name': 'Review', 'reviewer_ids': [self.reviewer.id]}],
        })

    def test_new_branch_does_not_require_parent_reviewers(self):
        self.configure()
        self.publish_named_review()
        branch = self.env['res.company'].create({'name': 'New branch', 'parent_id': self.company.id})
        row = self.env['liwan.finance.settings']._liwan_row(branch)
        self.assertFalse(row.module_approvals)
        self.assertEqual(row.branch_policy, 'inherit_parent')

    def test_different_currency_defaults_to_own_when_the_installation_allows_it(self):
        companies = self.env['res.company']
        values = {'name': 'New USD', 'parent_id': self.company.id, 'currency_id': self.env.ref('base.USD').id}
        # CE requires shared currency. Exercise the Finance fallback for a non-delegated currency separately.
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            companies.create(dict(values))
        delegated = [key for key in companies._get_company_root_delegated_field_names() if key != 'currency_id']
        with patch.object(type(companies), '_get_company_root_delegated_field_names', return_value=delegated):
            branch = companies.create(values)
            self.assertEqual(branch.currency_id, self.env.ref('base.USD'))
            row = self.env['liwan.finance.settings']._liwan_row(branch)
            self.assertFalse(row.module_approvals)
            self.assertEqual(row.branch_policy, 'own')

    def test_parent_edit_skips_disabled_and_archived_branches_even_with_named_review(self):
        disabled, archived = self.env['res.company'].create([
            {'name': name, 'parent_id': self.company.id} for name in ('Disabled', 'Archived')
        ])
        self.env['liwan.finance.settings']._liwan_row(archived).module_approvals = True
        self.env.flush_all()
        archived.active = False
        self.configure()
        self.publish_named_review()
        self.call('PATCH', SETTINGS, {
            'revision': self.settings['revision'], 'policy': {'customer_invoice': {'threshold': 20}},
        })
        self.assertFalse(self.env['liwan.operation.process'].search([
            ('company_id', 'in', (disabled | archived).ids), ('finance_source_id', '=', self.process['id']),
        ]))

    def submit_in_branch(self):
        self.configure()
        branch = self.env['res.company'].create({'name': 'Approval branch', 'parent_id': self.company.id})
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.ids)])
        self.partner.with_company(branch).write({
            'property_account_receivable_id': accounts.filtered(lambda a: a.account_type == 'asset_receivable')[:1].id,
            'property_account_payable_id': accounts.filtered(lambda a: a.account_type == 'liability_payable')[:1].id,
        })
        invoice = self.env['account.move'].with_company(branch).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_date': '2026-10-18', 'invoice_date_due': '2026-10-18',
            'invoice_line_ids': [Command.create({
                'name': 'Maintenance', 'quantity': 1, 'price_unit': 400,
                'account_id': accounts.filtered(lambda a: a.account_type == 'income')[:1].id,
            })],
        })
        path = f'{INVOICES}/{invoice.id}/approval'
        self.assertRefused(self.api('GET', path), 404, 'not_found')
        for user in (self.manager, self.reviewer):
            user.company_ids = [Command.link(branch.id)]
            self.env['liwan.access.assignment']._liwan_access_create({
                'user_id': user.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id,
                'company_id': branch.id,
            })
        local = self.env['liwan.finance.settings'].with_company(branch).with_user(self.manager)._liwan_current()
        local._liwan_apply(local.revision, modules={'approvals': True})
        draft = self.call('GET', path)
        submitted = self.call('POST', f'{path}/submit', {'document_revision': draft['document_revision']}, 201)['approval']
        return branch, path, submitted

    def test_parent_setup_authority_cannot_withdraw_another_users_branch_approval(self):
        branch, path, submitted = self.submit_in_branch()
        user = self.user_with('parent_setup', ['finance.setup.read', 'finance.setup.manage'])
        user.company_ids = [Command.link(branch.id)]
        role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
            'key': 'branch_biller', 'name_ar': 'مسؤول فواتير الفرع',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ['finance.invoices.read', 'finance.invoices.manage']),
            ]).ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': user.id, 'role_id': role.id, 'company_id': branch.id,
        })
        self.authenticate(user.login, PASSWORD)
        result = self.call('GET', path)
        self.assertEqual(result['status'], 'pending')
        self.assertNotIn('withdraw', result['allowed_actions'])
        self.assertIsNone(result['request_id'])
        self.assertRefused(self.api('POST', f'{path}/withdraw', json={
            **self.decision(submitted), 'reason': 'Not my branch',
        }), 403, 'forbidden')

    def test_parent_publishes_each_version_locally_and_reviewer_decides_the_submitted_version(self):
        branch, path, submitted = self.submit_in_branch()
        saved = self.env['liwan.operation.request'].browse(submitted['request_id'])
        self.assertEqual(saved.process_id.company_id, branch)
        self.assertEqual(saved.process_id.finance_source_id.id, self.process['id'])
        settings = self.env['liwan.finance.settings'].with_company(branch)
        snapshot = dump_settings(settings, *settings._liwan_snapshot(), True)
        self.assertEqual(snapshot['policy']['customer_invoice']['process_id'], saved.process_id.id)
        changes = {
            'process_id': self.process['id'], 'revision': self.process['revision'], 'name': 'New policy',
            'steps': [{'name': 'Second version', 'reviewer_ids': [], 'resolver': 'finance_reviewers'}],
        }
        edited = self.call('PATCH', f'{PROCESS}/editor', changes)
        copies = self.env['liwan.operation.process'].search([
            ('company_id', '=', branch.id), ('finance_source_id', '=', self.process['id']),
        ], order='finance_source_revision')
        self.assertEqual(copies.mapped('finance_source_revision'), [self.process['revision'], edited['revision']])
        self.assertEqual(saved.process_id, copies[:1])
        self.authenticate(REVIEWER, PASSWORD)
        approved = self.call('POST', f'{path}/approve', self.decision(submitted))['approval']
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(approved['steps'], [{**submitted['steps'][0], 'status': 'approved'}])

    def test_revoked_reviewers_and_unrelated_readers_do_not_see_private_comments(self):
        self.configure()
        decision = self.submit()
        reader = self.user_with('approval_reader', ['finance.invoices.read'])
        self.authenticate(REVIEWER, PASSWORD)
        rejected = self.call('POST', f'{self.flow}/reject', {**decision, 'comment': 'Private review comment'})
        self.assertEqual(rejected['approval']['events'][-1]['comment'], 'Private review comment')
        role = self.env['liwan.access.assignment'].search([('user_id', '=', reader.id)], limit=1).role_id
        self.env['liwan.access.service']._liwan_replace_assignments(self.reviewer, [{
            'role_id': role.id, 'company_id': self.company.id,
        }])
        for login in (REVIEWER, reader.login):
            self.authenticate(login, PASSWORD)
            summary = self.call('GET', self.flow)
            self.assertEqual(summary['status'], 'rejected')
            for key in ('steps', 'events', 'request_id', 'revision', 'cycle', 'process_revision'):
                self.assertIsNone(summary[key])

    def test_defaults_and_editor_reject_stale_or_cross_kind_bindings(self):
        self.configure()
        self.assertRefused(self.api('POST', f'{PROCESS}/default', json={'revision': self.settings['revision']}), 409, 'conflict')
        other = '/api/v1/finance/approval-processes/vendor_bill'
        self.assertRefused(self.api('GET', f"{other}/editor?process_id={self.process['id']}"), 404, 'not_found')
        self.assertRefused(self.api('POST', f'{other}/default', json={'revision': 0}), 409, 'conflict')
        self.assertIsNone(self.call('GET', other)['process'])
        unbound = self.call('PATCH', SETTINGS, {
            'revision': self.settings['revision'], 'policy': {'customer_invoice': {'approval': 'off', 'process_id': None}},
        })
        self.assertIsNone(unbound['policy']['customer_invoice']['process_id'])
        archived = self.call('DELETE', f"{PROCESS}/{self.process['id']}", {'revision': self.process['revision']})
        self.assertEqual(archived['processes'], [])
