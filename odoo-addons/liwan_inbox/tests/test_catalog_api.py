# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .catalog_common import CATALOG_ID, FakeMeta, LiwanCatalogCase, meta_response
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.models.constants import WHATSAPP_FEATURE
from odoo.addons.liwan_payments.tests.common import TAX_INCLUDED

CREATE = {
    'channel_id': None, 'meta_catalog_id': CATALOG_ID, 'connect': True, 'brand': 'Acme', 'default_link': None,
}


@tagged('post_install', '-at_install', 'liwan')
class TestCatalogApi(LiwanCatalogCase):

    def create(self, meta, **overrides):
        with meta.patch():
            return self.api('POST', '/api/v1/inbox/catalogs', {**CREATE, 'channel_id': self.channel.id, **overrides})

    def test_connect_checks_the_vertical_and_connects_the_account(self):
        self.login_user(self.manager)
        meta = FakeMeta()
        response = self.create(meta)
        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        self.assertEqual((data['meta_catalog_id'], data['name'], data['brand'], data['state']), (CATALOG_ID, 'Shop', 'Acme', 'connected'))
        self.assertEqual(meta.bodies('200000000001/product_catalogs')[-1], {'catalog_id': CATALOG_ID})
        self.assertEqual(data['counts'], {'items': 0, 'synced': 0, 'pending': 0, 'error': 0, 'rejected': 0})
        self.assertEqual([c['id'] for c in data['channels']], [self.channel.id])

    def test_a_catalog_that_is_not_commerce_is_refused(self):
        self.login_user(self.manager)
        response = self.create(FakeMeta({f'GET {CATALOG_ID}': {'id': CATALOG_ID, 'name': 'x', 'vertical': 'hotels'}}))
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json()['field'], 'meta_catalog_id')

    def test_connect_false_needs_an_already_connected_catalog(self):
        self.login_user(self.manager)
        meta = FakeMeta({'GET 200000000001/product_catalogs': {'data': []}})
        self.assertError(self.create(meta, connect=False), 422, 'invalid')
        self.assertEqual(self.create(FakeMeta(), connect=False).status_code, 201)

    def test_a_second_catalog_for_the_account_conflicts(self):
        self.login_user(self.manager)
        self.assertEqual(self.create(FakeMeta()).status_code, 201)
        self.assertError(self.create(FakeMeta()), 409, 'conflict')

    def test_a_permission_error_is_explained(self):
        self.login_user(self.manager)
        denied = meta_response(403, {'error': {'message': '(#200) permission', 'code': 200}})
        response = self.create(FakeMeta({f'GET {CATALOG_ID}': denied}))
        self.assertError(response, 422, 'provider_permission')
        self.assertIn('catalog_management', response.json()['message'])

    def test_validation(self):
        self.login_user(self.manager)
        for overrides in ({'meta_catalog_id': 'abc'}, {'brand': ''}, {'default_link': 'http://x.test'}, {'connect': 'yes'}, {'extra': 1}):
            with self.subTest(overrides=overrides):
                self.assertError(self.create(FakeMeta(), **overrides), 422, 'invalid')

    def test_the_removed_tax_option_is_refused_like_any_unknown_key_and_never_answered(self):
        catalog = self.make_catalog()
        self.login_user(self.manager)
        for field in ('prices_include_tax', 'extra'):
            with self.subTest(field=field):
                response = self.create(FakeMeta(), **{field: True})
                self.assertError(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], field)
                response = self.api('PATCH', f'/api/v1/inbox/catalogs/{catalog.id}', {field: True})
                self.assertError(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], field)
        for response in (self.api('GET', f'/api/v1/inbox/catalogs/{catalog.id}'),
                         self.api('GET', '/api/v1/inbox/catalogs')):
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            for item in body.get('items', [body]):
                self.assertFalse({'prices_include_tax', 'vat_registered'} & set(item))

    def test_the_catalog_manager_capability_works_alone_and_a_reply_only_agent_is_refused(self):
        self.login_user(self.catalog_only)
        self.assertEqual(self.create(FakeMeta()).status_code, 201)
        self.assertEqual(self.get('/api/v1/inbox/catalogs').json()['total'], 1)
        self.login_user(self.agent)
        self.assertError(self.get('/api/v1/inbox/catalogs'), 403, 'forbidden')
        self.assertError(self.create(FakeMeta()), 403, 'forbidden')

    def test_patch_resyncs_the_items_and_delete_keeps_orders(self):
        catalog = self.make_catalog()
        item = self.synced(self.make_item(catalog))
        self.login_user(self.manager)
        response = self.api('PATCH', f'/api/v1/inbox/catalogs/{catalog.id}', {'brand': 'New'})
        self.assertEqual(response.json()['brand'], 'New')
        self.assertEqual(item.sync_state, 'pending')
        self.assertError(self.api('PATCH', f'/api/v1/inbox/catalogs/{catalog.id}', {}), 422, 'invalid')
        self.assertEqual(self.api('POST', f'/api/v1/inbox/catalogs/{catalog.id}/sync').status_code, 202)
        self.assertError(self.api('DELETE', f'/api/v1/inbox/catalogs/{catalog.id}'), 422, 'invalid')
        item.write({'listed': False, 'sync_state': 'synced', 'synced_hash': False})
        self.assertEqual(self.api('DELETE', f'/api/v1/inbox/catalogs/{catalog.id}').status_code, 204)
        self.assertFalse(catalog.exists())

    def test_another_company_is_a_404(self):
        other = self.catalog_company('Other', price_mode=TAX_INCLUDED)
        self.make_channel(phone_id='100000000007', business_account_id='200000000007', owner_company_id=other.id)
        catalog = self.make_catalog(business_account_id='200000000007', company_id=other.id)
        self.login_user(self.manager)
        self.assertError(self.get(f'/api/v1/inbox/catalogs/{catalog.id}'), 404, 'not_found')

    def test_channel_commerce_reads_and_switches_at_meta_first(self):
        catalog = self.make_catalog()
        self.login_user(self.manager)
        meta = FakeMeta()
        with meta.patch():
            data = self.get(f'/api/v1/inbox/channels/{self.channel.id}/commerce').json()
        self.assertEqual((data['catalog']['id'], data['cart_enabled'], data['catalog_visible']), (catalog.id, True, False))
        with meta.patch():
            data = self.api('PATCH', f'/api/v1/inbox/channels/{self.channel.id}/commerce', {'catalog_visible': True}).json()
        self.assertEqual((data['cart_enabled'], data['catalog_visible']), (True, True))
        failing = FakeMeta({'POST 100000000001/whatsapp_commerce_settings': meta_response(500, {})})
        with failing.patch():
            response = self.api('PATCH', f'/api/v1/inbox/channels/{self.channel.id}/commerce', {'cart_enabled': False})
        self.assertError(response, 422, 'invalid')
        self.assertTrue(self.reload(self.channel).commerce_cart_enabled)

    def test_channel_commerce_shows_the_stored_mirror_while_whatsapp_is_off(self):
        catalog = self.make_catalog()
        self.channel.commerce_cart_enabled = True
        path = f'/api/v1/inbox/channels/{self.channel.id}/commerce'
        set_probe_feature(self, key=WHATSAPP_FEATURE, enabled=False, retained=True)
        self.login_user(self.manager)
        meta = FakeMeta()
        with meta.patch():
            response = self.get(path)
            refused = self.api('PATCH', path, {'cart_enabled': False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['catalog']['id'], catalog.id)
        self.assertError(refused, 403, 'feature_not_included')
        self.assertEqual((meta.calls, self.reload(self.channel).commerce_cart_enabled), ([], True))

    def test_catalog_manager_can_read_commerce_without_reply_and_support_cannot(self):
        catalog = self.make_catalog()
        path = f'/api/v1/inbox/channels/{self.channel.id}/commerce'
        self.login_user(self.catalog_only)
        with FakeMeta().patch():
            response = self.get(path)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual((data['channel_id'], data['catalog']['id'], data['cart_enabled']), (self.channel.id, catalog.id, True))
        support = self._capability_user('inbox_commerce_support', 'inbox.channels.manage')
        self.login_user(support)
        self.assertError(self.get(path), 403, 'forbidden')

    def test_channel_commerce_without_a_catalog_is_empty_and_not_writable(self):
        self.login_user(self.manager)
        data = self.get(f'/api/v1/inbox/channels/{self.channel.id}/commerce').json()
        self.assertEqual(data, {
            'channel_id': self.channel.id, 'catalog': None, 'cart_enabled': None, 'catalog_visible': None,
            'paid_notice_enabled': True, 'paid_notice_text': data['paid_notice_text'],
        })
        self.assertError(self.api('PATCH', f'/api/v1/inbox/channels/{self.channel.id}/commerce', {'cart_enabled': True}), 409, 'no_catalog')

    def test_the_paid_notice_is_read_and_changed_without_calling_meta(self):
        self.login_user(self.manager)
        path = f'/api/v1/inbox/channels/{self.channel.id}/commerce'
        data = self.get(path).json()
        self.assertEqual((data['paid_notice_enabled'], '{reference}' in data['paid_notice_text']), (True, True))
        meta = FakeMeta()
        with meta.patch():
            data = self.api('PATCH', path, {'paid_notice_enabled': False, 'paid_notice_text': 'Thanks {reference}'}).json()
        self.assertEqual((data['paid_notice_enabled'], data['paid_notice_text']), (False, 'Thanks {reference}'))
        self.assertEqual(meta.calls, [])
        self.assertError(self.api('PATCH', path, {'paid_notice_text': ''}), 422, 'invalid')
        self.login_user(self.agent)
        self.assertError(self.api('PATCH', path, {'paid_notice_enabled': True}), 403, 'forbidden')
