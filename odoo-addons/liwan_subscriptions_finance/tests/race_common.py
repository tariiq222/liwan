# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from uuid import uuid4

from odoo import SUPERUSER_ID, api, fields
from odoo.tests import TransactionCase, new_test_user

from odoo.addons.liwan_subscriptions.tests.common import MANAGER_ROLE


class CommittedSubscriptionCase(TransactionCase):
    """A committed subscription (``self.subscription_id``) that real cursors see, removed when the test ends."""

    def setUp(self):
        super().setUp()
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        self.company_id = self.env.ref('base.main_company').id
        self.context = {'allowed_company_ids': [self.company_id]}
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            env['liwan.subscriptions.settings']._liwan_current()
            user = new_test_user(
                env, login=f'race_{tag}', password=f'race_{tag}_pass_123', name='Race seller', groups='liwan_core.group_employee',
            )
            env['liwan.access.service']._liwan_replace_assignments(user, [{
                'role_id': env.ref(MANAGER_ROLE).id, 'company_id': self.company_id,
            }])
            self.user_id = user.id
            template = env['product.template'].create({
                'name': f'Race product {tag}', 'type': 'service', 'list_price': 10.0, 'default_code': f'RACE-{tag}',
                'liwan_product': True,
            })
            self.template_id = template.id
            partner = env['liwan.customers.service']._liwan_create({
                'name': f'Race customer {tag}', 'is_company': True, 'email': f'{tag}@example.sa',
            })
            self.partner_id = partner.id
            subscription = env['liwan.subscription'].with_user(user)._liwan_create_subscription({
                'customer_id': partner.id, 'lines': [{'product_id': template.id, 'quantity': 1}],
                'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa',
                'founding_ends_on': fields.Date.today() + timedelta(days=10),
            })
            self.subscription_id = subscription.id
        self.addCleanup(self.discard)

    def discard(self):
        with self.registry.cursor() as cursor:
            ids = (self.subscription_id,)
            for table in ('liwan_subscription_notice', 'liwan_subscription_log', 'liwan_subscription_charge', 'liwan_subscription_line'):
                cursor.execute(f'DELETE FROM {table} WHERE subscription_id IN %s', [ids])
            cursor.execute('DELETE FROM liwan_subscription WHERE id IN %s', [ids])
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            env['res.partner'].browse(self.partner_id).unlink()
            env['product.template'].browse(self.template_id).unlink()
            env['liwan.access.service']._liwan_replace_assignments(env['res.users'].browse(self.user_id), [])
            env['res.users'].browse(self.user_id).unlink()
