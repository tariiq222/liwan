# Part of Odoo. See LICENSE file for full copyright and licensing details.
import ast
from pathlib import Path
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import Command
from odoo.tests import tagged

from .common import MANAGER_PASSWORD
from .oca_common import ASSETS, LiwanFinanceOcaCase
from .write_common import INVOICES, PASSWORD, PAYMENTS, LiwanFinanceWriteCase

ENTRIES = '/api/v1/finance/entries'


class KeyedPost:

    def send(self, path, body, key=None):
        headers = {'Content-Type': 'application/json', **({'Idempotency-Key': key} if key else {})}
        return self.url_open(path, json=body, headers=headers, method='POST')


def _decorators(method):
    """Decorator names and nodes, for both bare and called decorators."""
    result = {}
    for decorator in method.decorator_list:
        symbol = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(symbol, ast.Name):
            result[symbol.id] = decorator
        elif isinstance(symbol, ast.Attribute):
            result[symbol.attr] = decorator
    return result


def _uses_idempotency(method, methods, visited):
    """Follow local controller calls, including routes that gate before calling a decorated helper."""
    if method.name in visited:
        return False
    visited.add(method.name)
    if 'idempotent' in _decorators(method):
        return True
    return any(
        _uses_idempotency(methods[node.func.attr], methods, visited)
        for node in ast.walk(method)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name) and node.func.value.id == 'self'
        and node.func.attr in methods
    )


