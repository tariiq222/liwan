# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime, timedelta, timezone

from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_ai.models.ai_audit import BILLINGS, is_conversation_id
from odoo.addons.liwan_ai.models.ai_usage import USAGE_SERVICE_PATH
from odoo.addons.liwan_ai.tests.common import AiProbe, usage_key
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

# The service route takes only rows from the last 24 hours: the fixed instants of the cases below are this one, an hour ago.
CALLED = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)
ITEM = {
    'conversation_id': 'r_test_01', 'call_id': '0f1e2d3c4b5a6978', 'kind': 'plan', 'capability': 'standard', 'billing': 'platform',
    'provider': 'acme-ai', 'model': 'acme-large-1',
    'outcome': 'ok', 'input_tokens': 120, 'output_tokens': 45, 'cost': None, 'charge': None, 'called_at': CALLED.astimezone(timezone(timedelta(hours=3))).isoformat(),
}
MESSAGE = {
    'conversation_id': 'r_test_01', 'kind': 'message', 'tool_name': None, 'input': None,
    'result': 'ok', 'http_status': None, 'draft': None, 'approved': None, 'expected_billing': 'platform',
}


@tagged('post_install', '-at_install', 'liwan')
class TestAiUsage(AiProbe, LiwanApiCase):

    def setUp(self):
        super().setUp()
        self._install_probe()
        self._grant_ai_use(self.employee)
        self.other = new_test_user(
            self.env, login='ai_usage_other', password='ai_usage_other_pass_123', name='Omar',
            groups='liwan_core.group_employee,liwan_ai.group_cap_ai_use',
        )
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.Usage = self.env['liwan.ai.usage']

    def _set_feature(self, key, value):
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**(profile.features or {}), key: value},
        })

    def _send(self, body, key=None):
        """A report as the Nuxt server sends it: the derived bearer and no session (the signed-in cookie is set aside for the call)."""
        cookies = list(self.opener.cookies)
        self.opener.cookies.clear()
        try:
            return self.url_open(
                USAGE_SERVICE_PATH, json=body, headers={'Content-Type': 'application/json', 'Authorization': f'bearer {key or usage_key(self)}'},
            )
        finally:
            for cookie in cookies:
                self.opener.cookies.set_cookie(cookie)

    def _post(self, *items, user=None, company=None):
        """A report of ``items``, whose turns ``user`` started in ``company``: each item names its turn (the recorder's proof)
        unless it names one already; a malformed item starts none and names none."""
        user = user or self.employee
        company = company or user.company_id
        return self._send({'user_id': user.id, 'user_company_id': company.id, 'items': [self._with_turn(item, user, company) for item in items]})

    def _with_turn(self, item, user, company):
        """ITEM naming the turn ``user`` started for its conversation and billing in ``company``; an item with a malformed
        conversation or billing names the turn of ``ITEM``, so the field under test is the one refused."""
        if not isinstance(item, dict) or 'turn_id' in item:
            return item
        valid = is_conversation_id(item.get('conversation_id')) and item.get('billing') in BILLINGS
        conversation, billing = (item['conversation_id'], item['billing']) if valid else (ITEM['conversation_id'], ITEM['billing'])
        # Started a minute before the earliest call of the cases (`CALLED`, naive UTC as the ORM stores it).
        started_at = (CALLED - timedelta(minutes=1)).replace(tzinfo=None)
        kind = 'help' if billing == 'setup' else 'message'
        return {**item, 'turn_id': self._start_run(user, conversation, kind, company, at=started_at, billing=billing)}

    @staticmethod
    def _attempt(index):
        """The same attempt with the index as its provider call id, so a batch holds distinct rows."""
        return {**ITEM, 'call_id': f'{index:016x}'}

    def _assert_422(self, response, field, code=None):
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()['field'], field)
        if code:
            self.assertEqual(response.json()['code'], code)
        self.assertFalse(self.Usage.search([]))

    def test_batch_is_recorded_for_the_user_with_the_exact_response_shape(self):
        second = {**ITEM, 'call_id': '1122334455667788', 'kind': 'title', 'outcome': 'retried', 'called_at': (CALLED + timedelta(minutes=1)).strftime('%Y-%m-%dT%H:%M:%SZ')}
        response = self._post(ITEM, second)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        first_id, second_id = (item['id'] for item in body['items'])
        self.assertEqual(body, {
            'items': [
                {**ITEM, 'id': first_id, 'called_at': CALLED.strftime('%Y-%m-%dT%H:%M:%SZ'), 'charge_paid': 0},
                {**second, 'id': second_id, 'charge_paid': 0},
            ],
            'total': 2,
        })
        rows = self.Usage.browse([first_id, second_id])
        self.assertEqual(rows.user_id, self.employee)
        self.assertEqual(rows.company_id, self.employee.company_id)
        self.assertEqual(rows[0].tokens_reported, True)
        self.assertEqual(rows[0].called_at, CALLED.replace(tzinfo=None))

    def test_the_same_batch_twice_yields_one_set_of_rows_and_one_total(self):
        """Issue #557: a batch Odoo accepted before a timeout is re-sent; it is one attempt, counted once."""
        batch = [{**ITEM}, {**ITEM, 'call_id': '1122334455667788', 'kind': 'title'}]
        first = self._post(*batch)
        self.assertEqual(first.status_code, 200)
        original_ids = [item['id'] for item in first.json()['items']]
        self.assertEqual(self.Usage.search_count([]), 2)
        self.assertEqual(sorted(self.Usage.search([])._ids), sorted(original_ids))

        again = self._post(*batch)
        self.assertEqual(again.status_code, 200)
        # The retry answers success with the rows that already exist, in the same order.
        self.assertEqual([item['id'] for item in again.json()['items']], original_ids)
        self.assertEqual(again.json()['total'], 2)
        self.assertEqual(self.Usage.search_count([]), 2)
        # One total: the two attempts are counted once, whichever way the rows are summed.
        self.assertEqual(sum(row.input_tokens + row.output_tokens for row in self.Usage.search([])), 2 * (120 + 45))

    def test_a_repeated_attempt_in_one_batch_is_one_row(self):
        response = self._post(ITEM, {**ITEM, 'outcome': 'failed', 'input_tokens': None, 'output_tokens': None, 'cost': None, 'charge': None})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['total'], 2)
        self.assertEqual([item['id'] for item in response.json()['items']], [response.json()['items'][0]['id']] * 2)
        self.assertEqual(self.Usage.search_count([]), 1)

    def test_call_id_is_the_provider_attempt_and_is_strict(self):
        for change, field in (
            ({'call_id': 'XYZ'}, 'call_id'),
            ({'call_id': '0F1E2D3C4B5A6978'}, 'call_id'),
            ({'call_id': '0f1e2d3c4b5a697'}, 'call_id'),
            ({'call_id': '0f1e2d3c4b5a6978a'}, 'call_id'),
            ({'call_id': ''}, 'call_id'),
            ({'call_id': None}, 'call_id'),
            ({'call_id': 7}, 'call_id'),
        ):
            with self.subTest(change=change):
                self._assert_422(self._post({**ITEM, **change}), f'items.0.{field}')
        missing = {key: value for key, value in ITEM.items() if key != 'call_id'}
        self._assert_422(self._post(missing), 'items.0.call_id')

    def test_null_tokens_are_not_reported(self):
        body = self._post({**ITEM, 'input_tokens': None, 'output_tokens': None, 'cost': None, 'charge': None}).json()
        self.assertEqual((body['items'][0]['input_tokens'], body['items'][0]['output_tokens']), (None, None))
        row = self.Usage.browse(body['items'][0]['id'])
        self.assertEqual((row.tokens_reported, row.input_tokens, row.output_tokens), (False, 0, 0))

    def test_zero_tokens_are_reported(self):
        body = self._post({**ITEM, 'input_tokens': 0, 'output_tokens': 0}).json()
        self.assertEqual((body['items'][0]['input_tokens'], body['items'][0]['output_tokens']), (0, 0))
        self.assertTrue(self.Usage.browse(body['items'][0]['id']).tokens_reported)

    def test_cost_and_charge_are_recorded_as_reported(self):
        """Only the recorder reports these figures, so the route takes them: null stays null and zero stays zero."""
        body = self._post({**ITEM, 'cost': 0, 'charge': 0}).json()
        self.assertEqual((body['items'][0]['cost'], body['items'][0]['charge']), (0, 0))

    def test_every_call_kind_is_stored_and_returned(self):
        for index, kind in enumerate(('plan', 'title', 'route', 'summary')):
            with self.subTest(kind=kind):
                body = self._post({**ITEM, 'kind': kind, 'call_id': f'{index + 1:016x}'}).json()
                self.assertEqual(body['items'][0]['kind'], kind)
                self.assertEqual(self.Usage.browse(body['items'][0]['id']).kind, kind)

    def test_the_capability_is_stored_and_returned(self):
        for index, capability in enumerate(('quick', 'standard', 'analysis', 'writing')):
            with self.subTest(capability=capability):
                body = self._post({**ITEM, 'capability': capability, 'call_id': f'{index + 1:016x}'}).json()
                self.assertEqual(body['items'][0]['capability'], capability)
                self.assertEqual(self.Usage.browse(body['items'][0]['id']).capability, capability)

    def test_invalid_items_are_422_and_write_nothing(self):
        future = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        cases = (
            ({'extra': 1}, 'extra', 'unknown_field'),
            ({'kind': 'message'}, 'kind', None),
            ({'kind': ['plan']}, 'kind', None),
            ({'outcome': 'maybe'}, 'outcome', None),
            ({'capability': 'fast'}, 'capability', None),
            ({'capability': None}, 'capability', None),
            ({'capability': ['quick']}, 'capability', None),
            ({'billing': 'free'}, 'billing', None),
            ({'billing': None}, 'billing', None),
            ({'provider': 'Acme'}, 'provider', None),
            ({'provider': ''}, 'provider', None),
            ({'provider': 'a' * 33}, 'provider', None),
            ({'provider': 'acme\n'}, 'provider', None),
            ({'model': ''}, 'model', None),
            ({'model': 'x' * 129}, 'model', None),
            ({'model': 'bad\x07model'}, 'model', None),
            ({'model': 'bad\x00model'}, 'model', None),
            ({'model': 'bad\ud800model'}, 'model', None),
            ({'input_tokens': None}, 'input_tokens', None),
            ({'output_tokens': None}, 'output_tokens', None),
            ({'input_tokens': True}, 'input_tokens', None),
            ({'input_tokens': 1.5}, 'input_tokens', None),
            ({'output_tokens': 2.0}, 'output_tokens', None),
            ({'input_tokens': -1}, 'input_tokens', None),
            ({'output_tokens': 100_000_001}, 'output_tokens', None),
            ({'input_tokens': '5'}, 'input_tokens', None),
            ({'cost': -1}, 'cost', None),
            ({'cost': 1.5}, 'cost', None),
            ({'cost': True}, 'cost', None),
            ({'cost': '5'}, 'cost', None),
            ({'cost': 2_147_483_648}, 'cost', None),
            ({'charge': -1}, 'charge', None),
            ({'charge': 2_147_483_648}, 'charge', None),
            ({'cost': None, 'charge': 5}, 'charge', None),
            ({'conversation_id': 'a' * 65}, 'conversation_id', None),
            ({'conversation_id': ''}, 'conversation_id', None),
            ({'conversation_id': 'a\x00b'}, 'conversation_id', None),
            # An unpaired surrogate is no text PostgreSQL stores: refused on its field, never a 500 from the admission query.
            ({'conversation_id': '\ud800'}, 'conversation_id', None),
            ({'conversation_id': 'r_\udfff_1'}, 'conversation_id', None),
            ({'conversation_id': 7}, 'conversation_id', None),
            ({'called_at': future}, 'called_at', None),
            ({'called_at': '2026-10-27T09:30:00'}, 'called_at', None),
            ({'called_at': 'yesterday'}, 'called_at', None),
            ({'called_at': 1_790_000_000}, 'called_at', None),
            ({'called_at': '20261027T093000+0300'}, 'called_at', None),
            ({'called_at': '2026-W44-2T09:30+03'}, 'called_at', None),
            ({'called_at': '2026-10-27T09:30:00,5+03:00'}, 'called_at', None),
            ({'called_at': '2026-10-27T09:30:00+03:00:30'}, 'called_at', None),
            ({'called_at': '2026-10-27 09:30:00+03:00'}, 'called_at', None),
            ({'called_at': '0001-01-01T00:00:00+14:00'}, 'called_at', None),
            ({'called_at': '9999-12-31T23:59:59-01:00'}, 'called_at', None),
            ({'called_at': '2026-02-30T00:00:00Z'}, 'called_at', None),
        )
        for change, field, code in cases:
            with self.subTest(change=change):
                self._assert_422(self._post({**ITEM, **change}), f'items.0.{field}', code)

    def test_a_missing_key_is_422(self):
        item = {key: value for key, value in ITEM.items() if key != 'model'}
        self._assert_422(self._post(item), 'items.0.model')
        # A receipt that names no turn is refused on that key: a call is billed only against its own turn.
        self._start_run(self.employee, ITEM['conversation_id'])
        self._assert_422(self._send({'user_id': self.employee.id, 'user_company_id': self.employee.company_id.id, 'items': [ITEM]}), 'items.0.turn_id')

    def test_the_turn_id_is_not_part_of_the_recorded_row(self):
        # The turn proves the call was admitted; the row records the call itself, and the response names no turn.
        body = self._post(ITEM).json()
        self.assertNotIn('turn_id', body['items'][0])

    def test_item_count_and_shape(self):
        company = self.employee.company_id.id
        batch = {'user_id': self.employee.id, 'user_company_id': company}
        self._assert_422(self._post(), 'items')
        self._assert_422(self._post(*[self._attempt(index) for index in range(65)]), 'items')
        self._assert_422(self._send(batch), 'items')
        self._assert_422(self._send({**batch, 'items': ITEM}), 'items')
        self._assert_422(self._post(ITEM, 'x'), 'items.1')
        self._assert_422(self._send({**batch, 'items': [ITEM], 'extra': 1}), 'extra', 'unknown_field')
        self.assertEqual(len(self._post(*[self._attempt(index) for index in range(64)]).json()['items']), 64)

    def test_one_bad_item_rejects_the_whole_batch(self):
        self._assert_422(self._post(ITEM, {**ITEM, 'call_id': '1122334455667788'}, {**ITEM, 'call_id': '2233445566778899', 'outcome': 'nope'}), 'items.2.outcome')

    def test_usage_is_recorded_when_the_message_limit_is_reached(self):
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', MESSAGE).json()['messages_used'], 1)
        self._set_feature('ai.messages.monthly', 1)
        self.assertEqual(self.api('POST', '/api/v1/ai/audit', MESSAGE).status_code, 403)
        # The call of the run the first message started, made after it.
        self.assertEqual(self._post({**ITEM, 'called_at': datetime.now(timezone.utc).isoformat()}).status_code, 200)
        self.assertEqual(self.api('GET', '/api/v1/ai/tools').json()['limits']['messages_used'], 1)
        self.assertEqual(self.env['liwan.ai.audit']._liwan_ai_count_messages(), 1)
        self.assertEqual(self.Usage.search_count([]), 1)

    def test_ai_disabled_still_records_the_call_of_a_started_run(self):
        self._set_feature('ai.knowledge', False)
        self._set_feature('ai.enabled', False)
        self.assertEqual(self._post(ITEM).status_code, 200)
        self.assertEqual(self.Usage.search_count([]), 1)

    def test_a_user_with_ai_use_cannot_create_a_row(self):
        """The right to create usage rows is the recorder's alone: a user's balance and quota are settled from them."""
        usage = self.Usage.with_user(self.employee)
        self.assertTrue(usage.has_access('read'))
        self.assertFalse(usage.has_access('create'))
        with self.assertRaises(AccessError):
            usage.create({
                'user_id': self.employee.id, 'company_id': self.employee.company_id.id, 'conversation_id': 'r_forged', 'call_id': '0f1e2d3c4b5a6978',
                'kind': 'plan', 'billing': 'platform', 'provider': 'acme-ai', 'model': 'acme-large-1', 'outcome': 'ok', 'called_at': datetime.now(),
            })
        self.assertFalse(self.Usage.search([]))

    def test_users_see_only_their_own_rows(self):
        self._post(ITEM)
        self.assertEqual(len(self.Usage.with_user(self.employee).search([])), 1)
        self.assertFalse(self.Usage.with_user(self.other).search([]))

    def test_an_audit_reader_sees_the_company_rows(self):
        self._post(ITEM)
        reader = new_test_user(
            self.env, login='ai_usage_reader', password='ai_usage_reader_pass_123', name='Rana',
            groups='liwan_core.group_employee,liwan_core.group_cap_access_audit_read',
        )
        rows = self.Usage.with_user(reader).search([])
        self.assertEqual(rows.user_id, self.employee)

    def test_another_company_is_hidden(self):
        company = self.env['res.company'].create({'name': 'AI usage other company'})
        outsider = new_test_user(
            self.env, login='ai_usage_company_b', password='ai_usage_company_b_pass_123', name='Bader',
            groups='liwan_core.group_employee,liwan_ai.group_cap_ai_use,liwan_core.group_cap_access_audit_read',
            company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        self._post(ITEM)
        self.assertFalse(self.Usage.with_user(outsider).with_company(company).search([]))
        mine = self.Usage.browse(self._post(self._attempt(7), user=outsider, company=company).json()['items'][0]['id'])
        self.assertEqual(self.Usage.with_user(outsider).with_company(company).search([]), mine)
        self.assertNotIn(mine, self.Usage.with_user(self.employee).search([]))

    def test_rows_cannot_be_written_or_deleted(self):
        row = self.Usage.browse(self._post(ITEM).json()['items'][0]['id'])
        with self.assertRaises(AccessError):
            row.with_user(self.employee).write({'model': 'other'})
        with self.assertRaises(AccessError):
            row.with_user(self.employee).unlink()
        self.assertEqual(row.model, 'acme-large-1')
