# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_hr.models.hr_employee import (
    ACCESS_USER_CREATE_MARKER,
    ACCESS_USER_WRITE_MARKER,
    LiwanHrEmployee,
)


@tagged('post_install', '-at_install', 'liwan')
class TestEmployeeSearchSignature(TransactionCase):
    """The employee read guard accepts and forwards the ``**kwargs`` the stock ``_search`` takes."""

    def test_search_forwards_extra_keywords_to_the_stock_search(self):
        employees = self.env['hr.employee']
        chain = type(employees).__mro__
        stock = next(cls for cls in chain[chain.index(LiwanHrEmployee) + 1:] if '_search' in vars(cls))
        seen = {}

        def recording(recordset, domain, offset=0, limit=None, order=None, **kwargs):
            seen.update(kwargs)
            return 'query'

        with patch.object(stock, '_search', recording):
            self.assertEqual(employees._search([], liwan_probe=True, active_test=False), 'query')
        self.assertEqual(seen, {'liwan_probe': True, 'active_test': False, 'bypass_access': False})

    def test_an_extra_stock_keyword_skips_neither_the_capability_check_nor_the_company_pin(self):
        company = self.env.company
        other_company = self.env['res.company'].create({'name': 'Search signature company B'})
        service = self.env['liwan.access.service']
        manager = new_test_user(
            self.env, login='search_sig_manager', groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[company.id, other_company.id],
        )
        service._liwan_replace_assignments(manager, [{
            'role_id': self.env.ref('liwan_hr.role_hr_manager').id, 'company_id': company.id,
        }])
        own = self.env['hr.employee'].create({'name': 'Search own', 'company_id': company.id})
        foreign = self.env['hr.employee'].create({'name': 'Search foreign', 'company_id': other_company.id})
        domain = [('id', 'in', (own | foreign).ids)]
        # Creating a user marks the transaction so the guard steps aside; clear the markers it leaves behind.
        self.env.flush_all()
        self.env.cr.precommit.run()
        for marker in (ACCESS_USER_CREATE_MARKER, ACCESS_USER_WRITE_MARKER):
            self.env.cr.precommit.data.pop(marker, None)

        no_capability = self.env['hr.employee'].with_user(manager).with_context(
            allowed_company_ids=[other_company.id, company.id],
        )
        with self.assertRaises(AccessError):
            no_capability._search(domain, active_test=False)

        scoped = self.env['hr.employee'].with_user(manager).with_context(
            allowed_company_ids=[company.id, other_company.id],
        )
        self.assertEqual(list(scoped._search(domain, active_test=False)), own.ids)
