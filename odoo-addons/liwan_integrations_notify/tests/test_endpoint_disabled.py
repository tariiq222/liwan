# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_integrations_sa.tests.common import PASSWORD
from odoo.addons.liwan_integrations_sa.tests.events_common import EventsCase

KIND = 'integrations.endpoint_disabled'


@tagged('post_install', '-at_install', 'liwan')
class TestEndpointDisabledNotice(EventsCase):

    def setUp(self):
        super().setUp()
        self.other = self.env['res.company'].create({
            'name': 'Integrations notify company B', 'parent_id': self.env.company.id,
        })
        self.role = self._role(self.env.company)
        self.foreign_role = self._role(self.other)
        self.manager = self._user('integrations_notify_manager', self.env.company)
        self._grant(self.manager, self.env.company, self.role)
        self.plain = self._user('integrations_notify_plain', self.env.company)
        self.foreign_manager = self._user('integrations_notify_foreign', self.other)
        self._grant(self.foreign_manager, self.other, self.foreign_role)
        self.endpoint = self._endpoint('Orders receiver', self.env.company)

    def _user(self, login, company):
        return new_test_user(
            self.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set((company | self.env.company).ids)],
        )

    def _role(self, company):
        permissions = self.env['liwan.access.permission'].search([('key', 'in', ('integrations.read', 'integrations.manage'))])
        return self.env['liwan.access.role'].with_company(company).create({
            'key': 'integrations_notify_manager_%s' % company.id, 'name_ar': 'مدير الربط', 'name_en': 'Integrations manager',
            'type': 'custom', 'company_id': company.id, 'permission_ids': [Command.set(permissions.ids)],
        })

    def _grant(self, user, company, role):
        self.env['liwan.access.service'].with_company(company)._liwan_replace_assignments(
            user, [{'role_id': role.id, 'company_id': company.id}],
        )

    def _endpoint(self, name, company):
        """An endpoint already disabled after repeated failures, as the delivery run leaves it before the hook runs."""
        endpoint, _secret = self.make_endpoint(company=company, name=name)
        endpoint.write({'state': 'disabled_failing', 'disabled_at': fields.Datetime.now()})
        return endpoint

    def _bell(self, user):
        return [
            item for item in self.env['liwan.notify.service'].with_user(user).with_company(user.company_id)._liwan_list(50)['items']
            if item['kind'] == KIND
        ]

    def test_the_managers_of_the_company_get_one_row_and_nobody_else(self):
        self.endpoint._liwan_notify_endpoint_disabled()
        items = self._bell(self.manager)
        self.assertEqual(len(items), 1)
        self.assertIn('Orders receiver', items[0]['title'])
        self.assertIn('إعدادات الربط', items[0]['title'])
        self.assertEqual(self._bell(self.plain), [])
        self.assertEqual(self._bell(self.foreign_manager), [])

    def test_a_re_run_adds_nothing_and_a_new_disabling_adds_a_row(self):
        self.endpoint._liwan_notify_endpoint_disabled()
        self.endpoint._liwan_notify_endpoint_disabled()
        self.assertEqual(len(self._bell(self.manager)), 1)
        self.endpoint.disabled_at = fields.Datetime.add(self.endpoint.disabled_at, hours=1)
        self.endpoint._liwan_notify_endpoint_disabled()
        self.assertEqual(len(self._bell(self.manager)), 2)

    def test_each_endpoint_notifies_its_own_company_managers(self):
        foreign = self._endpoint('Foreign receiver', self.other)
        for endpoint in (self.endpoint | foreign):
            endpoint._liwan_notify_endpoint_disabled()
        self.assertEqual(len(self._bell(self.manager)), 1)
        self.assertEqual(len(self._bell(self.foreign_manager)), 1)
        self.assertIn('Foreign receiver', self._bell(self.foreign_manager)[0]['title'])

    def test_the_row_is_hidden_from_a_user_who_lost_the_capability(self):
        self.endpoint._liwan_notify_endpoint_disabled()
        self.assertEqual(len(self._bell(self.manager)), 1)
        self.env['liwan.access.service']._liwan_replace_assignments(self.manager, [])
        self.assertEqual(self._bell(self.manager), [])

    def test_the_body_carries_neither_a_url_nor_a_secret(self):
        self.endpoint._liwan_notify_endpoint_disabled()
        title = self._bell(self.manager)[0]['title']
        self.assertNotIn('https://', title)
        self.assertNotIn('whsec_', title)
