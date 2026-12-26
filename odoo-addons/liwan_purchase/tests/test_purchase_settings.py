# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanPurchaseCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

SETTINGS = '/api/v1/purchase/settings'
KEYS = {
    'order_approval', 'order_threshold', 'currency', 'receipt_mode', 'receipt_mode_effective', 'approval', 'can_manage',
    'revision',
}


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseSettings(LiwanPurchaseCase):

    def patch_settings(self, user, **payload):
        return self.api_as(user, 'PATCH', SETTINGS, payload)

    def assert_invalid(self, response, field):
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertEqual(response.json().get('field'), field)

    def test_a_reader_and_a_manager_read_the_defaults(self):
        currency = self.company.currency_id
        expected = {
            'order_approval': 'off', 'order_threshold': 0.0,
            'currency': {'id': currency.id, 'name': currency.name, 'symbol': currency.symbol},
            'receipt_mode': 'manual', 'receipt_mode_effective': 'manual',
            'approval': {'process': None, 'ready': False, 'blocked_companies': None}, 'can_manage': False, 'revision': 1,
        }
        reader = self.api_as(self.reader, 'GET', SETTINGS)
        self.assertEqual(reader.status_code, 200, reader.text)
        self.assertEqual(reader.json(), expected)
        self.assertEqual(set(reader.json()), KEYS)
        manager = self.api_as(self.manager, 'GET', SETTINGS)
        self.assertEqual(manager.json(), {**expected, 'can_manage': True})

    def test_a_write_changes_the_values_and_advances_the_revision(self):
        self.seed_approval_process()
        self.manage_every_branch(self.manager)
        response = self.patch_settings(self.manager, revision=1, order_approval='above_threshold', order_threshold=5000)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['order_approval'], body['order_threshold'], body['revision']), ('above_threshold', 5000.0, 2))
        self.assertEqual(set(body), KEYS)
        self.assertEqual((self.settings().order_approval, self.settings().order_threshold), ('above_threshold', 5000.0))
        again = self.patch_settings(self.manager, revision=2, order_approval='always')
        self.assertEqual((again.json()['order_approval'], again.json()['order_threshold'], again.json()['revision']), ('always', 5000.0, 3))

    def test_a_write_of_the_stored_values_keeps_the_revision(self):
        self.assertEqual(self.patch_settings(self.manager, revision=1, order_threshold=10).json()['revision'], 2)
        same = self.patch_settings(self.manager, revision=2, order_threshold=10, order_approval='off', receipt_mode='manual')
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()['revision'], 2)
        self.assertEqual(self.settings().revision, 2)

    def test_a_no_op_write_on_a_stale_revision_is_still_a_conflict(self):
        self.assertEqual(self.patch_settings(self.manager, revision=1, order_threshold=10).status_code, 200)
        stale = self.patch_settings(self.manager, revision=1, order_threshold=10)
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'))

    def test_invalid_values_are_a_422_on_their_field(self):
        for field, value in (
            ('order_approval', 'sometimes'), ('order_approval', None), ('order_approval', True), ('order_approval', 1),
            ('order_threshold', -1), ('order_threshold', '5'), ('order_threshold', True), ('order_threshold', None),
            ('order_threshold', 10 ** 13), ('order_threshold', [1]),
            ('receipt_mode', 'stock'), ('receipt_mode', None), ('receipt_mode', 1),
            ('revision', 0), ('revision', '1'), ('revision', True),
        ):
            with self.subTest(field=field, value=value):
                payload = {'revision': 1, 'order_approval': 'always'}
                payload[field] = value
                self.assert_invalid(self.patch_settings(self.manager, **payload), field)
        self.assertEqual(self.settings().revision, 1)

    def test_an_unknown_or_read_only_field_is_a_422(self):
        for field in ('negative_stock', 'currency', 'receipt_mode_effective', 'approval', 'can_manage', 'process_id'):
            with self.subTest(field=field):
                self.assert_invalid(self.patch_settings(self.manager, revision=1, **{field: 'x'}), field)

    def test_a_missing_revision_or_nothing_to_change_is_a_422(self):
        self.assert_invalid(self.patch_settings(self.manager, order_approval='always'), 'revision')
        response = self.patch_settings(self.manager, revision=1)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))

    def test_a_stale_revision_is_a_409_and_changes_nothing(self):
        self.seed_approval_process()
        self.manage_every_branch(self.manager)
        self.assertEqual(self.patch_settings(self.manager, revision=1, order_approval='always').status_code, 200)
        stale = self.patch_settings(self.manager, revision=1, order_approval='off')
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'))
        self.assertEqual(self.settings().order_approval, 'always')

    def test_a_branch_manager_reads_the_root_currency_but_cannot_write(self):
        read = self.api_as(self.branch_manager, 'GET', SETTINGS)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertFalse(read.json()['can_manage'])
        self.assertEqual(read.json()['currency']['id'], self.company.currency_id.id)
        refused = self.patch_settings(self.branch_manager, revision=1, order_approval='always')
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'))
        self.assertEqual(self.settings().order_approval, 'off')

    def test_the_model_refuses_a_write_of_a_caller_who_may_not_manage(self):
        with self.assertRaises(LiwanAccessRule) as refused:
            self.settings().with_user(self.buyer)._liwan_apply({'order_approval': 'always'}, 1)
        self.assertEqual((refused.exception.code, refused.exception.status), ('forbidden', 403))

    def test_a_refusal_of_the_validation_hook_changes_nothing(self):
        def refuse(settings, changes):
            code = 'approval_process_missing'
            raise LiwanAccessRule(code, 'no published process', field='order_approval', status=422)

        self.patch(type(self.settings()), '_liwan_validate_changes', refuse)
        response = self.patch_settings(self.manager, revision=1, order_approval='always')
        self.assertEqual((response.status_code, response.json()['code']), (422, 'approval_process_missing'), response.text)
        self.assertEqual((self.settings().order_approval, self.settings().revision), ('off', 1))

    def test_the_hooks_add_nothing_and_the_receipt_mode_in_force_is_the_chosen_one(self):
        settings = self.env['liwan.purchase.settings']
        self.assertEqual(settings._liwan_patch_parsers(), {})
        self.assertEqual(self.settings()._liwan_wire_extras(), {})
        self.assertEqual(self.settings()._liwan_preset_extras(), {})
        self.assertEqual(self.settings()._liwan_effective_receipt_mode(), 'manual')

    def test_one_record_serves_the_tenant(self):
        self.assertEqual(self.env['liwan.purchase.settings'].search_count([]), 1)
