# Part of Odoo. See LICENSE file for full copyright and licensing details.
from typing import NamedTuple

from odoo import Command
from odoo.models import BaseModel
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase

MODES = {'saas': 'control_plane', 'non_saas': 'local_policy'}

# What a bridge installed in the same database adds to the settings wire shape (`liwan_inventory_finance`: how stock is valued);
# the Inventory tests compare the keys Inventory itself owns, so they pass with or without it.
BRIDGE_KEYS = frozenset({'valuation', 'cost_method', 'can_manage_valuation'})


class Scope(NamedTuple):
    """A company a test works in, its warehouse and the three users homed there: a keeper, a reader and a manager."""

    company: BaseModel
    warehouse: BaseModel
    keeper: BaseModel
    reader: BaseModel
    manager: BaseModel


class LiwanInventoryCase(LiwanApiCase):
    """The shared liwan_api fixture plus Inventory users and one warehouse in the root company and in one of its branches.

    Stock Odoo makes a warehouse for the first company only, so the branch gets its own here.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Inventory branch', 'parent_id': cls.company.id})
        cls.root = Scope(
            cls.company,
            cls._warehouse(cls.company, 'INVR'),
            cls._member('inventory_keeper', cls.company, 'liwan_inventory.role_inventory_keeper'),
            cls.custom_user('inventory_reader', ['inventory.stock.read']),
            cls._member('inventory_manager', cls.company, 'liwan_inventory.role_inventory_manager'),
        )
        cls.in_branch = Scope(
            cls.branch,
            cls._warehouse(cls.branch, 'INVB'),
            cls._member('inventory_b_keeper', cls.branch, 'liwan_inventory.role_inventory_keeper'),
            cls.custom_user('inventory_b_reader', ['inventory.stock.read'], cls.branch),
            cls._member('inventory_b_manager', cls.branch, 'liwan_inventory.role_inventory_manager'),
        )
        cls.keeper, cls.reader, cls.manager = cls.root.keeper, cls.root.reader, cls.root.manager
        cls.warehouse = cls.root.warehouse
        cls.outsider = new_test_user(
            cls.env, login='inventory_outsider', password='inventory_outsider_pass_123',
            name='No Inventory access', groups='liwan_core.group_employee',
        )

    @classmethod
    def _warehouse(cls, company, code):
        return cls.env['stock.warehouse'].with_company(company).create({
            'name': f'Warehouse {code}', 'code': code, 'company_id': company.id,
        })

    @classmethod
    def _member(cls, login, company, role_xmlid):
        """A user homed in ``company`` who holds ``role_xmlid`` there and nowhere else."""
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set([company.id])],
        )
        cls.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': cls.env.ref(role_xmlid).id, 'company_id': company.id,
        })
        return user

    @classmethod
    def custom_user(cls, login, capability_keys, company=None):
        """A user homed in ``company`` (default: the root) whose only role is a custom one of ``capability_keys``."""
        company = company or cls.company
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set([company.id])],
        )
        role = cls._custom_role(user, capability_keys, company)
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': company.id}])
        return user

    @classmethod
    def join_branch(cls, user, capability_keys, branch):
        """Make ``user`` a member of ``branch`` holding ``capability_keys`` there, keeping what they hold elsewhere."""
        user.write({'company_ids': [Command.link(branch.id)]})
        role = cls._custom_role(user, capability_keys, branch)
        cls.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': branch.id})

    @classmethod
    def _custom_role(cls, user, capability_keys, company):
        label = f'{user.login} {" ".join(sorted(capability_keys))} {company.id}'
        return cls.env['liwan.access.role'].with_company(company).create({
            'key': label.replace(' ', '_'), 'name_ar': label, 'name_en': label, 'type': 'custom', 'assignable': True,
            'permission_ids': [Command.set(
                cls.env['liwan.access.permission'].search([('key', 'in', sorted(capability_keys))]).ids,
            )],
        })

    def as_user(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')
        return self

    def api_as(self, user, method, path, json=None):
        return self.as_user(user).api(method, path, json=json)

    def set_mode(self, mode):
        """Fixture-only conversion of the tenant between the two commercial modes."""
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s',
            [mode, MODES[mode], profile.id],
        )
        profile.invalidate_recordset()

    @classmethod
    def settings(cls):
        return cls.env['liwan.inventory.settings']._liwan_current()
