# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/inbox/board/layout: the stored positions of the auto-reply board's nodes, and who may move them."""
from uuid import uuid4

from psycopg2.errors import UniqueViolation

from odoo import SUPERUSER_ID, Command, api
from odoo.exceptions import AccessError, ConcurrencyError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from .automation_common import BASE, AutomationCase
from .common import PASSWORD
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.models.board_node import MAX_KEYED_NODES
from odoo.addons.liwan_inbox.models.constants import INBOX_FEATURE

LAYOUT = f'{BASE}/board/layout'
MISSING_ID = 999999999


def fixed(key, x=0, y=0):
    return {'key': key, 'rule_id': None, 'x': x, 'y': y}


def of_rule(rule_id, x=0, y=0):
    return {'key': None, 'rule_id': rule_id, 'x': x, 'y': y}


@tagged('post_install', '-at_install', 'liwan')
class TestBoardLayout(AutomationCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.settings_user = cls.custom_user('board_settings', 'inbox.settings.manage')
        cls.channels_user = cls.custom_user('board_channels', 'inbox.channels.manage')
        cls.other_company = cls.env['res.company'].create({'name': 'Other board company'})

    def setUp(self):
        super().setUp()
        self.login(self.automation_user)

    def layout(self):
        response = self.get(LAYOUT)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def place(self, *nodes):
        return self.api('PATCH', LAYOUT, {'nodes': list(nodes)})

    def assertPlaced(self, response, *nodes):
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'items': list(nodes), 'total': len(nodes)})

    def assertInvalid(self, response, field):
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json().get('field'), field, response.text)

    def test_layout_is_empty_until_a_node_moves(self):
        self.assertEqual(self.layout(), {'items': [], 'total': 0})

    def test_patch_upserts_and_returns_the_whole_layout(self):
        rule = self.make_rule()
        self.assertPlaced(self.place(fixed('hours', 10, 20), of_rule(rule.id, -30, 40)),
                          fixed('hours', 10, 20), of_rule(rule.id, -30, 40))
        self.assertPlaced(self.place(fixed('hours', 11, 21)), fixed('hours', 11, 21), of_rule(rule.id, -30, 40))
        self.assertPlaced(self.place(of_rule(rule.id, 0, 0)), fixed('hours', 11, 21), of_rule(rule.id, 0, 0))
        self.assertEqual(self.layout()['total'], 2)

    def test_a_switched_off_rule_keeps_and_changes_its_position(self):
        rule = self.make_rule(active=False)
        self.assertPlaced(self.place(of_rule(rule.id, 5, 6)), of_rule(rule.id, 5, 6))
        self.assertPlaced(self.place(of_rule(rule.id, 7, 8)), of_rule(rule.id, 7, 8))

    def test_deleting_a_rule_deletes_its_position(self):
        rule = self.make_rule()
        self.assertPlaced(self.place(fixed('hours'), of_rule(rule.id)), fixed('hours'), of_rule(rule.id))
        self.assertEqual(self.api('DELETE', f'{BASE}/rules/{rule.id}').status_code, 204)
        self.assertEqual(self.layout(), {'items': [fixed('hours')], 'total': 1})

    def test_delete_clears_only_the_current_company(self):
        other = self.env['liwan.inbox.board.node'].create({
            'company_id': self.other_company.id, 'key': 'hours', 'x': 1, 'y': 2,
        })
        self.assertPlaced(self.place(fixed('hours', 3, 4)), fixed('hours', 3, 4))
        self.assertEqual(self.api('DELETE', LAYOUT).status_code, 204)
        self.assertEqual(self.layout(), {'items': [], 'total': 0})
        self.env.invalidate_all()
        self.assertEqual((other.exists().x, other.y), (1, 2))

    def test_invalid_nodes_are_refused(self):
        rule = self.make_rule()
        cases = {
            'key pattern': ([fixed('Hours!')], 'key'),
            'key with a line break': ([fixed('hours\n')], 'key'),
            'key type': ([fixed(5)], 'key'),
            'beyond the board': ([fixed('hours', x=20001)], 'x'),
            'fraction': ([fixed('hours', y=0.5)], 'y'),
            'both owners': ([{**fixed('hours'), 'rule_id': rule.id}], 'nodes'),
            'no owner': ([fixed(None)], 'nodes'),
            'unknown field': ([{**fixed('hours'), 'id': 1}], 'nodes'),
            'missing field': ([{'key': 'hours', 'rule_id': None, 'x': 0}], 'nodes'),
            'no nodes': ([], 'nodes'),
            '101 nodes': ([fixed(f'node_{i}') for i in range(101)], 'nodes'),
            'one bad node after a good one': ([fixed('hours'), fixed('welcome', y=-20001)], 'y'),
        }
        for name, (nodes, field) in cases.items():
            with self.subTest(case=name):
                self.assertInvalid(self.api('PATCH', LAYOUT, {'nodes': nodes}), field)
        self.assertInvalid(self.api('PATCH', LAYOUT, {}), 'nodes')
        self.assertInvalid(self.api('PATCH', LAYOUT, {'nodes': [fixed('hours')], 'extra': 1}), 'extra')
        self.assertEqual(self.layout(), {'items': [], 'total': 0})

    def test_a_company_holds_at_most_64_fixed_nodes(self):
        full = [fixed(f'node_{i}') for i in range(MAX_KEYED_NODES)]
        self.assertPlaced(self.place(*full), *full)
        self.assertInvalid(self.place(fixed('node_0', 9, 9), fixed('one_more')), 'nodes')
        self.assertEqual(self.layout(), {'items': full, 'total': MAX_KEYED_NODES})
        # A full board still moves its nodes and places its rules.
        self.assertEqual(self.place(fixed('node_0', 9, 9), of_rule(self.make_rule().id)).status_code, 200)

    def test_a_rule_of_another_company_is_refused_like_a_missing_one(self):
        foreign = self.make_rule(company_id=self.other_company.id)
        hidden, missing = (self.place(fixed('hours'), of_rule(rule_id)) for rule_id in (foreign.id, MISSING_ID))
        self.assertInvalid(missing, 'rule_id')
        self.assertEqual((hidden.status_code, hidden.json()), (missing.status_code, missing.json()))
        self.assertEqual(self.layout(), {'items': [], 'total': 0})

    def test_a_rule_the_caller_cannot_read_is_refused_like_a_missing_one(self):
        rule = self.make_rule()
        self.assertPlaced(self.place(of_rule(rule.id, 1, 2)), of_rule(rule.id, 1, 2))
        for user in (self.settings_user, self.channels_user):
            with self.subTest(user=user.login):
                self.login(user)
                unreadable, missing = (self.place(of_rule(rule_id, 7, 7)) for rule_id in (rule.id, MISSING_ID))
                self.assertInvalid(missing, 'rule_id')
                self.assertEqual((unreadable.status_code, unreadable.json()), (missing.status_code, missing.json()))
                self.assertEqual(self.layout(), {'items': [of_rule(rule.id, 1, 2)], 'total': 1})

    def test_a_reader_without_a_manage_capability_is_forbidden(self):
        self.assertPlaced(self.place(fixed('hours')), fixed('hours'))
        for user in (self.reader_only, self.agent):
            self.login(user)
            for method, payload in (('GET', None), ('PATCH', {'nodes': [fixed('hours', 5, 5)]}), ('DELETE', None)):
                with self.subTest(user=user.login, method=method):
                    self.assertError(self.api(method, LAYOUT, payload), 403, 'forbidden')
        self.login(self.automation_user)
        self.assertEqual(self.layout(), {'items': [fixed('hours')], 'total': 1})

    def test_a_grant_in_a_branch_never_opens_the_layout_of_the_working_company(self):
        branch = self.env['res.company'].create({'name': 'Board branch', 'parent_id': self.env.company.id})
        user = new_test_user(
            self.env, login='inbox_board_branch', password=PASSWORD, name='Board branch', groups='liwan_core.group_employee',
        )
        user.company_ids = [Command.link(branch.id)]
        # A built-in role belongs to no company, so it is assignable in the branch.
        role = self.env['liwan.access.role'].create({
            'key': 'inbox_board_branch', 'name_ar': 'x', 'name_en': 'x', 'type': 'built_in',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ('inbox.automation.manage', 'inbox.settings.manage', 'inbox.channels.manage')),
            ]).ids)],
        })
        self.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': branch.id})
        self.assertPlaced(self.place(fixed('hours', 1, 2)), fixed('hours', 1, 2))
        self.login(user)
        for method, payload in (('GET', None), ('PATCH', {'nodes': [fixed('hours', 5, 5)]}), ('DELETE', None)):
            with self.subTest(method=method):
                self.assertError(self.api(method, LAYOUT, payload), 403, 'forbidden')
        # Control: the same user works on the branch's own layout once the session is in the branch.
        user.company_id = branch
        self.login(user)
        self.assertPlaced(self.place(fixed('hours', 5, 5)), fixed('hours', 5, 5))
        self.login(self.automation_user)
        self.assertEqual(self.layout(), {'items': [fixed('hours', 1, 2)], 'total': 1})

    def test_each_manage_capability_may_write(self):
        for user in (self.automation_user, self.settings_user, self.channels_user):
            with self.subTest(user=user.login):
                self.login(user)
                self.assertPlaced(self.place(fixed('hours', user.id % 1000, 1)), fixed('hours', user.id % 1000, 1))
                self.assertEqual(self.layout()['total'], 1)
                self.assertEqual(self.api('DELETE', LAYOUT).status_code, 204)
                self.assertEqual(self.layout()['total'], 0)

    def test_positions_never_change_the_rule_order_or_the_dry_run(self):
        rules = [self.make_rule(name=f'rule {i}', keywords=['price'], sequence=i, stop=False) for i in (1, 2, 3)]

        def behaviour():
            listed = self.get(f'{BASE}/rules')
            tested = self.api('POST', f'{BASE}/rules/test', {
                'channel_id': self.channel.id, 'text': 'price', 'option_id': None, 'flow_id': None, 'at': '2026-01-05T10:00:00Z',
            })
            self.assertEqual((listed.status_code, tested.status_code), (200, 200), tested.text)
            return listed.json(), tested.json()

        before = behaviour()
        self.assertEqual([rule['id'] for rule in before[1]['rules']], [rule.id for rule in rules])
        self.assertEqual(self.place(*(of_rule(rule.id, 0, 1000 - 100 * i) for i, rule in enumerate(rules))).status_code, 200)
        self.assertEqual(behaviour(), before)

    def test_inbox_off_refuses(self):
        self.assertPlaced(self.place(fixed('hours')), fixed('hours'))
        writes = (('PATCH', {'nodes': [fixed('hours', 5, 5)]}), ('DELETE', None))
        # Retained: the reads stay open, so the refused writes prove the write gate.
        set_probe_feature(self, key=INBOX_FEATURE, enabled=False, retained=True)
        self.assertEqual(self.layout(), {'items': [fixed('hours')], 'total': 1})
        for method, payload in writes:
            with self.subTest(method=method, retained=True):
                self.assertError(self.api(method, LAYOUT, payload), 403, 'feature_not_included')
        set_probe_feature(self, key=INBOX_FEATURE, enabled=False)
        for method, payload in (('GET', None), *writes):
            with self.subTest(method=method, retained=False):
                self.assertError(self.api(method, LAYOUT, payload), 403, 'feature_not_included')
        set_probe_feature(self, key=INBOX_FEATURE)
        self.assertEqual(self.layout(), {'items': [fixed('hours')], 'total': 1})

    def test_the_record_rule_hides_the_rows_of_another_company(self):
        Node = self.env['liwan.inbox.board.node']
        own, foreign = Node.create([
            {'company_id': company.id, 'key': 'hours', 'x': 1, 'y': 2} for company in (self.env.company, self.other_company)
        ])
        as_user = Node.with_user(self.automation_user)
        self.assertEqual(as_user.search([('id', 'in', (own.id, foreign.id))]), own)
        hidden = foreign.with_user(self.automation_user)
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            hidden.read(['x'])
        with self.assertRaises(AccessError):
            hidden.write({'x': 9})
        with self.assertRaises(AccessError):
            hidden.unlink()
        with self.assertRaises(AccessError):
            as_user.create({'company_id': self.other_company.id, 'key': 'welcome', 'x': 0, 'y': 0})
        # liwan_core's company fence refuses the same calls, so the addon's own record rule is also checked without it.
        rules = self.env['ir.rule'].with_user(self.automation_user)
        for mode in ('read', 'write', 'create', 'unlink'):
            with self.subTest(mode=mode):
                self.assertEqual((own | foreign).filtered_domain(rules._liwan_native_domain(Node._name, mode)), own)

    def test_a_position_belongs_to_the_company_of_its_rule(self):
        with self.assertRaises(ValidationError):
            self.env['liwan.inbox.board.node'].create({
                'company_id': self.other_company.id, 'rule_id': self.make_rule().id, 'x': 0, 'y': 0,
            })


