# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase


class LiwanPurchaseCase(LiwanApiCase):
    """The shared liwan_api fixture plus a Purchasing manager user and one record."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(
            cls.env, login='purchase_manager', password='purchase_manager_pass_123',
            name='Purchasing Manager', groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.manager, [{
            'role_id': cls.env.ref('liwan_purchase.role_purchase_manager').id,
            'company_id': cls.env.company.id,
        }])
        cls.outsider = new_test_user(
            cls.env, login='purchase_outsider', password='purchase_outsider_pass_123',
            name='No Purchasing access', groups='base.group_user',
        )
        cls.record = cls.env['liwan.purchase.record'].create({'name': 'First record'})