def _idempotent_route_capabilities(source):
    for controller in ast.parse(source).body:
        if not isinstance(controller, ast.ClassDef):
            continue
        methods = {node.name: node for node in controller.body if isinstance(node, ast.FunctionDef)}
        for method in methods.values():
            decorators = _decorators(method)
            if 'route' in decorators and 'requires_capability' in decorators and _uses_idempotency(method, methods, set()):
                yield from map(ast.literal_eval, decorators['requires_capability'].args)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceIdempotency(KeyedPost, LiwanFinanceWriteCase):

    def receipt(self, **overrides):
        return {
            'payment_type': 'inbound', 'partner_id': self.partner.id, 'amount': 300, 'payment_date': '2026-10-19',
            'journal_id': self.bank.id, **overrides,
        }

    def count(self, model):
        return self.env[model].search_count([('company_id', '=', self.company.id)])

    def count_entries(self):
        return self.env['account.move'].search_count([
            ('company_id', '=', self.company.id), ('move_type', '=', 'entry'),
        ])

    def entry_body(self):
        """A balanced 500 SAR manual entry in the first company."""
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.id)])
        expense = accounts.filtered(lambda account: account.account_type == 'expense')[:1]
        income = accounts.filtered(lambda account: account.account_type == 'income')[:1]
        return {
            'journal_id': self._journal(self.company, 'general').id,
            'date': '2026-10-18',
            'ref': 'REPLAY-ENTRY-1',
            'lines': [
                {'account_id': expense.id, 'name': 'Rent', 'debit': 500},
                {'account_id': income.id, 'name': 'Rent', 'credit': 500},
            ],
        }

    def branch_replay_fixture(self):
        branch = self.env['res.company'].create({'name': 'Replay Branch', 'parent_id': self.company.id})
        self.env.cr.flush()  # stock gives the branch its own journals here, and the ZATCA format with them
        self._unlink_zatca(branch)
        self.manager.company_ids = [Command.set((self.company | branch).ids)]
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.ids)])
        self.partner.with_company(branch).write({
            'property_account_receivable_id': accounts.filtered(lambda account: account.account_type == 'asset_receivable')[:1].id,
            'property_account_payable_id': accounts.filtered(lambda account: account.account_type == 'liability_payable')[:1].id,
        })
        invoice = self.env['account.move'].with_company(branch).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_date': '2026-10-18', 'invoice_date_due': '2026-10-18',
            'invoice_line_ids': [Command.create({
                'name': 'Replay branch consulting', 'quantity': 1, 'price_unit': 1000,
                'account_id': accounts.filtered(lambda account: account.account_type == 'income')[:1].id,
            })],
        })
        invoice.action_post()
        journal = self.env['account.journal'].with_company(branch).create({
            'name': 'Replay Branch Bank', 'code': 'RPLY', 'type': 'bank', 'company_id': branch.id,
        })
        reader = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
            'key': 'replay_branch_reader', 'name_ar': 'Branch replay reader',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ['finance.invoices.read', 'finance.payments.read']),
            ]).ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': reader.id, 'company_id': branch.id,
        })
        assignments = {}
        for kind in ('payments', 'invoices', 'entries'):
            keys = [f'finance.{kind}.manage', f'finance.{kind}.read', 'finance.invoices.read']
            if kind == 'payments':
                keys.append('finance.payments.post')
            role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
                'key': f'replay_branch_{kind}_manager', 'name_ar': f'Branch {kind} manager',
                'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                    ('key', 'in', keys),
                ]).ids)],
            })
            assignments[kind] = self.env['liwan.access.assignment']._liwan_access_create({
                'user_id': self.manager.id, 'role_id': role.id, 'company_id': branch.id,
            })
        return branch, invoice, journal, assignments

    def assert_replay_forbidden(self, response):
        self.assertEqual((response.status_code, response.json().get('code')), (403, 'forbidden'), response.text)
        self.assertEqual(set(response.json()) - {'code', 'message'}, set())

    def test_authorized_branch_payment_replay_does_not_repeat_action(self):
        branch, invoice, journal, _assignments = self.branch_replay_fixture()
        payload = {'invoice_ids': invoice.ids, 'amount': invoice.amount_residual,
                   'payment_date': '2026-10-19', 'journal_id': journal.id}
        key = 'authorized-branch-payment'
        before = self.env['account.payment'].search_count([('company_id', '=', branch.id)])
        first = self.send(PAYMENTS, payload, key)
        self.assertEqual(first.status_code, 201, first.text)
        replay = self.send(PAYMENTS, payload, key)
        self.assertEqual((replay.status_code, replay.json()), (201, first.json()))
        self.assertEqual(self.env['account.payment'].search_count([('company_id', '=', branch.id)]), before + 1)
        self.assertEqual(self.env['liwan.finance.idempotency'].search_count([('key', '=', key)]), 1)

    def test_branch_payment_replay_revocation_and_restoration(self):
        branch, invoice, journal, assignments = self.branch_replay_fixture()
        payload = {'invoice_ids': invoice.ids, 'amount': invoice.amount_residual,
                   'payment_date': '2026-10-19', 'journal_id': journal.id, 'memo': 'private replay memo'}
        key = 'branch-payment-replay'
        before = self.env['account.payment'].search_count([('company_id', '=', branch.id)])
        first = self.send(PAYMENTS, payload, key)
        self.assertEqual(first.status_code, 201, first.text)
        replay = self.send(PAYMENTS, payload, key)
        self.assertEqual((replay.status_code, replay.json()), (201, first.json()))
        claim = self.env['liwan.finance.idempotency'].search([('key', '=', key)])
        self.assertEqual(len(claim), 1)
        snapshot = (claim.id, claim.user_id.id, claim.request_hash, claim.status, claim.body)
        self.assertEqual(self.env['account.payment'].search_count([('company_id', '=', branch.id)]), before + 1)
        payment_role = assignments['payments'].role_id
        assignments['payments']._liwan_access_unlink()
        denied = self.send(PAYMENTS, payload, key)
        self.assert_replay_forbidden(denied)
        self.assertNotIn('private replay memo', denied.text)
        self.assertNotIn(invoice.name, denied.text)
        self.assertNotRegex(denied.text, rf'(?<!\d){first.json()["id"]}(?!\d)')
        self.assertNotRegex(denied.text, rf'(?<!\d){invoice.id}(?!\d)')
        self.assertNotIn(str(payload['amount']), denied.text)
        claim.invalidate_recordset()
        self.assertEqual((claim.id, claim.user_id.id, claim.request_hash, claim.status, claim.body), snapshot)
        self.assertEqual(self.env['account.payment'].search_count([('company_id', '=', branch.id)]), before + 1)
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': payment_role.id, 'company_id': branch.id,
        })
        restored = self.send(PAYMENTS, payload, key)
        self.assertEqual((restored.status_code, restored.json()), (201, first.json()))
        self.assertEqual(self.env['account.payment'].search_count([('company_id', '=', branch.id)]), before + 1)
        self.assertEqual(self.env['liwan.finance.idempotency'].search_count([('key', '=', key)]), 1)

    def test_branch_note_replay_refuses_after_manage_grant_revoked(self):
        branch, invoice, _journal, assignments = self.branch_replay_fixture()
        responses = []
        for action in ('credit-note', 'debit-note'):
            path = f'{INVOICES}/{invoice.id}/{action}'
            key = f'branch-{action}-replay'
            first = self.send(path, {}, key)
            self.assertEqual(first.status_code, 201, first.text)
            responses.append((path, key, first.json()))
        assignments['invoices']._liwan_access_unlink()
        for path, key, body in responses:
            with self.subTest(path=path):
                denied = self.send(path, {}, key)
                self.assert_replay_forbidden(denied)
                self.assertNotIn(invoice.name, denied.text)
                self.assertEqual(self.env['liwan.finance.idempotency'].search_count([('key', '=', key)]), 1)
                self.assertTrue(self.env['account.move'].browse(body['id']).exists())
        self.assertEqual(self.manager.company_id, self.company)
        self.assertIn(branch, self.manager.company_ids)

    def assert_hidden_payment_reference_refuses_replay(self, model):
        _branch, invoice, journal, _assignment = self.branch_replay_fixture()
        payload = {'invoice_ids': invoice.ids, 'amount': invoice.amount_residual,
                   'payment_date': '2026-10-19', 'journal_id': journal.id, 'memo': 'hidden replay memo'}
        key = 'hidden-reference-replay'
        first = self.send(PAYMENTS, payload, key)
        self.assertEqual(first.status_code, 201, first.text)
        record_id = first.json()['id'] if model == 'account.payment' else invoice.id
        self.env['ir.rule'].create({
            'name': 'Hide replay reference', 'model_id': self.env['ir.model']._get(model).id,
            'domain_force': repr([('id', '!=', record_id)]),
        })
        scoped = self.env[model].with_user(self.manager).with_context(
            allowed_company_ids=(self.company | invoice.company_id).ids,
        )
        self.assertFalse(scoped.search([('id', '=', record_id)]))
        denied = self.send(PAYMENTS, payload, key)
        self.assert_replay_forbidden(denied)
        self.assertNotIn('hidden replay memo', denied.text)
        self.assertEqual(self.env['liwan.finance.idempotency'].search_count([('key', '=', key)]), 1)

    def test_payment_replay_refuses_when_payment_becomes_invisible(self):
        self.assert_hidden_payment_reference_refuses_replay('account.payment')

    def test_payment_replay_refuses_when_invoice_becomes_invisible(self):
        self.assert_hidden_payment_reference_refuses_replay('account.move')

    def test_new_branch_payment_denied_without_manage_grant_leaves_no_claim(self):
        branch, invoice, journal, assignments = self.branch_replay_fixture()
        payload = {'invoice_ids': invoice.ids, 'amount': invoice.amount_residual,
                   'payment_date': '2026-10-19', 'journal_id': journal.id, 'memo': 'denied delivery memo'}
        assignments['payments']._liwan_access_unlink()
        before = self.env['account.payment'].search_count([('company_id', '=', branch.id)])
        for key in (None, 'denied-branch-delivery'):
            with self.subTest(key=key):
                denied = self.send(PAYMENTS, payload, key)
                self.assert_replay_forbidden(denied)
                self.assertEqual(self.env['account.payment'].search_count([('company_id', '=', branch.id)]), before)
                self.assertEqual(self.env['liwan.finance.idempotency'].search_count([('key', '=', 'denied-branch-delivery')]), 0)

    def test_unguarded_route_replay_after_grant_loss_gets_no_stored_answer(self):
        """An unguarded keyed route returns nothing on a replay whose claim the caller may no longer see.

        The entry route declares no replay guard, so a matched replay would answer the stored body without reading the
        record. The claim row is visible only in the companies of the capability scope, so once the grant in the working
        company is gone the claim is invisible: the request is treated as a first delivery, and the store's unique key
        refuses the claim it tries to insert. The refusal carries the code and message only, never the stored answer.
        """
        branch, _invoice, _journal, _assignments = self.branch_replay_fixture()
        body = self.entry_body()
        key = 'unguarded-entry-replay'
        before = self.count_entries()
        first = self.send(ENTRIES, body, key)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(self.count_entries(), before + 1)
        claim = self.env['liwan.finance.idempotency'].search([('key', '=', key)])
        self.assertEqual((len(claim), claim.company_id), (1, self.company))
        snapshot = (claim.id, claim.user_id.id, claim.request_hash, claim.status, claim.body)
        self.env['liwan.access.assignment'].search([
            ('user_id', '=', self.manager.id), ('company_id', '=', self.company.id),
        ])._liwan_access_unlink()
        service = self.env(user=self.manager)['liwan.access.service']
        self.assertFalse(service._liwan_has_capability(self.manager, 'finance.entries.manage', company=self.company))
        self.assertTrue(service._liwan_has_capability(self.manager, 'finance.entries.manage', company=branch))
        self.assertEqual(self.manager.company_id, self.company)
        self.assertIn(branch, self.manager.company_ids)
        denied = self.send(ENTRIES, body, key)
        self.assertRefused(denied, 409, 'duplicate_request')
        self.assertEqual(set(denied.json()) - {'code', 'message'}, set())
        created = first.json()
        self.assertIsNone(created['name'])
        self.assertNotIn(created['ref'], denied.text)
        self.assertNotIn(created['journal']['name'], denied.text)
        self.assertNotRegex(denied.text, rf'(?<!\d){created["id"]}(?!\d)')
        self.assertNotIn(str(created['amount_total']), denied.text)
        claim.invalidate_recordset()
        self.assertEqual((claim.id, claim.user_id.id, claim.request_hash, claim.status, claim.body), snapshot)
        self.assertEqual(self.count_entries(), before + 1)
        self.assertEqual(self.env['liwan.finance.idempotency'].search_count([('key', '=', key)]), 1)

    def test_a_repeated_receipt_is_created_once_and_answered_the_same(self):
        before = self.count('account.payment')
        first = self.send(f'{PAYMENTS}/standalone', self.receipt(), 'receipt-0001')
        second = self.send(f'{PAYMENTS}/standalone', self.receipt(), 'receipt-0001')
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        self.assertEqual(first.json(), second.json())
        self.assertEqual(self.count('account.payment') - before, 1)

    def test_without_a_key_every_request_creates(self):
        before = self.count('account.payment')
        for _ in range(2):
            self.assertEqual(self.send(f'{PAYMENTS}/standalone', self.receipt()).status_code, 201)
        self.assertEqual(self.count('account.payment') - before, 2)

    def test_a_repeated_invoice_and_invoice_payment_are_created_once(self):
        before = self.count('account.move')
        first = self.send(INVOICES, self.invoice_body(), 'invoice-0001')
        second = self.send(INVOICES, self.invoice_body(), 'invoice-0001')
        self.assertEqual(first.json()['id'], second.json()['id'])
        self.assertEqual(self.count('account.move') - before, 1)
        invoice = self.post_invoice(first.json()['id'])
        paid = [self.send(PAYMENTS, self.pay_body([invoice]), 'pay-invoice-0001') for _ in range(2)]
        self.assertEqual([item.status_code for item in paid], [201, 201])
        self.assertEqual(paid[0].json()['id'], paid[1].json()['id'])
        self.assertEqual(self.env['account.payment'].search_count([('memo', 'like', invoice['name'])]), 1)

    def test_a_repeated_credit_note_and_debit_note_are_created_once(self):
        invoice = self.posted_invoice()
        for action, origin in (('credit-note', 'reversed_entry_id'), ('debit-note', 'debit_origin_id')):
            with self.subTest(action=action):
                path = f'{INVOICES}/{invoice["id"]}/{action}'
                before = self.env['account.move'].search_count([(origin, '=', invoice['id'])])
                first = self.send(path, {}, f'{action}-key-1')
                second = self.send(path, {}, f'{action}-key-1')
                self.assertEqual((first.status_code, second.status_code), (201, 201), first.text)
                self.assertEqual(first.json(), second.json())
                self.assertEqual(self.env['account.move'].search_count([(origin, '=', invoice['id'])]), before + 1)

    def test_a_replay_needs_the_capability_of_the_route(self):
        """A caller who lost the capability cannot read back, through its old key, what an earlier request created."""
        clerk = self.user_with('finance_idem_clerk', ['finance.invoices.manage', 'finance.invoices.read', 'finance.bank.read', 'finance.bank.manage'])
        invoice = self.posted_invoice()
        path = f'{INVOICES}/{invoice["id"]}/credit-note'
        self.authenticate(clerk.login, PASSWORD)
        self.assertEqual(self.send(path, {}, 'revoked-key-1').status_code, 201)
        self.user_with('finance_idem_clerk_bank', ['finance.bank.read', 'finance.bank.manage'])
        self.env['liwan.access.service']._liwan_replace_assignments(clerk, [{
            'role_id': self.env['liwan.access.role'].search([('key', '=', 'finance_idem_clerk_bank')]).id,
            'company_id': self.company.id,
        }])
        # A role change ends the user's sessions; the replay comes from a new one.
        self.authenticate(clerk.login, PASSWORD)
        replay = self.send(path, {}, 'revoked-key-1')
        self.assertEqual(replay.status_code, 403, replay.text)
        self.assertNotIn('"id"', replay.text)

    def test_the_same_key_for_another_body_route_or_user_is_refused(self):
        self.send(f'{PAYMENTS}/standalone', self.receipt(), 'shared-key-1')
        changed = self.send(f'{PAYMENTS}/standalone', self.receipt(amount=301), 'shared-key-1')
        self.assertRefused(changed, 422, 'idempotency_key_reused')
        elsewhere = self.send(INVOICES, self.invoice_body(), 'shared-key-1')
        self.assertRefused(elsewhere, 422, 'idempotency_key_reused')

    def test_a_refused_request_leaves_no_key_so_the_corrected_one_goes_through(self):
        refused = self.send(f'{PAYMENTS}/standalone', self.receipt(amount=0), 'retry-key-01')
        self.assertRefused(refused, 422, 'invalid', 'amount')
        self.assertEqual(self.env['liwan.finance.idempotency'].search_count([('key', '=', 'retry-key-01')]), 0)
        self.assertEqual(self.send(f'{PAYMENTS}/standalone', self.receipt(), 'retry-key-01').status_code, 201)

    def test_claim_uniqueness_race_returns_duplicate_request(self):
        store_type = type(self.env['liwan.finance.idempotency'])
        with patch.object(store_type, 'create', side_effect=IntegrityError('duplicate claim')):
            response = self.send(f'{PAYMENTS}/standalone', self.receipt(), 'racing-claim-key')
        self.assertRefused(response, 409, 'duplicate_request')
        self.assertEqual(self.env['liwan.finance.idempotency'].search_count([('key', '=', 'racing-claim-key')]), 0)

    def test_a_malformed_key_is_refused(self):
        for key in ('short', 'has space in it', 'x' * 129, 'ünïcode-key-1'):
            with self.subTest(key=key):
                self.assertRefused(self.send(f'{PAYMENTS}/standalone', self.receipt(), key), 422, 'invalid', 'Idempotency-Key')

    def test_keys_are_per_company_and_expire(self):
        self.send(f'{PAYMENTS}/standalone', self.receipt(), 'expiring-key-1')
        row = self.env['liwan.finance.idempotency'].search([('key', '=', 'expiring-key-1')])
        self.assertEqual(row.company_id, self.company)
        self.env.cr.execute("UPDATE liwan_finance_idempotency SET create_date = now() - interval '3 days' WHERE id = %s", [row.id])
        before = self.count('account.payment')
        self.assertEqual(self.send(f'{PAYMENTS}/standalone', self.receipt(), 'expiring-key-1').status_code, 201)
        self.assertEqual(self.count('account.payment') - before, 1)

    def test_every_idempotent_route_capability_group_can_use_the_key_store(self):
        """A route that replays by ``Idempotency-Key`` reads and writes the store as the caller, so its capability's group needs the ACL."""
        controllers = Path(__file__).resolve().parents[1] / 'controllers'
        capabilities = set()
        for source in controllers.glob('*.py'):
            capabilities.update(_idempotent_route_capabilities(source.read_text()))
        self.assertIn('finance.assets.manage', capabilities)
        self.assertIn('finance.zatca.submit', capabilities)
        store = self.env['ir.model']._get('liwan.finance.idempotency')
        for key in sorted(capabilities):
            with self.subTest(capability=key):
                permission = self.env['liwan.access.permission'].search([('key', '=', key)])
                group = self.env.ref(permission.group_xmlid)
                grants = self.env['ir.model.access'].search([('model_id', '=', store.id), ('group_id', '=', group.id)])
                self.assertTrue(any(grant.perm_read and grant.perm_create and grant.perm_unlink for grant in grants))


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceAssetIdempotency(KeyedPost, LiwanFinanceOcaCase):
    """Creating an asset and selling it repeat nothing when the same ``Idempotency-Key`` comes again."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.depreciation_profile = cls.asset_profile(cls.company)
        cls.loss = cls.env['account.account'].with_company(cls.company).create({
            'code': '580900', 'name': 'Loss on asset sale', 'account_type': 'expense_other', 'company_ids': [Command.set(cls.company.ids)],
        })

    def asset_body(self, **overrides):
        return {'profile_id': self.depreciation_profile.id, 'name': 'Meeting table', 'purchase_value': 12000, 'date_start': '2024-01-01', **overrides}

    def asset_count(self):
        return self.env['account.asset'].search_count([('company_id', '=', self.company.id)])

    def running_asset(self):
        asset = self.api('POST', ASSETS, json=self.asset_body()).json()
        self.api('POST', f'{ASSETS}/{asset["id"]}/validate', json={})
        self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2025-12-31'})
        return asset['id']

    def removals(self, asset_id):
        return self.env['account.asset'].browse(asset_id).depreciation_line_ids.filtered(lambda line: line.type == 'remove')

    def test_a_repeated_asset_create_makes_one_asset(self):
        before = self.asset_count()
        body = self.asset_body()
        first = self.send(ASSETS, body, 'asset-create-1')
        second = self.send(ASSETS, body, 'asset-create-1')
        self.assertEqual((first.status_code, second.status_code), (201, 201), first.text)
        self.assertEqual(first.json(), second.json())
        self.env['liwan.finance.settings']._liwan_ensure(self.company).module_assets = False
        self.assertRefused(self.send(ASSETS, body, 'asset-create-1'), 403, 'module_disabled')
        self.assertEqual(self.asset_count() - before, 1)

    def test_a_repeated_asset_sale_books_one_removal(self):
        asset_id = self.running_asset()
        route = f'{ASSETS}/{asset_id}/dispose'
        body = {'date_remove': '2026-01-01', 'min_account_id': self.loss.id}
        first = self.send(route, body, 'asset-dispose-1')
        second = self.send(route, body, 'asset-dispose-1')
        self.assertEqual((first.status_code, second.status_code), (200, 200), first.text)
        self.assertEqual((first.json()['state'], second.json()), ('removed', first.json()))
        self.assertEqual(len(self.removals(asset_id)), 1)
        self.assertEqual(len(self.removals(asset_id).move_id), 1)

    def test_parent_cannot_replay_a_branch_disposal_after_switch_off_or_grant_revocation(self):
        branch = self.env['res.company'].create({'name': 'Disposal replay branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.link(branch.id)]
        assignment = self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': branch.id,
        })
        journal = self.env['account.journal'].with_company(branch).create({'name': 'Branch asset journal', 'code': 'RPLY', 'type': 'general'})
        asset_account = self.env['account.account'].with_company(branch).create({
            'code': '989901', 'name': 'Branch fixed asset', 'account_type': 'asset_fixed',
        })
        profile = self.depreciation_profile.with_company(branch).copy({
            'name': 'Branch disposal profile', 'company_id': branch.id, 'journal_id': journal.id, 'account_asset_id': asset_account.id,
        })
        asset = self.env['account.asset'].with_company(branch).create(self.asset_body(profile_id=profile.id, company_id=branch.id))
        asset.validate()
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        depreciation = self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2025-12-31'})
        self.assertEqual(depreciation.status_code, 200, depreciation.text)
        route = f'{ASSETS}/{asset.id}/dispose'
        body = {'date_remove': '2026-01-01', 'min_account_id': self.loss.id}
        key = 'branch-dispose-1'
        first = self.send(route, body, key)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(self.send(route, body, key).json(), first.json())

        self.env['liwan.finance.settings']._liwan_ensure(branch).module_assets = False
        self.assertRefused(self.send(route, body, key), 403, 'module_disabled')
        assignment._liwan_access_unlink()
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        self.assertRefused(self.send(route, body, key), 404, 'not_found')
        self.assertEqual(len(self.removals(asset.id)), 1)

    def test_the_same_key_for_another_asset_body_is_refused(self):
        self.send(ASSETS, self.asset_body(), 'asset-reuse-1')
        before = self.asset_count()
        self.assertRefused(self.send(ASSETS, self.asset_body(name='Another table'), 'asset-reuse-1'), 422, 'idempotency_key_reused')
        self.assertEqual(self.asset_count(), before)
        asset_id = self.running_asset()
        route = f'{ASSETS}/{asset_id}/dispose'
        self.assertEqual(self.send(route, {'date_remove': '2026-01-01', 'min_account_id': self.loss.id}, 'asset-reuse-2').status_code, 200)
        changed = self.send(route, {'date_remove': '2026-01-02', 'min_account_id': self.loss.id}, 'asset-reuse-2')
        self.assertRefused(changed, 422, 'idempotency_key_reused')
        self.assertEqual(len(self.removals(asset_id)), 1)

    def test_an_asset_replay_needs_the_capability_of_the_route(self):
        """A caller who lost the capability cannot read back, through its old key, the asset an earlier request created."""
        clerk = self.user_with('finance_idem_asset_clerk', ['finance.assets.manage', 'finance.assets.read'])
        self.authenticate(clerk.login, PASSWORD)
        first = self.send(ASSETS, self.asset_body(), 'asset-revoked-1')
        self.assertEqual(first.status_code, 201, first.text)
        self.user_with('finance_idem_asset_reader', ['finance.assets.read'])
        self.env['liwan.access.service']._liwan_replace_assignments(clerk, [{
            'role_id': self.env['liwan.access.role'].search([('key', '=', 'finance_idem_asset_reader')]).id,
            'company_id': self.company.id,
        }])
        # A role change ends the user's sessions; the replay comes from a new one.
        self.authenticate(clerk.login, PASSWORD)
        before = self.asset_count()
        replay = self.send(ASSETS, self.asset_body(), 'asset-revoked-1')
        self.assertEqual(replay.status_code, 403, replay.text)
        self.assertNotIn('"id"', replay.text)
        self.assertEqual(self.asset_count(), before)

    def test_a_repeated_asset_correction_and_line_reversal_execute_once(self):
        asset_id = self.running_asset()
        correct_route = f'{ASSETS}/{asset_id}/correct'
        correct_body = {'salvage_value': 1000, 'reason': 'Idempotent estimate revision'}
        first = self.send(correct_route, correct_body, 'asset-correct-1')
        second = self.send(correct_route, correct_body, 'asset-correct-1')
        self.assertEqual((first.status_code, second.status_code), (200, 200), first.text)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(
            self.env['liwan.finance.audit.event'].search_count([
                ('action', '=', 'asset_corrected'), ('res_id', '=', asset_id),
            ]),
            1,
        )
        self.assertRefused(
            self.send(correct_route, {'salvage_value': 2000, 'reason': 'Different body'}, 'asset-correct-1'),
            422, 'idempotency_key_reused',
        )

        posted = [line for line in first.json()['lines'] if line['type'] == 'depreciate' and line['posted']]
        latest = posted[-1]
        orig_move = self.env['account.move'].browse(latest['entry']['id'])
        rev_route = f'{ASSETS}/{asset_id}/lines/{latest["id"]}/reverse'
        rev_body = {'reason': 'Idempotent reversal'}
        rev1 = self.send(rev_route, rev_body, 'asset-reverse-1')
        rev2 = self.send(rev_route, rev_body, 'asset-reverse-1')
        self.assertEqual((rev1.status_code, rev2.status_code), (200, 200), rev1.text)
        self.assertEqual(rev1.json(), rev2.json())
        self.assertEqual(len(orig_move.reversal_move_ids), 1)
        self.assertEqual(
            self.env['liwan.finance.audit.event'].search_count([
                ('action', '=', 'asset_line_reversed'), ('res_id', '=', asset_id),
            ]),
            1,
        )
        self.assertRefused(
            self.send(rev_route, {'reason': 'Other reason'}, 'asset-reverse-1'),
            422, 'idempotency_key_reused',
        )
        self.env['liwan.finance.settings']._liwan_ensure(self.company).module_assets = False
        self.assertRefused(self.send(correct_route, correct_body, 'asset-correct-1'), 403, 'module_disabled')
        self.assertRefused(self.send(rev_route, rev_body, 'asset-reverse-1'), 403, 'module_disabled')

    def test_parent_cannot_replay_branch_asset_correction_or_reversal_after_revocation(self):
        branch = self.env['res.company'].create({'name': 'Correction replay branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.link(branch.id)]
        assignment = self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': branch.id,
        })
        journal = self.env['account.journal'].with_company(branch).create({'name': 'Branch corr journal', 'code': 'BCOR', 'type': 'general'})
        asset_account = self.env['account.account'].with_company(branch).create({
            'code': '989911', 'name': 'Branch fixed asset', 'account_type': 'asset_fixed',
        })
        profile = self.depreciation_profile.with_company(branch).copy({
            'name': 'Branch corr profile', 'company_id': branch.id, 'journal_id': journal.id, 'account_asset_id': asset_account.id,
        })
        asset = self.env['account.asset'].with_company(branch).create(self.asset_body(profile_id=profile.id, company_id=branch.id))
        asset.validate()
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2025-12-31'}).status_code, 200)

        correct_route = f'{ASSETS}/{asset.id}/correct'
        correct_body = {'salvage_value': 1000, 'reason': 'Branch idempotent correction'}
        corr1 = self.send(correct_route, correct_body, 'branch-correct-1')
        self.assertEqual(corr1.status_code, 200, corr1.text)
        self.assertEqual(self.send(correct_route, correct_body, 'branch-correct-1').json(), corr1.json())

        latest = [line for line in corr1.json()['lines'] if line['type'] == 'depreciate' and line['posted']][-1]
        orig_move = self.env['account.move'].browse(latest['entry']['id'])
        rev_route = f'{ASSETS}/{asset.id}/lines/{latest["id"]}/reverse'
        rev_body = {'reason': 'Branch idempotent reversal'}
        rev1 = self.send(rev_route, rev_body, 'branch-reverse-1')
        self.assertEqual(rev1.status_code, 200, rev1.text)
        self.assertEqual(self.send(rev_route, rev_body, 'branch-reverse-1').json(), rev1.json())

        # Switching branch assets off refuses replay with 403 module_disabled.
        settings = self.env['liwan.finance.settings']._liwan_ensure(branch)
        settings.module_assets = False
        self.assertRefused(self.send(correct_route, correct_body, 'branch-correct-1'), 403, 'module_disabled')
        self.assertRefused(self.send(rev_route, rev_body, 'branch-reverse-1'), 403, 'module_disabled')

        # Re-enabling branch assets and revoking branch grant refuses replay with 404 not_found (no body leak).
        settings.module_assets = True
        assignment._liwan_access_unlink()
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        for route, body, key in (
            (correct_route, correct_body, 'branch-correct-1'),
            (rev_route, rev_body, 'branch-reverse-1'),
        ):
            replay = self.send(route, body, key)
            self.assertRefused(replay, 404, 'not_found')
            self.assertNotIn('"id"', replay.text)
        self.assertEqual(len(orig_move.reversal_move_ids), 1)
        self.assertEqual(
            self.env['liwan.finance.audit.event'].search_count([
                ('company_id', '=', branch.id), ('action', '=', 'asset_corrected'), ('res_id', '=', asset.id),
            ]),
            1,
        )