@tagged('post_install', '-at_install', 'liwan')
class TestBoardLayoutConcurrency(TransactionCase):

    def test_two_managers_placing_the_same_new_node_replay_the_second_request(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'A committed fixture needs a scratch database')
        company_id = self.env.ref('base.main_company').id
        key = 'race_' + uuid4().hex[:20]

        def nodes(cursor):
            return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})['liwan.inbox.board.node']

        try:
            with self.registry.cursor() as stale:
                stale.execute('SELECT 1')  # Fix the snapshot before the first placement commits.
                with self.registry.cursor() as first:
                    nodes(first)._liwan_place({(key, None): (1, 1)})
                    first.commit()
                with self.assertRaises(ConcurrencyError) as raised, mute_logger('odoo.sql_db'):
                    nodes(stale)._liwan_place({(key, None): (2, 2)})
                self.assertIsInstance(raised.exception.__cause__, UniqueViolation)
                stale.rollback()
                # The replay reads the committed row and moves it.
                nodes(stale)._liwan_place({(key, None): (2, 2)})
                stale.commit()
        finally:
            with self.registry.cursor() as cleanup:
                rows = nodes(cleanup).search([('key', '=', key)])
                self.assertEqual([(row.x, row.y) for row in rows], [(2, 2)])
                rows.unlink()
                cleanup.commit()
