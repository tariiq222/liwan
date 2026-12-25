# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The pull of paid invoices (/api/v1/integration/finance/paid-invoices), by integration key alone."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .paid_event_common import (
    ANNOUNCEMENT,
    CUSTOMER_REF,
    PULL_SCOPE,
    PaidEventMixin,
)
from .write_common import LiwanFinanceWriteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER

WRONG_VALUE = 'liwan_sk_' + 'A' * 43


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePaidInvoicesPull(PaidEventMixin, LiwanFinanceWriteCase):

    def paid_move(self, **values):
        move = self.make_move(**values)
        self.settle(move)
        return move

    def paid_at(self, moment, **values):
        """A paid invoice announced at ``moment``: the claim and its stored copy, moved as no code can."""
        move = self.paid_move(**values)
        self.env.flush_all()
        self.env.cr.execute('UPDATE account_move SET liwan_paid_announced_at = %s WHERE id = %s', (moment, move.id))
        self.env.cr.execute('UPDATE liwan_finance_paid_announcement SET announced_at = %s WHERE move_id = %s', (moment, move.id))
        self.env.invalidate_all()
        return move

    def ids_of(self, items):
        return [item['data']['invoice_id'] for item in items]

    def answer_parts(self, response):
        """Everything a caller can compare between two answers but the date."""
        headers = {name: value for name, value in response.headers.items() if name.lower() != 'date'}
        return response.status_code, response.content, headers

    # --- the content -----------------------------------------------------------------------------------

    def test_an_item_repeats_the_event_and_the_time_of_the_claim(self):
        _key, value = self.pull_key()
        move = self.paid_move(lines=[self.line(self.crm, 5), self.line(self.codeless, 1.5), self.line(None, 3)])
        said = self.data_of(self.only_event())
        self.assertEqual(self.pull_page(value), {
            'items': [{'announced_at': move.liwan_paid_announced_at.strftime('%Y-%m-%dT%H:%M:%SZ'), 'data': said}], 'total': 1,
        })
        self.assertEqual(said, {
            'invoice_id': move.id, 'customer_external_ref': CUSTOMER_REF, 'lines': [
                {'product_code': 'APP-CRM', 'quantity': 5}, {'product_code': None, 'quantity': 1.5},
                {'product_code': None, 'quantity': 3},
            ],
        })
        self.assertIn('"quantity": 5}', self.pull(value).text)

    def test_later_changes_do_not_alter_the_answer(self):
        _key, value = self.pull_key()
        move = self.paid_move(lines=[self.line(self.crm, 5), self.line(self.credit, 2)])
        before = self.pull_page(value)
        self.assertEqual(before['items'][0]['data'], self.data_of(self.only_event()))
        self.credit_note(move, [self.line(self.crm, 5)])
        self.crm.default_code = 'APP-RENAMED'
        self.customer.ref = 'CUST-NEW'
        self.assertEqual(self.pull_page(value), before)

    def test_an_invoice_nobody_was_told_about_is_served(self):
        _key, value = self.pull_key()
        self.endpoints[self.company].unlink()
        move = self.paid_move()
        self.assertFalse(self.events())
        self.assertEqual(self.ids_of(self.pull_page(value)['items']), [move.id])

    def test_an_invoice_marked_without_an_announcement_is_never_served(self):
        _key, value = self.pull_key()
        history = self.paid_move()
        self.announcements(history).unlink()
        self.assertTrue(history.liwan_paid_announced_at)
        self.assertEqual(self.pull_page(value), {'items': [], 'total': 0})

    # --- the cursor ------------------------------------------------------------------------------------

    def test_paging_over_one_instant_loses_and_repeats_nothing(self):
        """The invoices share the instant, and their numbers and dates sort against their ids: ordered by the order of
        account.move, a page would skip some of them."""
        _key, value = self.pull_key()
        moves = self.env['account.move'].union(*(
            self.make_move(invoice_date=f'2026-10-{day:02}', date=f'2026-10-{day:02}') for day in (18, 20, 19, 22, 21)
        ))
        self.settle_together(moves)
        self.assertEqual(len(set(self.announcements(moves).mapped('announced_at'))), 1)
        natural = self.env['account.move'].search([('id', 'in', moves.ids)])
        self.assertNotEqual(natural.ids, sorted(moves.ids))
        for limit in (1, 2, 3, 200):
            with self.subTest(limit=limit):
                items, totals = self.walk(value, limit)
                self.assertEqual(self.ids_of(items), sorted(moves.ids))
                self.assertEqual(totals, [max(5 - page * limit, 0) for page in range(len(totals))])

    def test_the_order_is_the_instant_before_the_invoice(self):
        _key, value = self.pull_key()
        late = self.paid_at('2030-01-01 12:00:00')
        early = self.paid_at('2030-01-01 10:00:00')
        tied = self.paid_at('2030-01-01 12:00:00')
        expected = [early.id, late.id, tied.id]
        for limit in (1, 2, 100):
            with self.subTest(limit=limit):
                self.assertEqual(self.ids_of(self.walk(value, limit)[0]), expected)
        for query, rest in (
            ({'updated_since': '2030-01-01T10:00:00Z', 'after_id': early.id}, expected[1:]),
            ({'updated_since': '2030-01-01T10:00:00Z'}, expected),
            ({'updated_since': '2030-01-01T10:00:00.900Z'}, expected),
            ({'updated_since': '2030-01-01T11:00:00Z', 'after_id': tied.id}, expected[1:]),
            ({'updated_since': '2030-01-01T12:00:00Z', 'after_id': late.id}, expected[2:]),
            ({'updated_since': '2030-01-01T12:00:00Z', 'after_id': '9' * 18}, []),
            ({'updated_since': '2030-01-01T12:00:01Z'}, []),
        ):
            with self.subTest(query):
                page = self.pull_page(value, **query)
                self.assertEqual((self.ids_of(page['items']), page['total']), (rest, len(rest)))

    def test_a_bad_query_names_its_field(self):
        _key, value = self.pull_key()
        for query, field in (
            ({'updated_since': 'yesterday'}, 'updated_since'), ({'updated_since': '2030-01-01'}, 'updated_since'),
            ({'after_id': '-1'}, 'after_id'), ({'limit': '0'}, 'limit'), ({'limit': '201'}, 'limit'),
            ({'company_id': self.other_company.id}, 'company_id'),
        ):
            with self.subTest(query):
                response = self.pull(value, **query)
                self.assertEqual(
                    (response.status_code, response.json()['code'], response.json()['field']), (422, 'invalid', field), response.text,
                )

    # --- the company -----------------------------------------------------------------------------------

    def test_a_key_sees_the_invoices_of_its_own_company_only(self):
        _key, value = self.pull_key()
        _other_key, other_value = self.pull_key(self.other_company)
        mine = self.paid_move()
        self.assertEqual(self.pull_page(other_value), {'items': [], 'total': 0})
        theirs = self.paid_move(company=self.other_company, partner=self.partner)
        self.assertEqual(self.ids_of(self.pull_page(value)['items']), [mine.id])
        self.assertEqual(self.ids_of(self.pull_page(other_value)['items']), [theirs.id])

    def test_the_machine_identity_reads_the_announcements_and_no_invoice(self):
        moves = self.paid_move() | self.paid_move(company=self.other_company, partner=self.partner)
        self.env.flush_all()
        self.env.invalidate_all()
        machine = self.env.ref(INTEGRATION_USER)
        env = self.env(user=machine, su=False, context={'allowed_company_ids': self.company.ids})
        visible = env[ANNOUNCEMENT].search([])
        self.assertEqual(visible.move_id.ids, moves[:1].ids)
        self.assertEqual(env[f'{ANNOUNCEMENT}.line'].search([]), visible.line_ids)
        self.assertEqual(visible.line_ids.mapped('product_code'), ['APP-CRM'])
        for model in ('account.move', 'account.move.line', 'account.payment'):
            with self.subTest(model), self.assertRaises(AccessError):
                env[model].check_access('read')
        for operation in ('write', 'create', 'unlink'):
            for model in (ANNOUNCEMENT, f'{ANNOUNCEMENT}.line'):
                with self.subTest(model, operation=operation), self.assertRaises(AccessError):
                    env[model].check_access(operation)

    # --- refusals: the one 404 -------------------------------------------------------------------------

    def test_every_refusal_is_the_same_404(self):
        move = self.paid_move()
        _key, value = self.pull_key()
        disabled, disabled_value = self.pull_key()
        disabled.active = False
        rotated, rotated_value = self.pull_key()
        rotated._liwan_rotate()
        scopeless, scopeless_value = self.pull_key()
        bound, bound_value = self.pull_key()
        self.env.flush_all()
        # As no API can: a key without the scope of the route, and a bound one (the scope takes no binding).
        self.env.cr.execute("UPDATE liwan_integration_key SET scopes = '[\"finance.other.read\"]' WHERE id = %s", (scopeless.id,))
        self.env.cr.execute(
            'UPDATE liwan_integration_key SET bound_model = %s, bound_res_id = %s WHERE id = %s',
            (ANNOUNCEMENT, self.announcements(move).id, bound.id),
        )
        self.env.invalidate_all()
        self.assertEqual(self.ids_of(self.pull_page(value)['items']), [move.id])
        baseline = self.answer_parts(self.pull(None))
        self.assertEqual(baseline[0], 404)
        for name, presented in (
            ('wrong value', WRONG_VALUE), ('disabled key', disabled_value), ('rotated-out value', rotated_value),
            ('missing scope', scopeless_value), ('bound key', bound_value),
        ):
            with self.subTest(name):
                self.assertEqual(self.answer_parts(self.pull(presented)), baseline)
        with self.subTest('a bound key learns nothing from a bad query'):
            self.assertEqual(self.answer_parts(self.pull(bound_value, limit=0)), baseline)
        for feature in ('finance.enabled', 'integrations.enabled'):
            set_probe_feature(self, key=feature, enabled=False)
            with self.subTest(feature):
                self.assertEqual(self.answer_parts(self.pull(value)), baseline)
            set_probe_feature(self, key=feature, enabled=True)
        self.assertEqual(self.pull(value).status_code, 200)

    def test_the_scope_is_for_unbound_secret_keys(self):
        scope = self.env['liwan.integration.registry']._liwan_key_scope_map()[PULL_SCOPE]
        self.assertEqual(scope, {
            'key': PULL_SCOPE, 'owner': 'liwan_finance', 'feature': 'finance.enabled', 'browser_safe': False,
            'binding_model': None, 'needs_customer': False,
        })
