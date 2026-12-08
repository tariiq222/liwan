# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2 import IntegrityError

from odoo.tests import TransactionCase, mute_logger, tagged


@tagged('liwan', '-at_install', 'post_install')
class TestEmployeeAccrualRestrict(TransactionCase):

    @mute_logger('odoo.sql_db')
    def test_employee_with_an_accrual_is_not_deleted(self):
        employee = self.env['hr.employee'].create({'name': 'Accrued', 'company_id': self.env.company.id})
        self.env['liwan.hr.payroll.eos.accrual'].create({'employee_id': employee.id, 'amount': 100})
        self.env.flush_all()
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            employee.unlink()
            self.env.flush_all()
        self.assertTrue(employee.exists())
