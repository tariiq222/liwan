# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_platform.tests.test_support_visit_audit import (
    SupportVisitAuditCase,
)


@tagged('post_install', '-at_install', 'liwan')
class TestSupportVisitFinanceAudit(SupportVisitAuditCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.finance_user = new_test_user(
            cls.env, login='support_audit_finance_user', groups='liwan_core.group_employee',
        )
        role = cls.env['liwan.access.role'].create({
            'key': 'support_audit_finance_setup', 'name_ar': 'Finance audit fixture', 'name_en': 'Finance audit fixture',
            'type': 'custom', 'assignable': True,
            'permission_ids': [(6, 0, cls.env['liwan.access.permission'].search([
                ('key', 'in', ['finance.setup.read', 'finance.setup.manage']),
            ]).ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.finance_user, [{
            'role_id': role.id, 'company_id': cls.env.company.id,
        }])

    def _event(self, user=None, context=None):
        return self.env['liwan.finance.audit.event'].with_user(user or self.worker).with_context(context or {})._liwan_log(
            'company_written', self.env.company, fields_written=('vat',),
        )

    def test_finance_capability_creates_an_ordinary_event_and_support_keeps_its_denial(self):
        self.assertTrue(self.env['liwan.access.service']._liwan_has_capability(self.finance_user, 'finance.setup.manage'))
        ordinary = self._event(self.finance_user)
        self.assertFalse(self._links(ordinary))
        for user in (self.person, self.worker):
            with self.subTest(user=user.id), self.assertRaises(AccessError):
                self._event(user)
        for visit in (self._visit(), self._visit(8, 'عمر خالد')):
            with self._request(visit), self.assertRaises(AccessError):
                self._event()
        self.assertFalse(self._links())

    def test_a_verified_visit_cannot_claim_an_authorized_finance_actors_event(self):
        event = self._event(self.finance_user)
        visit = self._visit()
        with self._request(visit), self.assertRaises(AccessError):
            self.env['liwan.support.visit.audit'].with_user(self.worker)._liwan_link_event(event)
        self.assertTrue(event.exists())
        self.assertFalse(self._links())
